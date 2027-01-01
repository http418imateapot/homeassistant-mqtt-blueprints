"""Run both local blueprints in disposable containers on an internal Docker network."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
ROOMS = ("desk", "hall")
DOMAINS = ("climate", "cover", "fan", "lock", "light")


def devices():
    """Each device has an independent command channel and explicit feedback."""
    for room in ROOMS:
        for domain in DOMAINS:
            key = f"{domain}_{room}"
            cmd = f"lab/out/{room}/{domain}"
            state = f"lab/in/{room}/{domain}"
            entity = dict(unique_id=key, default_entity_id=f"{domain}.{room}",
                          name=key, device=dict(identifiers=[key], name=key,
                                                suggested_area=room.title()))
            if domain == "climate":
                entity.update(mode_command_topic=cmd, mode_state_topic=state,
                              temperature_command_topic=cmd + "/temperature",
                              temperature_state_topic=state + "/temperature",
                              modes=["off", "heat", "cool"], min_temp=16, max_temp=30)
            elif domain == "cover":
                entity.update(command_topic=cmd, set_position_topic=cmd + "/position",
                              position_topic=state + "/position")
            else:
                entity.update(command_topic=cmd, state_topic=state)
                if domain == "fan":
                    entity.update(percentage_command_topic=cmd + "/percentage",
                                  percentage_state_topic=state + "/percentage",
                                  speed_range_min=1, speed_range_max=100)
                elif domain == "light":
                    entity.update(schema="json", brightness=True)
            yield {domain: entity}


CONFIG = """
homeassistant:
  name: BridgeLab
  time_zone: UTC
  unit_system: metric
system_log:
logger:
  default: warning
mqtt:
  - switch:
      name: Bench
      unique_id: test_bench
      command_topic: lab/output
      optimistic: true
  - sensor:
      name: Probe
      unique_id: test_probe
      state_topic: lab/input
      device_class: temperature
      state_class: measurement
      unit_of_measurement: "°C"
  - sensor:
      name: Choice
      unique_id: test_choice
      state_topic: lab/enum
      device_class: enum
      options: ["01", "02"]
  - binary_sensor:
      name: Contact
      unique_id: test_contact
      state_topic: lab/contact
      device_class: door
""" + "".join("  - " + json.dumps(item) + "\n" for item in devices()) + """
automation:
  - id: upload
    alias: Lab upload
    use_blueprint:
      path: lab/mqtt_telemetry_uploader.yaml
      input:
        mqtt_base_topic: lab
        sensor_entities: [sensor.probe, sensor.choice]
        binary_sensor_entities: [binary_sensor.contact]
        switch_entities: [switch.bench]
        climate_entities: [climate.desk, climate.hall]
        cover_entities: [cover.desk, cover.hall]
        fan_entities: [fan.desk, fan.hall]
        lock_entities: [lock.desk, lock.hall]
        light_entities: [light.desk, light.hall]
  - id: receive
    alias: Lab receive
    use_blueprint:
      path: lab/mqtt_command_receiver.yaml
      input:
        mqtt_command_topic: lab/commands
        command_domains: [switch]
        command_schema_mode: v2_only
  - id: inspect
    alias: Lab inspect
    triggers:
      - trigger: mqtt
        topic: lab/inspect
    actions:
      - action: mqtt.publish
        data:
          topic: lab/result
          payload: >-
            {{ [states('automation.lab_upload'), states('automation.lab_receive'),
                states('sensor.sensor_probe'), states('sensor.sensor_choice'),
                states('binary_sensor.binary_sensor_contact'), states('sensor.switch_bench')]
                | to_json }}
      - action: mqtt.publish
        data:
          topic: lab/rooms
          payload: >-
            {% set ns = namespace(rows=[]) %}
            {% for d in ['climate','cover','fan','lock','light'] %}
              {% for room in ['desk','hall'] %}
                {% set id = d ~ '.' ~ room %}
                {% set ns.rows = ns.rows + [[id, area_id(id), states(id),
                    states('sensor.' ~ d ~ '_' ~ room), state_attr(id, 'brightness')]] %}
              {% endfor %}
            {% endfor %}
            {{ ns.rows | to_json }}
  - id: restricted
    alias: Lab restricted
    use_blueprint:
      path: lab/mqtt_command_receiver.yaml
      input:
        mqtt_command_topic: lab/restricted
        all_command_areas: false
        command_areas: [desk]
        command_domains: [switch, climate, cover, fan, lock, light]
  - id: both
    alias: Lab both
    use_blueprint:
      path: lab/mqtt_command_receiver.yaml
      input:
        mqtt_command_topic: lab/both
        all_command_areas: false
        command_areas: [desk, hall]
        command_domains: [light]
        command_schema_mode: v2_only
  - id: compat
    alias: Lab compat
    use_blueprint:
      path: lab/mqtt_command_receiver.yaml
      input:
        mqtt_command_topic: lab/compat
        command_domains: [switch]
