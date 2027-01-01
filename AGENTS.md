# 儲存庫工作指引

## 修改範圍

- 先確認分支、工作區與已暫存差異。閱讀雙語 README、[SDD](docs/SDD.md)、測試和 .github/workflows。保留使用者修改。
- 根目錄兩份 YAML 是部署單位。Python 僅用於檢查、測試與範例。調整 Home Assistant 行為前，查核最新穩定版官方文件與對應標籤的原始碼，記錄版本。
- 保留既有輸入鍵、預設值、MQTT 主題、unique_id、服務契約及並行上限。必要的不相容變更須說明風險與遷移方式。修改 Discovery 時同步核對 examples/scripts/lab04_retained_metadata。
- 以實體 ID 識別目標。區分物件、清單與純量，拒絕越權目標。不得記錄完整命令、憑證或鎖碼。未經授權不得向實機發布命令。
- 操作方式同步維護 README.md 與 README.zh-TW.md，設計與驗收集中在 docs/SDD.md。避免重建重複文件。

## 驗證

使用 Python 3.12 虛擬環境，在儲存庫根目錄執行。

```sh
python -m pip install -r requirements.txt
python -m py_compile tools/check_blueprints.py tools/release.py tests/docker_e2e.py
python tools/check_blueprints.py
python -m yamllint -c .yamllint mqtt_telemetry_uploader.yaml mqtt_command_receiver.yaml .github/release.yml .github/workflows/blueprint-ci.yml .github/workflows/release.yml
python -m pytest -q tests -W error
git -c core.whitespace=cr-at-eol diff --check
```

新增正常、邊界及拒絕案例。結構檢查只解析 YAML，Jinja 測試模擬狀態與區域查詢。分開回報本機測試及實機驗收、命令結束碼與限制。

修改藍圖、MQTT 契約或測試環境時，依 README 拉取兩個官方映像並執行 `python -u tests/docker_e2e.py`。需要診斷時用 `--log-dir` 指定工作區外的新目錄。不得提交日誌或測試設定資料。

修改 [.github/workflows/blueprint-ci.yml](.github/workflows/blueprint-ci.yml) 時以 actionlint 驗證。保留任一分支推送、PR 與手動觸發，兩個工作獨立執行。不得用 `continue-on-error` 或管線遮蔽測試錯誤。調整日誌或清理流程時，使用故意失敗的暫存副本驗證非零結束碼、清理前收集兩個容器日誌，以及清理後保留測試紀錄。GitHub Actions 只在工作失敗時上傳該工作的診斷檔，保留 14 天。

## 交付

未經明確要求不提交、推送、建立標籤或發布。勿在一般調修中修改發布身分或版本。

- 修改發布流程時執行 `python -m pytest -q tests/test_release.py -W error`、完整測試和 `actionlint .github/workflows/release.yml`。故障案例只用暫存 Git 儲存庫與模擬 GitHub 回應，禁止重跑歷史發布來測試。
- 發布前核對 Git 身分及 GitHub noreply，確認 `VERSION`、上傳器 `sw_version` 與預定標籤相符，工作區乾淨且該提交的 CI 已通過。將 UTF-8 Markdown 原稿放在儲存庫外。
- 用 `python tools/release.py tag --notes-file ../notes.md` 建立本機註解標籤，再執行 `python tools/release.py check vX.Y.Z`。禁止以預設清理模式的 `git tag -F` 代替。只推送已核對的新標籤。
- 由 Release workflow 驗證草稿、發布及讀回核對。失敗時保留現場，回報失敗階段、標籤、提交、草稿或 Release 狀態。不得強推標籤、覆寫已發布版本或跳過檢查。
