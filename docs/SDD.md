# MQTT 藍圖軟體設計文件（SDD）

[快速開始](../README.zh-TW.md) · [English](../README.md)

## 邊界與資料流

兩份 automation 藍圖各自建立自動化。Home Assistant 負責實體登錄、區域查詢、服務驗證與 MQTT 連線。Broker 負責存取控制與保留訊息。兩個自動化都採 `parallel`，各自最多 20 次並行，超量可能略過，發布順序沒有保證。

```mermaid
sequenceDiagram
    participant H as Home Assistant
    participant U as Uploader
    participant B as MQTT broker
    participant R as Receiver
    H->>U: state_changed / heartbeat
    opt heartbeat
        U->>B: Discovery + capabilities
    end
    U->>B: telemetries
    U->>B: online
    B->>R: commands
    alt 合法且符合範圍
        R->>H: service(target, data)
    else 拒絕
        R->>H: system_log.write
    end
```

## 發布契約

下表的 B 代表 `mqtt_base_topic`，P 代表 `mqtt_discovery_prefix`，兩者預設都是 `homeassistant`。D 是來源網域，O 是來源實體 ID 在句點後的部分。上傳器以 QoS 1 發布。

| 主題 | 時機 | 保留 | 內容 |
|---|---|---|---|
| `B/telemetry/D` | 異動所在群組或心跳全部群組 | 否 | 遙測物件 |
| `P/C/mqtt_bridge/D_O/config` | 心跳 | 是 | 元件 C 的 Discovery 設定 |
| `B/telemetry/capabilities/D/O` | 心跳 | 是 | 讀寫契約 |
| `B/telemetry/availability` | 每次執行結尾 | 是 | 字串 `online` |

八組實體多選輸入預設為空清單，合併去重後按區域名稱與網域分組。同一網域的不同區域共用主題，消費端應依 `entity` 和 `name` 合併更新。Discovery 模板找不到相符項目時沿用 `this.state`，避免另一區的訊息清空鏡像。明確回報的 0 仍會更新。心跳採 time_pattern，預設 `/1`。

遙測包含 UTC `timestamp`、區域名稱 `area`（可為 null）、`trigger_reason`（state_changed 或 heartbeat）、`sample_type`（event 或 heartbeat）和物件清單 `telemetries`。每筆有 `entity`、`domain`、`friendly_name`、`name`、`value`、`unit`。在模板間保持原生清單，於發布邊界編碼 JSON。

| 來源 | 指標 | Discovery |
|---|---|---|
| sensor | state，數值可轉數字，enum 保留字串 | sensor，沿用來源 device_class、state_class 與單位。enum 僅帶非空字串清單 options，無有效選項時退回一般感測器 |
| binary_sensor | state | binary_sensor，沿用 device_class，明訂 on / off |
| light、switch、lock | state | sensor |
| climate | hvac_mode、temperature | sensor，讀 hvac_mode |
| cover | state、position | sensor，讀 state |
| fan | state、percentage | sensor，讀 state |

缺值可為 null，climate、cover、fan 缺少的指標可省略。唯讀鏡像使用 `unique_id=mqtt_bridge_D_O` 與 `default_entity_id=C.D_O`，例如 `sensor.light_desk`。既有登錄名稱可能不同。裝置與來源資訊為物件，`device.identifiers` 為清單。來源類別與單位須符合 MQTT 感測器規格，藍圖不換算單位。

能力物件含 entity、domain、area、read_contract、write_contract。讀取契約提供 state_topic、metric、payload_schema。六個可控制網域宣告 v2、`B/commands`、service_domain、envelope 與 target_fields。兩種感測器的寫入欄位為 null 或空清單。自訂接收主題須自行與發布端協調。

## 命令與錯誤處理

預設訂閱 `homeassistant/commands`。v2 範例見 [README](../README.zh-TW.md)。檢查順序如下。

1. JSON 根節點為物件。v2 的 `service` 必須為 `domain.action`。選項 all 涵蓋 climate、cover、fan、light、lock、switch。授權粒度是網域，沒有逐一限制動作。
2. `target` 為非空物件。只接受 entity_id 和 area_id，各為單一字串或非空字串清單。兩者並存時逐項驗證。每個實體須符合服務網域，每個區域須有該網域的實體。
3. 關閉 All Areas 且 Allowed Areas 非空時，所有實體的實際區域及指定區域都必須在清單內。此處使用區域 ID，遙測使用名稱。
4. `data` 必須為物件，可為 `{}`，內層可有清單，例如 rgb_color。拒絕頂層 entity_id、area_id、device_id、floor_id、label_id 和 exclude。其餘參數由 Home Assistant 服務驗證。

舊版相容模式為預設值。省略 schema 或指定 v1 時，依實體鍵排序處理，例如 `{"light.desk":{"power":"on"}}`。忽略非物件項目。switch、light、fan 以 switch 或 power 開關，cover 對應開關簾，lock 對應上鎖及解鎖。climate 接受 mode 或 hvac_mode，以及 temperature。遷移後切換 v2_only。未知版本不派送。