"""


def docker(*args, timeout=60):
    return subprocess.run(["docker", *args], check=True, text=True, stdout=subprocess.PIPE,
                          timeout=timeout).stdout.strip()


def setup(path):
    dest = path / "blueprints/automation/lab"
    dest.mkdir(parents=True)
    for name in ("mqtt_telemetry_uploader.yaml", "mqtt_command_receiver.yaml"):
        (dest / name).write_bytes((ROOT / name).read_bytes())
    (path / "configuration.yaml").write_text(CONFIG, encoding="utf-8")
    storage = path / ".storage"
    storage.mkdir()
    entry = dict(entry_id=uuid.uuid4().hex, domain="mqtt", title="localhost",
                 source="user", version=2, minor_version=1, unique_id=None,
                 options={}, data=dict(broker="127.0.0.1", port=1883, discovery=True),
                 disabled_by=None, pref_disable_new_entities=False, pref_disable_polling=False)
    (storage / "core.config_entries").write_text(json.dumps(dict(
        version=1, minor_version=1, key="core.config_entries", data=dict(entries=[entry])
    )), encoding="utf-8")


def exercise_rooms(ha, publish, records, wait_for):
    def rooms():
        n = len(records("lab/rooms"))
        publish("inspect", "rooms")
        until = time.monotonic() + 6
        while time.monotonic() < until:
            rows = records("lab/rooms")
            if len(rows) > n:
                return {row[0]: row[1:] for row in json.loads(rows[-1])}
            time.sleep(0.1)
        raise RuntimeError("No room probe response")

    def outputs():
        return records("lab/out/", prefix=True)

    def command(service, target, **data):
        return dict(schema="v2", service=service, target=target, data=data)

    def event(room, channel, payload, metric, value):
        domain = channel.split("/")[0]
        topic = "lab/telemetry/" + domain
        offset = len(records(topic))
        publish(f"in/{room}/{channel}", payload)

        def received():
            for raw in records(topic)[offset:]:
                batch = json.loads(raw)
                if batch["sample_type"] != "event" or batch["area"] != room.title():
                    continue
                items = batch["telemetries"]
                if any(i["entity"] != f"{domain}.{room}" for i in items):
                    raise RuntimeError(f"Mixed room telemetry: {batch}")
                if any(i["name"] == metric and i["value"] == value for i in items):
                    return True
            return False

        wait_for(received, 8, f"{room} {channel} feedback {metric}={value}")

    def send(service, channel, expected, target=None, **data):
        domain = service.split(".")[0]
        if target is None:
            target = {"entity_id": f"{domain}.desk"}
        offset = len(outputs())
        publish("restricted", command(service, target, **data))
        wait_for(lambda: len(outputs()) > offset, 6, f"{service} MQTT output")
        messages = outputs()[offset:]
        topic, raw = messages[0].split(" ", 1)
        actual = json.loads(raw) if isinstance(expected, dict) else raw
        if isinstance(expected, (int, float)):
            actual = float(raw)
        if len(messages) != 1 or topic != "lab/out/desk/" + channel or actual != expected:
            raise RuntimeError(f"{service} expected desk/{channel} {expected}, got {messages}")

    initial = rooms()
    for domain in DOMAINS:
        for room in ROOMS:
            if initial[f"{domain}.{room}"][0] != room:
                raise RuntimeError(f"Area registration failed: {initial}")
    print("PASS ten MQTT entities registered in Desk and Hall", flush=True)

    # Establish baseline states after Discovery has subscribed.
    for room in ROOMS:
        event(room, "climate", "off", "hvac_mode", "off")
        event(room, "cover/position", "0", "position", 0)
        event(room, "fan", "OFF", "state", "off")
        event(room, "lock", "LOCKED", "state", "locked")
        event(room, "light", {"state": "OFF"}, "state", "off")

    send("climate.set_hvac_mode", "climate", "heat", {"area_id": "desk"}, hvac_mode="heat")
    event("desk", "climate", "heat", "hvac_mode", "heat")
    for temp in (22.5, 16, 30):
        send("climate.set_temperature", "climate/temperature", temp, temperature=temp)
        event("desk", "climate/temperature", str(temp), "temperature", temp)

    for pos in (45, 0, 100):
        send("cover.set_cover_position", "cover/position", pos, {"area_id": ["desk"]}, position=pos)
        event("desk", "cover/position", str(pos), "position", pos)

    send("fan.turn_on", "fan", "ON")
    event("desk", "fan", "ON", "state", "on")
    for pct in (50, 0, 1, 100):
        send("fan.set_percentage", "fan/percentage", pct, percentage=pct)
        event("desk", "fan/percentage", str(pct), "percentage", pct)

    event("desk", "lock", "JAMMED", "state", "jammed")
    for action in ("unlock", "lock", "unlock"):
        send("lock." + action, "lock", action.upper(), {"entity_id": ["lock.desk"]})
        event("desk", "lock", action.upper() + "ED", "state", action + "ed")

    for brightness in (128, 1, 255):
        payload = {"state": "ON", "brightness": brightness}
        send("light.turn_on", "light", payload, brightness=brightness)
        publish("in/desk/light", payload)
        wait_for(lambda: rooms()["light.desk"][3] == brightness, 8, f"light brightness {brightness}")

    # Reject the whole command even when one requested target would be legal.
    def rejected():
        logs = subprocess.run(["docker", "logs", ha], text=True, capture_output=True,
                              check=True, timeout=10)
        return (logs.stdout + logs.stderr).count("[MQTT_Bridge] rejected schema=v2 command.")

    before = outputs()
    calls = [
        ("climate.set_hvac_mode", {"hvac_mode": "cool"}),
        ("cover.set_cover_position", {"position": 52}),
        ("fan.set_percentage", {"percentage": 75}),
        ("lock.lock", {}),
        ("light.turn_off", {}),
    ]
    for service, data in calls:
        domain = service.split(".")[0]
        desk, hall = f"{domain}.desk", f"{domain}.hall"
        targets = [
            {"entity_id": hall}, {"area_id": "hall"},
            {"entity_id": [desk, hall]}, {"area_id": ["desk", "hall"]},
            {"entity_id": desk, "area_id": "hall"},
            {"entity_id": hall, "area_id": "desk"},
        ]
        count = rejected()
        for target in targets:
            publish("restricted", command(service, target, **data))
        publish("restricted", command(service, {"entity_id": desk}) | {"data": []})
        publish("commands", command(service, {"entity_id": desk}, **data))
        wait_for(lambda: rejected() == count + len(targets) + 2, 10,
                 f"{domain} cross-area, invalid data and disallowed domain rejections")
        if outputs() != before:
            raise RuntimeError(f"Unexpected dispatch: {outputs()[len(before):]}")

    # With explicit permission for both areas, a single area list must reach both.
    publish("both", command("light.turn_on", {"area_id": list(ROOMS)}, brightness=100))
    wait_for(lambda: len(outputs()) == len(before) + 2, 8, "two allowed areas")
    messages = outputs()[len(before):]
    parsed = [line.split(" ", 1) for line in messages]
    payload = {"state": "ON", "brightness": 100}
    if (sorted(topic for topic, _ in parsed) != ["lab/out/desk/light", "lab/out/hall/light"]
            or any(json.loads(body) != payload for _, body in parsed)):
        raise RuntimeError(f"Incorrect fan-out: {messages}")
    publish("in/desk/light", payload)
    event("hall", "light", payload, "state", "on")
    send("light.turn_on", "light", {"state": "OFF"}, brightness=0)
    event("desk", "light", {"state": "OFF"}, "state", "off")

    # A shared domain topic must not clear another area's Discovery mirror.
    expected = {"climate": ("heat", "off"), "cover": ("open", "closed"),
                "fan": ("on", "off"), "lock": ("unlocked", "locked"), "light": ("off", "on")}
    result = rooms()
    for domain, values in expected.items():
        for room, state in zip(ROOMS, values):
            if result[f"{domain}.{room}"][:3] != [room, state, state]:
                raise RuntimeError(f"Source/mirror mismatch: {result}")
    print("PASS independent states and Discovery mirrors across both areas", flush=True)


def exercise(broker, ha, trace):
    def publish(topic, value):
        msg = value if isinstance(value, str) else json.dumps(value)
        docker("exec", broker, "mosquitto_pub", "-h", "127.0.0.1", "-q", "1",
               "-t", "lab/" + topic, "-m", msg)

    def records(topic, prefix=False):
        lines = trace.read_bytes().rpartition(b"\n")[0].decode("utf-8").splitlines()
        if prefix:
            return [line for line in lines if line.startswith(topic)]
        return [line.partition(" ")[2] for line in lines if line.startswith(topic + " ")]

    def wait_for(check, seconds, label):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            if check():
                print("PASS", label, flush=True)
                return
            time.sleep(0.5)
        raise RuntimeError("Timeout: " + label)

    def probe():
        publish("inspect", "now")
        time.sleep(1)
        replies = records("lab/result")
        return json.loads(replies[-1]) if replies else []

    def has(domain, entity, value, kind):
        for payload in records("lab/telemetry/" + domain):
            batch = json.loads(payload)
            if batch["sample_type"] == kind and any(
                row["entity"] == domain + "." + entity and row["value"] == value
                for row in batch["telemetries"]
            ):
                return True
        return False

    wait_for(lambda: probe()[:2] == ["on", "on"], 120, "both use_blueprint automations loaded")
    publish("input", "23.5")
    publish("enum", "01")
    publish("contact", "ON")
    wait_for(lambda: has("sensor", "probe", 23.5, "event") and
             has("sensor", "choice", "01", "event") and
             has("binary_sensor", "contact", "on", "event"), 15, "sensor events")
    cmd = dict(schema="v2", service="switch.turn_on", target={"entity_id": "switch.bench"}, data={})
    publish("commands", cmd)
    wait_for(lambda: records("lab/output") == ["ON"] and
             has("switch", "bench", "on", "event"), 10, "command to service to MQTT feedback")
    cmd["service"] = "switch.turn_off"
    publish("restricted", cmd)
    publish("restricted", {"switch.bench": {"power": "off"}})
    publish("commands", cmd | {"target": {"entity_id": "switch.bench", "area_id": "missing"}})
    for bad in (cmd | {"data": []}, cmd | {"target": {"entity_id": {"switch.bench": 1}}},
                cmd | {"data": {"entity_id": "switch.bench"}}, {"switch.bench": {"power": "off"}}):
        publish("commands", bad)
    time.sleep(3)
    if records("lab/output") != ["ON"]:
        raise RuntimeError("unexpected command dispatch")
    print("PASS invalid data, mapping target, mixed target, restricted area and v1 rejected", flush=True)
    wait_for(lambda: has("sensor", "probe", 23.5, "heartbeat"), 75, "heartbeat")
    for component, key, extra in [
        ("sensor", "sensor_probe", {"device_class": "temperature", "state_class": "measurement"}),
        ("sensor", "sensor_choice", {"device_class": "enum", "options": ["01", "02"]}),
        ("binary_sensor", "binary_sensor_contact", {"device_class": "door", "payload_on": "on"}),
        ("sensor", "switch_bench", {}),
    ]:
        topic = f"homeassistant/{component}/mqtt_bridge/{key}/config"
        retained = docker("exec", broker, "mosquitto_sub", "-t", topic, "-C", "1",
                          "-W", "5", "-F", "%r %p")
        config = json.loads(retained[2:])
        if config["origin"]["sw_version"] != (ROOT / "VERSION").read_text(encoding="utf-8").strip():
            raise RuntimeError(f"Discovery version mismatch on {topic}")
        expected = dict(extra, default_entity_id=f"{component}.{key}", unique_id="mqtt_bridge_" + key)
        if not retained.startswith("1 ") or any(config.get(k) != v for k, v in expected.items()):
            raise RuntimeError(retained)
        print("PASS retained", topic, flush=True)
    time.sleep(3)
    publish("input", "24.5")
    publish("contact", "OFF")
    publish("commands", cmd | {"target": {"entity_id": ["switch.bench"]}})
    wait_for(lambda: probe() == ["on", "on", "24.5", "01", "off", "off"]
             and records("lab/output") == ["ON", "OFF"], 20, "list target and discovered states")
    for key, schema in [("switch/bench", "v2"), ("sensor/probe", None)]:
        msg = docker("exec", broker, "mosquitto_sub", "-t", "lab/telemetry/capabilities/" + key,
                     "-C", "1", "-W", "5", "-F", "%r %p")
        if not msg.startswith("1 ") or json.loads(msg[2:])["write_contract"]["schema"] != schema:
            raise RuntimeError(msg)
    print("PASS writable and read-only retained capabilities", flush=True)
    publish("compat", {"switch.bench": {"power": "on"}})
    wait_for(lambda: records("lab/output") == ["ON", "OFF", "ON"], 10, "legacy v1 command")
    exercise_rooms(ha, publish, records, wait_for)


def wait_for_broker(broker, timeout=30):
    """Wait for a QoS 1 acknowledgement before starting the trace subscriber."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            docker("exec", broker, "mosquitto_pub", "-h", "127.0.0.1", "-q", "1",
                   "-t", "lab/ready", "-m", "ping", timeout=4)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            if time.monotonic() >= deadline:
                raise TimeoutError("Mosquitto did not acknowledge the startup probe") from error
            time.sleep(0.5)
        else:
            print("PASS Mosquitto acknowledged startup probe", flush=True)
            return


