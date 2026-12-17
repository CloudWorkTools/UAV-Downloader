#!/usr/bin/env bash
# Verify Chrome can launch with the sandbox inside a running web container and
# that keyboard copy reaches the X clipboard. Prints PASS on success.
set -euo pipefail
container=${1:?usage: check_chrome_runtime.sh CONTAINER}

docker exec -i -u 1000 "$container" timeout 25 xvfb-run -a sh -es <<'EOF'
work=$(mktemp -d)
marker="uav-chrome-check-$$-$(date +%s)"
cat >"$work/page.html" <<HTML
<!doctype html><html><head><title>$marker</title></head>
<body><textarea autofocus>$marker</textarea></body></html>
HTML
google-chrome --ozone-platform=x11 --user-data-dir="$work/profile" \
  --no-first-run --no-default-browser-check "file://$work/page.html" &
chrome=$!
cleanup() {
  kill "$chrome" 2>/dev/null || true
  wait "$chrome" 2>/dev/null || true
  rm -rf "$work" 2>/dev/null || { sleep 1; rm -rf "$work"; }
}
trap cleanup EXIT
timeout 14 xdotool search --sync --onlyvisible --name "$marker" windowfocus
sleep 1
xdotool key ctrl+a
xdotool key ctrl+c
sleep 1
copied=$(xclip -selection clipboard -o)
[ "$copied" = "$marker" ] || { echo "FAIL: clipboard mismatch" >&2; exit 1; }
EOF
echo PASS
