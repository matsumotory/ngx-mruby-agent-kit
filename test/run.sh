#!/bin/sh
# Runs every check of the repository. CI runs this same command
# (.github/workflows/test.yml); run it before a pull request is marked ready.
#
# The proxy checks start the proxy and the mock providers with Docker
# Compose, under the project name agent-kit-test (AGENT_KIT_TEST_PROJECT
# names another, for a second checkout on the same machine), on 127.0.0.1 ports
# AGENT_KIT_TEST_PORT (18421), AGENT_KIT_TEST_MOCK_ANTHROPIC_PORT (18431),
# AGENT_KIT_TEST_MOCK_OPENAI_PORT (18432), AGENT_KIT_TEST_MOCK_MCP_PORT
# (18433, the mock MCP server) and AGENT_KIT_TEST_MOCK_GEMINI_PORT (18434),
# and remove them at the end.
# They call no real provider. Without Docker, the run fails; set
# AGENT_KIT_SKIP_DOCKER=1 to run the other checks only, and say so in the
# pull request.
set -eu
cd "$(dirname "$0")/.."
ROOT=$(pwd -P)

# Prints how many lines of the file $2 hold one of the values listed in the
# file $1, one per line, of any length. Empty lines of $1 are left out,
# since they would match every line.
leaked_lines() {
  grep -v '^$' "$1" > "$1.search" || true
  if [ -s "$1.search" ]; then grep -c -F -f "$1.search" "$2" || true; else echo 0; fi
}

# The run's values: test/run.sh and each test write every value that they
# make (tokens, keys, their random parts) into the file that
# AGENT_KIT_TEST_VALUES names, and the run passes only when its output,
# CI's log included, holds none of them. Without that variable, the script
# runs itself again with it, its output copied into a temporary file, and
# searches that file at the end, printing the count of lines, never a value.
if [ -z "${AGENT_KIT_TEST_VALUES:-}" ]; then
  W=$(mktemp -d "${TMPDIR:-/tmp}/agent-kit-run.XXXXXX")
  : > "$W/values"
  { AGENT_KIT_TEST_VALUES="$W/values" sh "$ROOT/test/run.sh" "$@" && s=0 || s=$?; echo "$s" > "$W/status"; } 2>&1 | tee "$W/output"
  status=$(cat "$W/status")
  echo "== no value made for the run is in its output"
  # The search finds a value of any length, at the start, in the middle and
  # at the end of a line, and finds nothing where no value is.
  printf '0a1b2c3d4e5f\nfedcba98765432100123\n\n' > "$W/self.values"
  printf 'x 0a1b2c3d4e5f\nfedcba98765432100123 y\nnothing here\n' > "$W/self.output"
  printf 'nothing here\n' > "$W/self.clean"
  if [ "$(leaked_lines "$W/self.values" "$W/self.output")" = 2 ] && [ "$(leaked_lines "$W/self.values" "$W/self.clean")" = 0 ]; then
    echo "ok - the search finds values of any length in the output"
  else
    echo "not ok - the search finds values of any length in the output"; status=1
  fi
  made=$(grep -c -v '^$' "$W/values" || true)
  found=$(leaked_lines "$W/values" "$W/output")
  if [ "$made" -gt 0 ] && [ "$found" -eq 0 ]; then
    echo "ok - none of the $made values made for the run is in its output"
  else
    echo "not ok - $found line(s) of the output hold a value made for the run ($made values made)"; status=1
  fi
  rm -rf "$W"
  exit "$status"
fi

echo "== tracked files"
python3 -I test/check_files.py
# The check itself finds Python bytecode and a home path inside a file that
# is not text, in a scratch repository.
CF=$(mktemp -d "${TMPDIR:-/tmp}/agent-kit-check-files.XXXXXX")
mkdir -p "$CF/scripts/__pycache__"
printf '\000\001/%s/someone/code/x.py\000' Users > "$CF/blob.bin"
printf 'x' > "$CF/scripts/__pycache__/m.cpython-314.pyc"
( cd "$CF" && git init -q && git add -f blob.bin scripts/__pycache__/m.cpython-314.pyc && python3 -I "$ROOT/test/check_files.py" ) > "$CF/out" 2>&1 && cf=0 || cf=$?
if [ "$cf" -ne 0 ] && grep -q "blob.bin: contains a local home directory path" "$CF/out" \
    && grep -q "__pycache__/m.cpython-314.pyc: Python bytecode" "$CF/out"; then
  echo "ok - check_files finds bytecode and a home path in a binary file"