def save_log(container, destination):
    # Docker forwards container stderr separately. Capture both streams before rm.
    with destination.open("xb") as output:
        subprocess.run(["docker", "logs", "--timestamps", container], stdout=output,
                       stderr=subprocess.STDOUT, check=True, timeout=15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ha", default="ghcr.io/home-assistant/home-assistant:stable")
    parser.add_argument("--broker", default="eclipse-mosquitto:latest")
    parser.add_argument("--log-dir", type=Path,
                        help="Create a new directory for the MQTT trace and both container logs")
    args = parser.parse_args()
    if args.log_dir:
        try:
            args.log_dir.mkdir(parents=True)
        except OSError as error:
            parser.error(f"Cannot create --log-dir: {error}")
    tag = "blueprint-" + uuid.uuid4().hex[:12]
    broker, ha = tag + "-mq", tag + "-ha"
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as cleanup:
        path = Path(tmp)
        setup(path)
        trace = (args.log_dir or path) / "mqtt.log"
        docker("network", "create", "--internal", "-o",
               "com.docker.network.bridge.gateway_mode_ipv4=isolated", tag)
        cleanup.callback(docker, "network", "rm", tag)

        def create(name, network, image, filename):
            docker("create", "--name", name, "--network", network, image)
            cleanup.callback(docker, "rm", "-fv", name)
            if args.log_dir:
                cleanup.callback(save_log, name, args.log_dir / filename)

        create(broker, tag, args.broker, "mosquitto.log")
        docker("start", broker)
        wait_for_broker(broker)
        create(ha, "container:" + broker, args.ha, "home-assistant.log")
        docker("cp", str(path) + "/.", ha + ":/config")
        try:
            with trace.open("wb") as output:
                sub = subprocess.Popen(["docker", "exec", broker, "mosquitto_sub", "-v", "-t", "#"],
                                       stdout=output)
                try:
                    docker("start", ha)
                    exercise(broker, ha, trace)
                    logs = subprocess.run(["docker", "logs", ha], text=True, capture_output=True,
                                          check=True, timeout=10)
                    lines = (logs.stdout + logs.stderr).splitlines()
                    for line in lines:
                        if "WARNING" in line and "[MQTT_Bridge]" not in line:
                            print(line)
                    if any("ERROR" in line or "Traceback" in line for line in lines):
                        raise RuntimeError("Home Assistant reported errors")
                    print("PASS Home Assistant log check")
                finally:
                    sub.terminate()
                    sub.wait(timeout=10)
        except Exception:
            if not args.log_dir:
                print(docker("logs", "--tail", "120", ha))
                if trace.exists():
                    print(trace.read_text(encoding="utf-8")[-2500:])
            raise


if __name__ == "__main__":
    main()
