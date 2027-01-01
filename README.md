# Local MQTT blueprints for Home Assistant

[正體中文](README.zh-TW.md) · [Software design](docs/SDD.md)

Read states across integrations and control selected Home Assistant domains and areas through a local MQTT broker. For read-only use, install the uploader alone.

## Quick start

1. Configure the MQTT integration. Copy the [uploader](mqtt_telemetry_uploader.yaml) and optional [receiver](mqtt_command_receiver.yaml) into `blueprints/automation/mqtt_bridge/` under the configuration directory. Reload automations. Create an automation for each under Settings → Automations & scenes → Blueprints.
2. Select source entities such as `light.desk` in the uploader. Subscribe to `homeassistant/telemetry/light`. Toggle the light or wait for the default one-minute heartbeat. Check `entity`, `name` and `value` in `telemetries`.
3. For control, restrict command publishers with broker ACLs. Set the receiver to `v2_only`, select only `light`, disable All Areas and select the test light’s area. **An empty Allowed Areas list still bypasses area filtering.**
4. Substitute a dimmable test light below. Publish to `homeassistant/commands` with retain disabled. Check brightness and telemetry, then verify rejection for a light outside the selected area.

```json
{"schema":"v2","service":"light.turn_on","target":{"entity_id":"light.desk"},"data":{"brightness_pct":60}}
```

## Architecture and limitations

```mermaid
flowchart LR
  HA[Home Assistant] --> U[Uploader] --> B[MQTT broker]
  B --> C[Client] --> B
  B --> R[Receiver] --> HA
```

The uploader groups readings by area and domain. Exclude read-only Discovery mirrors from source selections. The receiver authorizes targets independently of the uploader. Defaults allow legacy v1, all areas and six writable domains. Commands have no deduplication or execution acknowledgment. Retained `online` can outlive the connection.

## Testing and contributing

```sh
python -m pip install -r requirements.txt
python tools/check_blueprints.py
python -m yamllint -c .yamllint mqtt_telemetry_uploader.yaml mqtt_command_receiver.yaml
python -m pytest -q tests
```

The pytest suite uses simulated state. The Docker test runs Home Assistant and Mosquitto with disposable MQTT devices. It checks commands, feedback and Discovery mirrors for climate, cover, fan, lock and light in two areas, including denied mixed targets. It removes the containers and network afterward. Use a local Docker Engine supporting isolated bridge gateways.

```sh
docker pull ghcr.io/home-assistant/home-assistant:stable
docker pull eclipse-mosquitto:latest
python -u tests/docker_e2e.py --log-dir mqtt-logs
```

Omit `--log-dir` for a disposable run, or choose a new directory for each run to keep the MQTT trace and container logs.

### GitHub Actions

[Blueprint CI](.github/workflows/blueprint-ci.yml) runs validation and Docker MQTT tests independently on pushes to any branch and on pull requests that change a blueprint or another watched file. To rerun manually, select **Actions → Blueprint CI → Run workflow**.

On failure, open the run summary and download the failed job’s artifact under **Artifacts** within 14 days. Look for `validation-*` for lint, structure or pytest output, or `mqtt-e2e-*` for Docker diagnostics. Start with `test.log`, then compare `containers/mqtt.log` against `containers/home-assistant.log` and `containers/mosquitto.log`. If image pulls failed before startup, check `images.log`.

Include regression tests, results and compatibility impact with changes. Follow [AGENTS.md](AGENTS.md) and the [SDD](docs/SDD.md) for contract updates and live checks.

## Preparing a stable release

Update `VERSION` and the uploader’s `origin.sw_version` together. Commit both and wait for CI on that commit. Write UTF-8 notes outside the repository, starting with a Markdown heading such as `## Upgrade guide` followed by a substantive paragraph.

From a clean checkout, run these commands for a **new** version. Replace `vX.Y.Z` with `v` followed by the value in `VERSION`.

```sh
python tools/release.py tag --notes-file ../notes.md
python tools/release.py check vX.Y.Z
```

The first command creates a local annotated tag using `--cleanup=verbatim` and compares it with the original notes. Neither command pushes. Git’s default cleanup can remove Markdown headings. After verification and release approval, run `git push origin refs/tags/vX.Y.Z`.

The [release workflow](.github/workflows/release.yml) checks the draft’s full text, version and both YAML digests before publishing and again afterward. If verification fails, inspect the log and any draft before retrying. Never move a published tag. See [release checks](docs/SDD.md#發布與版本驗證).

## License

[Apache License 2.0](LICENSE)