else
  cat "$CF/out"; rm -rf "$CF"; echo "not ok - check_files finds bytecode and a home path in a binary file"; exit 1
fi
rm -rf "$CF"
# The check names each job that a draft skips under the name of a required
# check, in the ways that a workflow can write it, and passes the others.
CF=$(mktemp -d "${TMPDIR:-/tmp}/agent-kit-check-files.XXXXXX")
mkdir -p "$CF/.github/workflows"
{
  printf 'jobs:\n'
  printf '  good:\n    name: ${{ github.event.pull_request.draft && %s || %s }} # two names\n' "'good-draft'" "'good'"
  printf '    if: github.event.pull_request.draft == false\n'
  printf '  always:\n    runs-on: ubuntu-24.04\n'
  printf '  same:\n    name: ${{ github.event.pull_request.draft && %s || %s }}\n' "'same'" "'same'"
  printf '    if: github.event.pull_request.draft == false\n'
  printf '  folded: # a comment\n# another\n\n    if: >-\n      !github.event.pull_request.draft\n'
  printf '  last:\n    runs-on: ubuntu-24.04\n    if: github.event.pull_request.draft != true'
} > "$CF/.github/workflows/w.yml"
( cd "$CF" && git init -q && git add .github && python3 -I "$ROOT/test/check_files.py" ) > "$CF/out" 2>&1 && cf=0 || cf=$?
if [ "$cf" -ne 0 ] && [ "$(grep -c 'w.yml: the job ' "$CF/out" || true)" -eq 3 ] \
    && grep -q "the job same is" "$CF/out" && grep -q "the job folded is" "$CF/out" && grep -q "the job last is" "$CF/out"; then
  echo "ok - check_files finds a job that a draft skips under the name of a required check"
else
  cat "$CF/out"; rm -rf "$CF"; echo "not ok - check_files finds a job that a draft skips under the name of a required check"; exit 1
fi
rm -rf "$CF"
# The check finds values in the forms of the providers' keys and tokens,
# and in the forms that the tests make (a prefix followed by random hex),
# names each line once without the value, and passes lines that name
# prefixes only. The values are put together here when the run starts, so
# that no file of the repository holds one. Lines 1 to 11 hold a value;
# lines 12 and 13 hold prefixes only.
CF=$(mktemp -d "${TMPDIR:-/tmp}/agent-kit-check-files.XXXXXX")
R=$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')
RU=$(printf %s "$R" | tr a-f A-F)
printf '%s\n%s\n' "$R" "$RU" >> "$AGENT_KIT_TEST_VALUES"
{
  printf 'a = "%s%s%s"\n' AIza "$R" "$R"
  printf 'b = "%s%s"\n' sk-ant-api03- "$R"
  printf 'c = "%s%s"\n' sk-ant-oat "$R"
  printf 'd = "%s%s"\n' sk-ant- "$R"
  printf 'e = "%s%s"\n' sk-proj- "$R"
  printf 'f = "%s%s"\n' sk- "$R"
  printf 'g = "%s%s.%s%s.%s"\n' eyJ "$R" eyJ "$R" "$R"
  printf 'h = "%s%s.%s.%s"\n' eyJ "$R" "$R" "$R"
  printf 'i = "%s%s%s"\n' ghp_ "$R" "$R"
  printf 'j = "%s%s"\n' AKIA "$RU"
  printf -- '-----BEGIN %s KEY-----\n' 'RSA PRIVATE'
  printf 'A sign-in token starts with `%s`, a key with `%s`, an Admin API key with %s (see below).\n' sk-ant-oat sk-ant-api sk-ant-admin01-
  printf 'An OpenAI key starts with `%s`, a project key with %s...\n' sk- sk-proj-
} > "$CF/keys.txt"
( cd "$CF" && git init -q && git add keys.txt && python3 -I "$ROOT/test/check_files.py" ) > "$CF/out" 2>&1 && cf=0 || cf=$?
each=0
for n in 1 2 3 4 5 6 7 8 9 10 11; do
  [ "$(grep -c "^keys.txt:$n: holds a value in the form of" "$CF/out" || true)" -eq 1 ] || each=1
done
if [ "$cf" -ne 0 ] && [ "$each" -eq 0 ] && [ "$(grep -c '^keys.txt:' "$CF/out" || true)" -eq 11 ] && ! grep -q -e "$R" -e "$RU" "$CF/out"; then
  echo "ok - check_files names each line with a key's or token's form once, without the value, and passes prefixes alone"