拒絕資訊寫入系統日誌。服務失敗可能中止當次執行，沒有應用層逾時、重試、交易回復或去重。請勿保留命令，避免重連重播。群組可能控制其他成員，敏感設備應隔離命令發布權限。移除來源後須自行清除 broker 上對應的保留設定。沒有離線遺囑。

## 持續整合與失敗診斷

[Blueprint CI](../.github/workflows/blueprint-ci.yml) 監測所有分支的推送與 PR。路徑包含根目錄 `mqtt_*.yaml`、測試、工具、相依清單、文件與工作流程，完整清單以 YAML 為準。也可用 `workflow_dispatch` 手動觸發。兩個工作各自在 GitHub 託管的 Ubuntu 執行環境運作，只授予儲存庫內容讀取權限。

| 工作 | 執行內容 | 失敗時的產物 |
|---|---|---|
| `validate-blueprints` | Python 3.12、YAML lint、Python 語法、藍圖結構、pytest，工作上限 10 分鐘 | `validation-<run_id>-<run_attempt>` 包含已執行步驟的日誌，執行 pytest 時另產生 JUnit XML |
| `docker-mqtt-e2e` | 拉取 Home Assistant stable 和 Mosquitto latest，執行完整 Docker 測試，工作上限 60 分鐘 | `mqtt-e2e-<run_id>-<run_attempt>` 包含映像下載與摘要值、測試輸出、MQTT 訊息及兩個容器的日誌 |

兩個工作相互獨立。Bash 的 `pipefail` 會讓 `tee` 前的命令失敗傳回工作流程。映像下載上限 45 分鐘，測試執行滿 10 分鐘時送出中斷訊號，預留 90 秒清理。測試程式用 `ExitStack` 在刪除各容器前擷取帶時間戳記的 stdout 和 stderr，最後移除網路。記錄目錄與 Home Assistant 暫存設定分離。

失敗工作以 `actions/upload-artifact` 上傳專用目錄，保留 14 天。重跑以不同嘗試編號區分。若啟動前失敗，只能保存已產生的紀錄。執行器遭強制終止或整次執行被取消時，不保證日誌可上傳。勿加入真實裝置資料、憑證或整份 Home Assistant 設定。

## 驗收與依據

[Docker 端對端測試](../tests/docker_e2e.py) 將兩份本機 YAML 複製到全新容器的 `/config/blueprints/automation/lab/`，以 `use_blueprint` 建立自動化。兩容器共用獨立內部網路的網路命名空間，以 127.0.0.1 通訊，不發布主機連接埠。測試預先建立暫用 MQTT 設定項目，升級 Core 時須核對儲存格式。可用 `--ha` 和 `--broker` 指定已拉取的映像版本。

測試會比對原始事件、開關命令、心跳、重新訂閱取得的 Discovery 與能力訊息、Home Assistant 鏡像狀態及錯誤日誌。使用 MQTT 裝置的 `suggested_area` 建立 Desk 與 Hall，先確認 10 個實體的實際區域，再檢查裝置命令主題。測試程式模擬硬體回報，驗證來源實體、分區遙測與鏡像狀態。

| 網域 | 命令及邊界 |
|---|---|
| climate | 切換暖氣，設定 22.5 °C 與測試裝置的 16、30 °C 上下限 |
| cover | 位置 45%、全關、全開 |
| fan | 開機、風速百分比與上下限 |
| lock | 回報卡住、解鎖、上鎖、再次解鎖 |
| light | 亮度 1、128、255，亮度 0 轉關燈，以及一次指定兩個獲准區域 |

每個網域分別測試越區實體、越區區域、混合實體清單、混合區域清單、兩種實體與區域交叉指定、錯誤的 data 清單及未授權網域。每批核對拒絕日誌筆數且不得有裝置命令。另測未分區開關。實體硬體的行程、速度與鎖具安全機制仍須另行驗收。

依 README 跑本機檢查，再於隔離環境匯入兩份藍圖。確認兩區同網域不互蓋、數值與 enum 型別、二元狀態切換、重連後保留設定及原 unique_id。驗證混合目標越區、空陣列 data、錯誤網域與 v2_only 收到 v1 時均無動作。檢查自動化追蹤及系統日誌。

比對版本為 [Core 2026.12.4](https://github.com/home-assistant/core/releases/tag/2026.12.4)。參考 [EntitySelector](https://github.com/home-assistant/core/blob/2026.12.4/homeassistant/helpers/selector.py)、[服務](https://github.com/home-assistant/core/blob/2026.12.4/homeassistant/helpers/service.py)、[MQTT sensor](https://github.com/home-assistant/core/blob/2026.12.4/homeassistant/components/mqtt/sensor.py)、[binary_sensor](https://github.com/home-assistant/core/blob/2026.12.4/homeassistant/components/mqtt/binary_sensor.py) 與 [MQTT entity](https://github.com/home-assistant/core/blob/2026.12.4/homeassistant/components/mqtt/entity.py)。
