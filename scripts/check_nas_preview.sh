#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ $# -lt 3 || $# -gt 4 || (${4:-} != '' && ${4:-} != '--keep') ]]; then
  echo 'usage: check_nas_preview.sh APP_IMAGE TEST_IMAGE NEW_EVIDENCE_DIR [--keep]' >&2
  exit 2
fi

app_image=$(docker image inspect --format '{{.Id}}' "$1")
test_image=$(docker image inspect --format '{{.Id}}' "$2")
mkdir -- "$3"
evidence=$(realpath -- "$3")
network="uav-nas-preview-$(basename "$(mktemp -d "$evidence/run.XXXXXX")")"
samba="$network-samba"
app="$network-app"
samba_image="uav-smb-ci:$network"

cleanup() {
  local result=$?
  docker logs "$app" >"$evidence/app.log" 2>&1 || true
  if [[ "${4:-}" == '--keep' && "$result" == 0 ]]; then
    printf 'docker rm -fv %s %s\ndocker network rm %s\ndocker image rm %s\n' \
      "$app" "$samba" "$network" "$samba_image" >"$evidence/cleanup.sh"
  else
    docker rm -fv "$app" "$samba" >/dev/null 2>&1 || true
    docker network rm "$network" >/dev/null 2>&1 || true
    docker image rm "$samba_image" >/dev/null 2>&1 || true
  fi
}
trap 'cleanup "$@"' EXIT

wait_for_samba() {
  for attempt in {1..30}; do
    if docker exec "$samba" smbcontrol smbd ping >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  docker logs "$samba" >&2
  return 1
}

docker build -t "$samba_image" tools/smb-ci >"$evidence/samba-build.log" 2>&1
docker network create "$network" >/dev/null
docker run -d --name "$samba" --network "$network" --network-alias storage-check "$samba_image" >/dev/null
wait_for_samba
docker exec -i "$samba" sh <tools/smb-ci/seed_nas_preview.sh
docker run -d --name "$app" --network "$network" -p 127.0.0.1::8080 \
  -e UAV_FIRECRAWL_ENABLED=0 -e APPDATA=/config/appdata "$app_image" >/dev/null
port=$(docker port "$app" 8080/tcp | awk -F: '{print $NF}')
url="http://127.0.0.1:$port"
curl -fsS --retry 9 --retry-all-errors --retry-delay 1 --max-time 4 "$url/api/status" >"$evidence/health.json"
python3 -c 'import json,sys; assert json.load(sys.stdin)["status"] == "ok"' <"$evidence/health.json"
docker image inspect "$app_image" | python3 -c '
import json, sys
image, = json.load(sys.stdin)
labels = image["Config"].get("Labels") or {}
print(labels.get("org.opencontainers.image.revision", "unlabeled"), image["Id"])
' >"$evidence/candidate.txt"
for asset in index.html nas-browser.css nas-browser.js nas-settings.js; do
  curl -fsS "$url/${asset/index.html/}" | cmp "uav-web/frontend/$asset" -
done

curl -fsS -H 'Content-Type: application/json' \
  --data '{"nas":{"enabled":true,"mode":"smb","host":"storage-check","share":"check","directory":"下載目錄","username":"smbtest","password":"smb-ci-only"}}' \
  "$url/api/settings" | python3 -c 'import json,sys; result=json.load(sys.stdin); assert result["success"], result'

browser_check() {
  docker run --rm --network host --user "$(id -u):$(id -g)" \
    --mount "type=bind,source=$PWD,target=/workspace,readonly" --workdir /workspace \
    --mount "type=bind,source=$evidence,target=/visual" \
    --entrypoint node "$test_image" tools/web-ci/check_nas_preview.cjs "$url" /visual "$@"
}

current_capacity_time() {
  curl -fsS -H 'Content-Type: application/json' --data '{"action":"nas_space","force":true}' \
    "$url/api/download/action" | python3 -c '
import json, sys
result = json.load(sys.stdin)
assert result.get("space") and not result.get("space_error"), result
print(result["checked_at"])
'
}

browser_check 2>&1 | tee "$evidence/browser-online.log"
timestamp=$(current_capacity_time)
docker stop --time 1 "$samba" >/dev/null
browser_check --offline "$timestamp" 2>&1 | tee "$evidence/browser-offline.log"
docker start "$samba" >/dev/null
wait_for_samba
current_capacity_time >"$evidence/capacity-recovered.txt"
(cd "$evidence" && sha256sum -- ./*.png >screenshots.sha256)
if [[ "${4:-}" == '--keep' ]]; then
  printf '%s\n' "$url" | tee "$evidence/url.txt"
fi
printf 'Evidence: %s\n' "$evidence"