else
  sed -e "s/$R/<made value>/g" -e "s/$RU/<made value>/g" "$CF/out"; rm -rf "$CF"; echo "not ok - check_files names each line with a key's or token's form once, without the value, and passes prefixes alone"; exit 1
fi
rm -rf "$CF"

echo "== the check of what a pull request publishes (test/check_public_text.py)"
python3 -I test/check_public_text_test.py

echo "== the version of the plugins"
# A change of what the plugins install needs a new version, or it does not
# reach who has the plugin already (test/check_version.py). The base is the
# commit that AGENT_KIT_TEST_BASE names (CI: the commit before the change),
# or origin/main.
python3 -I test/check_version_test.py
if [ -n "${AGENT_KIT_TEST_BASE:-}" ]; then
  python3 -I test/check_version.py "$AGENT_KIT_TEST_BASE"
  echo "ok - the version of the plugins"
elif git rev-parse -q --verify 'origin/main^{commit}' >/dev/null; then
  python3 -I test/check_version.py origin/main
  echo "ok - the version of the plugins"
else
  echo "skip - the version of the plugins: there is no origin/main to compare with; name the base in AGENT_KIT_TEST_BASE"
fi

echo "== settings: setup and undo of each agent"
sh test/settings_test.sh

echo "== the commands that post to the kit bypass a proxy of the environment"
python3 -I test/noproxy_test.py

echo "== the hook command passes on the kit's answers and no others"
python3 -I test/hook_command_test.py

echo "== MCP servers: setup and undo of each agent"
sh test/mcp_settings_test.sh

echo "== the MCP test refuses a state directory that is not temporary"
if out=$(python3 -I test/mcp_test.py 1 1 true true "$ROOT" 2>&1); then
  echo "not ok - test/mcp_test.py ran with the checkout as its state directory"; exit 1
fi
case $out in
  *"not inside a temporary STATE_DIR"*) echo "ok - test/mcp_test.py stops before writing into another directory" ;;
  *) echo "$out"; echo "not ok - test/mcp_test.py stops before writing into another directory"; exit 1 ;;
esac

echo "== plugin manifests"
python3 -I -c '
import json
for f in [".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", ".codex-plugin/plugin.json",
          ".agents/plugins/marketplace.json", ".antigravity-plugin/plugin.json", "hooks.json"]:
    json.load(open(f))
    print("ok - " + f + " is JSON")
'
if command -v claude >/dev/null 2>&1; then
  claude plugin validate .claude-plugin/plugin.json
  claude plugin validate .
else
  echo "skip - claude plugin validate: the claude CLI is not installed"
