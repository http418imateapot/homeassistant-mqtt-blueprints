# Home Assistant 本機 MQTT 藍圖

[English](README.md) · [軟體設計文件](docs/SDD.md)

外部程式可以透過同一個 MQTT broker 讀取不同整合的實體狀態，並以 JSON 控制指定區域與網域的實體。只需要遙測時，安裝上傳器即可。

## 快速開始

1. 在 Home Assistant 設定 MQTT 整合。將[上傳器](mqtt_telemetry_uploader.yaml)與選用的[接收器](mqtt_command_receiver.yaml)放入設定目錄下的 `blueprints/automation/mqtt_bridge/`，重新載入自動化。在「設定 → 自動化與場景 → 藍圖」分別建立自動化。
2. 在上傳器選擇來源實體，例如 `light.desk`。訂閱 `homeassistant/telemetry/light`，切換燈光或等待預設每分鐘一次的心跳。在 `telemetries` 中核對 `entity`、`name` 和 `value`。
3. 如需控制，先用 broker ACL 限制命令發布者。將接收器設為 `v2_only`，網域只選 `light`，關閉 All Areas 並選取測試燈所在區域。**Allowed Areas 空白仍會略過區域檢查。**
4. 將下例的 ID 換成可調光的測試燈，發布至 `homeassistant/commands`，關閉 retain。確認亮度與回傳遙測，再用區域外的燈確認拒絕紀錄。

```json
{"schema":"v2","service":"light.turn_on","target":{"entity_id":"light.desk"},"data":{"brightness_pct":60}}
```

## 架構與限制

```mermaid
flowchart LR
  HA[Home Assistant] --> U[Uploader] --> B[MQTT broker]
  B --> C[Client] --> B
  B --> R[Receiver] --> HA
```

上傳器按區域與網域分組。Discovery 產生唯讀鏡像，請勿再選為來源。接收器獨立授權，範圍可能超過上傳器所選實體。預設接受舊版 v1、所有區域及六個可控制網域。命令沒有去重或執行回覆。保留的 `online` 無法證明目前仍在線上。

## 測試與貢獻

```sh
python -m pip install -r requirements.txt
python tools/check_blueprints.py
python -m yamllint -c .yamllint mqtt_telemetry_uploader.yaml mqtt_command_receiver.yaml
python -m pytest -q tests
```

pytest 使用模擬資料。以下 Docker 測試會啟動 Home Assistant 和 Mosquitto，在兩個區域建立暫用 MQTT 裝置，驗證空調、窗簾、風扇、門鎖與燈光的命令、回傳、Discovery 鏡像與跨區拒絕行為。需要支援隔離式網橋閘道的本機 Docker Engine。測試結束後會移除容器與網路。

```sh
docker pull ghcr.io/home-assistant/home-assistant:stable
docker pull eclipse-mosquitto:latest
python -u tests/docker_e2e.py --log-dir mqtt-logs
```

每次請指定新目錄，避免覆寫 MQTT 訊息與容器日誌。省略 `--log-dir` 即可在結束後自動清除暫存紀錄。

### GitHub Actions

任一分支的推送或 PR 變更藍圖或其他監測檔案時，[Blueprint CI](.github/workflows/blueprint-ci.yml) 會分別執行靜態與單元測試、Docker MQTT 端對端測試。手動重跑請選擇 **Actions → Blueprint CI → Run workflow**。

失敗時可在 14 天內到該次執行摘要的 **Artifacts** 下載失敗工作的紀錄。`validation-*` 包含已執行的檢查及 pytest 結果。`mqtt-e2e-*` 請先看 `test.log`，再比對 `containers/mqtt.log`、`containers/home-assistant.log` 和 `containers/mosquitto.log`。若在容器啟動前下載映像失敗，請查看 `images.log`。

提交變更時請附回歸測試、執行結果和相容性影響，並依 [AGENTS.md](AGENTS.md) 更新相關契約。實機驗收見 [SDD](docs/SDD.md)。

## 準備正式版本

同步更新 `VERSION` 和上傳器的 `origin.sw_version`，提交後確認該次 CI 通過。在儲存庫外以 UTF-8 撰寫發布說明，首行使用 Markdown 標題，例如 `## 升級指南`，並在下方撰寫正文。

在乾淨的工作區為**尚未發布的新版本**執行下列指令。請將 `vX.Y.Z` 換成 `v` 加上 `VERSION` 的內容。

```sh
python tools/release.py tag --notes-file ../notes.md
python tools/release.py check vX.Y.Z
```

第一個指令以 `--cleanup=verbatim` 建立本機註解標籤，並將內容與原稿逐字比對。兩個指令都不會推送。Git 預設的清理行為可能移除 Markdown 標題。確認檢查通過且已獲發布授權後，再執行 `git push origin refs/tags/vX.Y.Z`。

[發布流程](.github/workflows/release.yml) 會在草稿階段和正式發布後，分別核對說明全文、版本與兩份 YAML 的摘要。失敗時先檢查日誌及草稿，不要移動已發布的標籤。詳見 [SDD](docs/SDD.md#發布與版本驗證)。

## 授權

[Apache License 2.0](LICENSE)
