#!/bin/sh
# Runs every check of the repository. CI runs this same command
# (.github/workflows/test.yml); run it before a pull request is marked ready.
#
# The proxy checks start the proxy and the mock providers with Docker
# Compose, under the project name agent-kit-test, on 127.0.0.1 ports
# AGENT_KIT_TEST_PORT (18421), AGENT_KIT_TEST_MOCK_ANTHROPIC_PORT (18431)
# and AGENT_KIT_TEST_MOCK_OPENAI_PORT (18432), and remove them at the end.
# They call no real provider. Without Docker, the run fails; set
# AGENT_KIT_SKIP_DOCKER=1 to run the other checks only, and say so in the
# pull request.
set -eu
cd "$(dirname "$0")/.."
ROOT=$(pwd -P)

echo "== tracked files"
python3 -I test/check_files.py

echo "== settings: setup and undo of each agent"
sh test/settings_test.sh

echo "== plugin manifests"
python3 -I -c '
import json
for f in [".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", ".codex-plugin/plugin.json",
          ".agents/plugins/marketplace.json"]:
    json.load(open(f))
    print("ok - " + f + " is JSON")
'
if command -v claude >/dev/null 2>&1; then
  claude plugin validate .claude-plugin/plugin.json
  claude plugin validate .
else
  echo "skip - claude plugin validate: the claude CLI is not installed"
fi

if [ "${AGENT_KIT_SKIP_DOCKER:-}" = "1" ]; then
  echo "skip - the proxy checks (AGENT_KIT_SKIP_DOCKER=1)"
  echo "test/run.sh: the checks above passed; the proxy checks did not run"
  exit 0
fi

IMAGE=$(sed -n 's/^ *image: *\(ghcr.io\/matsumotory\/ngx_mruby:.*\)$/\1/p' compose.yaml)

echo "== the proxy's configuration for the real providers loads"
docker run --rm --entrypoint nginx \
  -v "$ROOT/proxy/nginx.conf:/etc/nginx/nginx.conf:ro" \
  -v "$ROOT/proxy:/etc/nginx/kit:ro" \
  -v "$ROOT/proxy/upstreams.conf:/etc/nginx/kit-upstreams.conf:ro" \
  "$IMAGE" -t -q && echo "ok - nginx -t with proxy/upstreams.conf"

echo "== the proxy against the mock providers"
AGENT_KIT_PORT=${AGENT_KIT_TEST_PORT:-18421}
AGENT_KIT_TEST_MOCK_ANTHROPIC_PORT=${AGENT_KIT_TEST_MOCK_ANTHROPIC_PORT:-18431}
AGENT_KIT_TEST_MOCK_OPENAI_PORT=${AGENT_KIT_TEST_MOCK_OPENAI_PORT:-18432}
AGENT_KIT_BUDGET_SESSION_TOKENS=1000
AGENT_KIT_BUDGET_DAY_TOKENS=100000
AGENT_KIT_CONTROL_TOKEN=test-control-token-0123456789abcdef
export AGENT_KIT_PORT AGENT_KIT_TEST_MOCK_ANTHROPIC_PORT AGENT_KIT_TEST_MOCK_OPENAI_PORT \
  AGENT_KIT_BUDGET_SESSION_TOKENS AGENT_KIT_BUDGET_DAY_TOKENS AGENT_KIT_CONTROL_TOKEN
COMPOSE="docker compose --project-name agent-kit-test --project-directory $ROOT -f $ROOT/compose.yaml -f $ROOT/test/compose.test.yaml"
trap '$COMPOSE down --remove-orphans >/dev/null 2>&1 || true' EXIT
$COMPOSE down --remove-orphans >/dev/null 2>&1 || true
$COMPOSE up -d --wait
status=0
python3 -I test/proxy_test.py "$AGENT_KIT_PORT" "$AGENT_KIT_TEST_MOCK_ANTHROPIC_PORT" \
  "$AGENT_KIT_TEST_MOCK_OPENAI_PORT" "$COMPOSE logs --no-log-prefix proxy" || status=$?
if [ "$status" -ne 0 ]; then
  echo "== the proxy's error log"
  $COMPOSE logs --no-log-prefix proxy 2>&1 | grep -v '^{' | tail -40
  exit "$status"
fi

echo "test/run.sh: all checks passed"