fi
# Antigravity CLI reads the plugin from the root of the repository
# (.antigravity-plugin/plugin.json, hooks.json, the skills of
# antigravity/skills). Its validator warns that the repository's AGENTS.md
# is not a rule of the plugin, which it is not meant to be, so the run is
# not --strict; it fails on an error, and the counts must match. agy
# writes files of its own when it runs (its .gemini directory), so it runs
# with HOME, CLAUDE_CONFIG_DIR, CODEX_HOME and every XDG_* directory in a
# temporary directory, without the variables of Antigravity CLI and Google
# that could name a real configuration or key, and the run stops before agy
# starts when any of them is outside that directory (AGENTS.md, "Build and
# test").
if command -v agy >/dev/null 2>&1; then
  AGY=$(command -v agy)
  AH=$(mktemp -d "${TMPDIR:-/tmp}/agent-kit-agy.XXXXXX")
  if out=$(
      export HOME="$AH/home" CLAUDE_CONFIG_DIR="$AH/home/.claude" CODEX_HOME="$AH/home/.codex" \
        XDG_CONFIG_HOME="$AH/xdg/config" XDG_STATE_HOME="$AH/xdg/state" XDG_DATA_HOME="$AH/xdg/data" \
        XDG_CACHE_HOME="$AH/xdg/cache"
      mkdir -p "$HOME"
      for v in $(env | sed -n 's/^\(XDG_[A-Z_]*\)=.*/\1/p'); do
        case $v in (XDG_CONFIG_HOME|XDG_STATE_HOME|XDG_DATA_HOME|XDG_CACHE_HOME) ;; (*) eval "export $v=\"\$AH/xdg/$v\"" ;; esac
      done
      for v in $(env | grep -E '^(AGY|ANTIGRAVITY|GEMINI|GOOGLE)_[A-Z0-9_]*=' | sed 's/=.*//'); do unset "$v"; done
      for v in HOME CLAUDE_CONFIG_DIR CODEX_HOME $(env | sed -n 's/^\(XDG_[A-Z_]*\)=.*/\1/p'); do
        eval "d=\${$v}"
        case $d in ("$AH"/*) ;; (*) echo "test/run.sh: $v ($d) is outside the temporary directory; stopping before agy runs"; exit 3 ;; esac
      done
      "$AGY" plugin validate . 2>&1); then v=0; else v=$?; fi
  rm -rf "$AH"
  echo "$out"
  case $out in
    *"skills 4 · agents 0 · rules 0 · hooks 1 · mcpServers 0"*) [ "$v" -eq 0 ] && echo "ok - agy plugin validate ." ;;
    *) v=1 ;;
  esac
  [ "$v" -eq 0 ] || { echo "not ok - agy plugin validate ."; exit 1; }
else
  echo "skip - agy plugin validate: Antigravity CLI is not installed"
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

echo "== the dashboard's script: reload control, records, states, focus"
# test/dashboard_test.js runs proxy/dashboard/app.js on the elements of
# index.html with a stand-in for the DOM and a fixture of /api/summary, in
# the node image, without a network.
docker run --rm --network none \
  -v "$ROOT/proxy/dashboard:/kit/proxy/dashboard:ro" \
  -v "$ROOT/test/dashboard_test.js:/kit/test/dashboard_test.js:ro" \
  node:22-slim node /kit/test/dashboard_test.js /kit/proxy/dashboard

echo "== the proxy against the mock providers"
AGENT_KIT_PORT=${AGENT_KIT_TEST_PORT:-18421}
AGENT_KIT_TEST_MOCK_ANTHROPIC_PORT=${AGENT_KIT_TEST_MOCK_ANTHROPIC_PORT:-18431}
AGENT_KIT_TEST_MOCK_OPENAI_PORT=${AGENT_KIT_TEST_MOCK_OPENAI_PORT:-18432}
AGENT_KIT_TEST_MOCK_GEMINI_PORT=${AGENT_KIT_TEST_MOCK_GEMINI_PORT:-18434}
AGENT_KIT_BUDGET_SESSION_TOKENS=1000
AGENT_KIT_BUDGET_DAY_TOKENS=100000
# The tokens of the run: the control token, the hook token, the token that
# the mock MCP server requires, and the key in the query of a registered
# MCP server. Each run makes new random values; the tests read them from
# the environment and stop without them. No credential is written in a
# tracked file (AGENTS.md, "Build and test").
rand() { od -An -N8 -tx1 /dev/urandom | tr -d ' \n'; }
AGENT_KIT_CONTROL_TOKEN=$(rand)
AGENT_KIT_HOOK_TOKEN=$(rand)
AGENT_KIT_TEST_MCP_TOKEN=$(rand)
AGENT_KIT_TEST_QUERY_KEY=$(rand)
printf '%s\n' "$AGENT_KIT_CONTROL_TOKEN" "$AGENT_KIT_HOOK_TOKEN" "$AGENT_KIT_TEST_MCP_TOKEN" \
  "$AGENT_KIT_TEST_QUERY_KEY" >> "$AGENT_KIT_TEST_VALUES"
# The subscription track: every built-in rule in force, one MCP server
# allowed, and thresholds of the day and of the plan usage that
# test/companion_test.py reaches.
AGENT_KIT_RULES=no-push-to-main,mcp-allow-list,no-write-outside-project
AGENT_KIT_MCP_ALLOW=docs,tracker__read_issue,plugin_p_db,claude_ai_Docs_Team
AGENT_KIT_DAY_WARN_TOKENS=5000
AGENT_KIT_DAY_STOP_COST_USD=0.5
AGENT_KIT_PLAN_WARN_PERCENT=70
AGENT_KIT_PLAN_STOP_PERCENT=90
export AGENT_KIT_PLAN_WARN_PERCENT AGENT_KIT_PLAN_STOP_PERCENT
export AGENT_KIT_PORT AGENT_KIT_TEST_MOCK_ANTHROPIC_PORT AGENT_KIT_TEST_MOCK_OPENAI_PORT AGENT_KIT_TEST_MOCK_GEMINI_PORT \
  AGENT_KIT_BUDGET_SESSION_TOKENS AGENT_KIT_BUDGET_DAY_TOKENS AGENT_KIT_CONTROL_TOKEN \
  AGENT_KIT_HOOK_TOKEN AGENT_KIT_TEST_MCP_TOKEN AGENT_KIT_TEST_QUERY_KEY AGENT_KIT_RULES AGENT_KIT_MCP_ALLOW AGENT_KIT_DAY_WARN_TOKENS AGENT_KIT_DAY_STOP_COST_USD
# The kit's state directory of the MCP tests: kit.env with the port and the
# control token for bin/agent-kit-mcp, and the directory mcp with the
# servers of test/mcp/servers.json, with the key of the run in place of
# @AGENT_KIT_TEST_QUERY_KEY@, which the proxy mounts.
# It is a temporary directory, never the kit's real state directory:
# test/mcp_test.py stops when it is not, and runs bin/agent-kit-mcp with
# HOME, CLAUDE_CONFIG_DIR, CODEX_HOME and every XDG_* directory inside it.
# Docker itself keeps the real HOME, where its own configuration is.
STATE=$(mktemp -d "${TMPDIR:-/tmp}/agent-kit-mcp.XXXXXX")
case $STATE in
  "${TMPDIR:-/tmp}"/*) ;;
  *) echo "test/run.sh: $STATE is not a temporary directory; stopping" >&2; exit 1 ;;
esac
mkdir -p "$STATE/mcp"
sed "s/@AGENT_KIT_TEST_QUERY_KEY@/$AGENT_KIT_TEST_QUERY_KEY/g" test/mcp/servers.json > "$STATE/mcp/servers.json"
printf 'AGENT_KIT_PORT=%s\nAGENT_KIT_CONTROL_TOKEN=%s\n' "$AGENT_KIT_PORT" "$AGENT_KIT_CONTROL_TOKEN" > "$STATE/kit.env"
AGENT_KIT_MCP_DIR="$STATE/mcp"
AGENT_KIT_TEST_MOCK_MCP_PORT=${AGENT_KIT_TEST_MOCK_MCP_PORT:-18433}
export AGENT_KIT_MCP_DIR AGENT_KIT_TEST_MOCK_MCP_PORT
COMPOSE="docker compose --project-name ${AGENT_KIT_TEST_PROJECT:-agent-kit-test} --project-directory $ROOT -f $ROOT/compose.yaml -f $ROOT/test/compose.test.yaml"
trap '$COMPOSE down --remove-orphans >/dev/null 2>&1 || true; rm -rf "$STATE"' EXIT
$COMPOSE down --remove-orphans >/dev/null 2>&1 || true
$COMPOSE up -d --wait
status=0
python3 -I test/proxy_test.py "$AGENT_KIT_PORT" "$AGENT_KIT_TEST_MOCK_ANTHROPIC_PORT" \
  "$AGENT_KIT_TEST_MOCK_OPENAI_PORT" "$COMPOSE logs --no-log-prefix proxy" || status=$?
if [ "$status" -eq 0 ]; then
  echo "== the subscription track: telemetry, hooks and rules"
  python3 -I test/companion_test.py "$AGENT_KIT_PORT" "$COMPOSE logs --no-log-prefix proxy" || status=$?
fi
if [ "$status" -eq 0 ]; then
  echo "== Antigravity CLI: the Gemini API, the hook and the record of tool calls"
  python3 -I test/antigravity_test.py "$AGENT_KIT_PORT" "$AGENT_KIT_TEST_MOCK_GEMINI_PORT" \
    "$COMPOSE logs --no-log-prefix proxy" || status=$?
fi
if [ "$status" -eq 0 ]; then
  echo "== MCP servers behind the kit"
  python3 -I test/mcp_test.py "$AGENT_KIT_PORT" "$AGENT_KIT_TEST_MOCK_MCP_PORT" \
    "$COMPOSE logs --no-log-prefix proxy" "$COMPOSE" "$STATE" || status=$?
fi
if [ "$status" -ne 0 ]; then
  echo "== the proxy's error log, with each value made for the run as <made value>"
  $COMPOSE logs --no-log-prefix proxy 2>&1 | grep -v '^{' | tail -40 | python3 -I -c '
import sys
values = sorted({l.strip() for l in open(sys.argv[1]) if l.strip()}, key=len, reverse=True)
text = sys.stdin.read()
for v in values:
    text = text.replace(v, "<made value>")
sys.stdout.write(text)' "$AGENT_KIT_TEST_VALUES"
  exit "$status"
fi

echo "test/run.sh: all checks passed"
