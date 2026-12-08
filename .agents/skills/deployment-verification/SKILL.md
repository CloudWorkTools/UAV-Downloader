---
name: deployment-verification
description: 驗證 UAV-Downloader 的遠端部署、Docker 舊映像清理與回滾映像保留。合併前展示、正式部署或查核部署結果時使用。
---

# 部署與舊映像清理驗證

先讀[部署版本保護](../../../docs/agents/deployment-safety.md)。依使用者授權的範圍執行。只查核既有部署時，使用既有部署回執、前後清單及唯讀檢查。要驗證下載佇列內的暫存刪除，使用[暫存清除驗證](../staging-cleanup-verification/SKILL.md)。要驗證 NAS 設定、容量、影片索引或檔案瀏覽，使用 [NAS 驗證](../nas-verification/SKILL.md)。

## 部署前

1. 變更部署程式時，執行 `python3 -m pytest -q tests/test_deploy_remote.py tests/test_deploy_artifact.py`。依[合併前展示門檻](../../../CONTRIBUTING.md#合併前的本機展示門檻)，用候選提交及隔離 Docker 資料展示一次部署。準備現行、回滾及未使用的合成舊映像。確認候選載入時持有部署鎖、舊標籤消失，現行與回滾映像依預期保留。保存本機網址、候選提交與結果。
2. 在待部署提交的乾淨工作樹執行 `python3 scripts/deploy_remote.py --preflight`。核對線上提交、HTTPS、暫存掛載及佇列恢復紀錄。核對 GitHub 成功的 `web-check.yml` 執行和可用產物，其完整提交須等於待部署版本。PR 的合併候選檢查用於合併。正式部署使用同提交的 push 或手動派送產物。
3. 緊接部署前擷取 Docker 清單，保存當下的服務容器、回滾容器、所有容器引用及 Docker 磁碟空間。正式服務切換前的舊現行容器，就是部署後應保留的回滾容器。

## 擷取 Docker 清單

在專案根目錄執行下列唯讀快照。它沿用部署工具的目標設定，輸出不含位址和容器環境變數。兩次快照要用同一目標。Docker 磁碟路徑以下為本專案正式機配置。

```bash
umask 077
evidence=$(mktemp -d)

capture_images() {
    PYTHONPATH=scripts python3 - <<'PY'
import subprocess
from deploy_remote import load_config

config = load_config()
remote = r'''
import json, os, subprocess

def docker(*args):
    return subprocess.check_output(['docker', *args], text=True)

ids = docker('ps', '-aq').splitlines()
containers = json.loads(docker('container', 'inspect', *ids)) if ids else []
images = [json.loads(line) for line in
          docker('image', 'ls', '--no-trunc', '--format', '{{json .}}').splitlines()]
disk = os.statvfs('/var/lib/containerd')
print(json.dumps({
    'containers': {c['Name'].removeprefix('/'): {
        'id': c['Id'], 'reference': c['Config']['Image'],
        'image_id': c['Image'], 'running': c['State']['Running'],
    } for c in containers},
    'images': {f"{row['Repository']}:{row['Tag']}": row['ID'] for row in images
               if row['Repository'] != '<none>' and row['Tag'] != '<none>'},
    'selected_images': {c['Config']['Image']:
        docker('image', 'inspect', '--format', '{{.Id}}', c['Config']['Image']).strip()
        for c in containers if c['Name'] in ('/uav-downloader', '/uav-downloader-previous')},
    'docker_free_bytes': disk.f_bavail * disk.f_frsize,
}, sort_keys=True))
'''
subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
                config['user'] + '@' + config['host'], 'python3 -'],
               input=remote, text=True, check=True)
PY
}

capture_images > "$evidence/images-before.json"
```

## 執行與確認

1. 確認已獲部署授權。以 `python3 -u scripts/deploy_remote.py --ci-run "$ci_run"` 部署，其中 `ci_run` 是已核對的成功執行 ID。保存退出碼、部署紀錄及 `Deployment receipt:`。CI 若因 Docker 映像層 CRC 錯誤等基礎設施問題中止，先辨認失敗步驟，再重跑該提交的失敗作業。以成功的執行輪次核對產物。
2. 用同一個 `capture_images` 擷取 `images-after.json`。首次部署將舊映像清理標為不適用。例行升級比對前後標籤，並核對 `Old image cleanup:` 的移除和失敗筆數。對照部署前現行提交的 `git rev-list`，預期移除的範圍是其嚴格祖先的完整 SHA 標籤，且限 `uav-downloader`。排除候選標籤、所有執行中和停止容器的引用，以及這些引用對應的映像 ID。核對實際消失的標籤等於預期範圍。若無符合條件的舊標籤，將零筆記為沒有清理樣本。磁碟空間以前後位元組回報，映像共用層可能使釋放量和標籤數不同。
3. 核對 `uav-downloader` 正在執行，標籤等於部署提交。核對 `uav-downloader-previous` 已停止，其容器 ID、映像標籤及映像 ID 與部署前的現行容器相同。兩份容器的映像 ID 都應與 `selected_images` 相符。部署前若已有回滾映像，核對其標籤及映像仍存在。首次部署依版本保護文件記錄沒有前版可回滾。
4. 再跑一次 `--preflight`。核對正式 HTTPS 的 `/api/status` 回傳 `status: ok`、首頁雜湊與部署提交相符，並以 `staging_status` 搭配 `capacity_only: true` 查詢暫存容量。核對回執內的健康、前端、適用儲存檢查及佇列恢復結果。若安裝或比對失敗，先查實際運行的版本、回滾容器與恢復紀錄，再依版本保護文件選擇後續操作。
5. 交付 PR、提交、CI 執行、實際移除與失敗筆數、磁碟可用量、運行版本及回滾版本。回滾保留以容器及映像 ID 驗證。只有實際切換並通過健康檢查，才記為已驗證回滾運作。
