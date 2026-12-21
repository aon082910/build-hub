#!/bin/sh
# Start the image, wait until its own health check passes, then use the parts that depend on the CPU.
#   sh .github/scripts/smoke-test.sh IMAGE
# SMOKE_WAIT: seconds to wait for "healthy" (default 90; use more when the CPU is emulated).
set -eu
image=$1
name="build-hub-smoke-$$"
trap 'docker rm -f -v "$name" >/dev/null 2>&1 || true' EXIT

docker run -d --name "$name" --shm-size=1g --health-interval 3s "$image" >/dev/null
state=starting
waited=0
while [ "$state" != healthy ] && [ "$waited" -lt "${SMOKE_WAIT:-90}" ]; do
  sleep 3
  waited=$((waited + 3))
  state=$(docker inspect -f '{{.State.Status}} {{.State.Health.Status}}' "$name")
  case "$state" in
    *" healthy") state=healthy ;;
    exited*|dead*) break ;;
  esac
done
if [ "$state" != healthy ]; then
  echo "not healthy after ${waited}s: $state"
  docker logs --tail 50 "$name"
  exit 1
fi
echo "healthy after ${waited}s on $(docker exec "$name" uname -m)"

# Chromium must start as the user that the app runs as; the other imports are compiled libraries.
docker exec -i --user 99:100 -e HOME=/tmp "$name" python - <<'EOF'
import argon2, bcrypt, cryptography, curl_cffi, imagehash, numpy, selectolax.parser
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page()
    page.set_content("<title>x</title><script>document.title = 'js ' + (1 + 1)</script>")
    assert page.title() == "js 2", page.title()
    print("Chromium", browser.version, "runs JavaScript")
    browser.close()
EOF
