#!/bin/sh
# Checks that bin/agent-kit-connect changes the agents' settings only with
# --yes, and that undo gives back the files byte for byte. It runs in a
# temporary HOME, so the settings of the machine are never touched.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
T=$(mktemp -d "${TMPDIR:-/tmp}/agent-kit-settings.XXXXXX")
trap 'rm -rf "$T"' EXIT
# Every directory that names a configuration points into $T before
# anything runs (AGENTS.md, "Build and test"): the environment of a session
# may name the machine's own, as CLAUDE_CONFIG_DIR does for Claude Code.
export HOME="$T/home" CLAUDE_CONFIG_DIR="$T/home/.claude" CODEX_HOME="$T/home/.codex" \
  AGENT_KIT_STATE_DIR="$T/state" XDG_CONFIG_HOME="$T/xdg/config" XDG_STATE_HOME="$T/xdg/state" \
  XDG_DATA_HOME="$T/xdg/data" XDG_CACHE_HOME="$T/xdg/cache" AGENT_KIT_PORT=18499
mkdir -p "$HOME"
CONNECT="$ROOT/bin/agent-kit-connect"
# Stops the test when a directory or a target that it would write is
# outside $T.
inside() {
  case $1 in
    "$T"/*) ;;
    *) echo "settings_test: $2 ($1) is outside the temporary directory; stopping before anything is written" >&2; exit 1 ;;
  esac
}
for v in HOME CLAUDE_CONFIG_DIR CODEX_HOME AGENT_KIT_STATE_DIR XDG_CONFIG_HOME XDG_STATE_HOME XDG_DATA_HOME XDG_CACHE_HOME; do
  eval "inside \"\${$v}\" $v"
done
# Any other XDG_* directory of the environment (XDG_RUNTIME_DIR on a CI
# runner, for one) points into $T as well, then all of them are checked.
for target in $(env | sed -n 's/^\(XDG_[A-Z_]*\)=.*/\1/p'); do
  eval "export $target=\"\$T/xdg/$target\""
  eval "inside \"\${$target}\" $target"
done
# The files that plan names as its targets.
inside "$("$CONNECT" claude-code-subscription plan --data-dir "$T/plugin-data" | sed -n '1{s/ does not exist.*//;s/: apply.*//;p;}')" "the user's settings of Claude Code"
inside "$("$CONNECT" codex plan | sed -n '1{s/ does not exist.*//;s/: apply.*//;p;}')" "Codex's config.toml"
inside "$("$CONNECT" codex-subscription plan | sed -n '1{s/ does not exist.*//;s/: apply.*//;p;}')" "Codex's config.toml (subscription)"
inside "$("$CONNECT" antigravity plan | sed -n '1{s/ does not exist.*//;s/: apply.*//;p;}')" "the settings of Antigravity CLI"
inside "$("$CONNECT" antigravity-hooks plan | sed -n '1{s/^Apply writes //;s/ (mode 600).*//;p;}')" "the hook file of Antigravity CLI"
# The hook token of kit.env, made for this run. test/run.sh searches the
# output of the run for it (AGENT_KIT_TEST_VALUES).
HT=$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')
# A value that stands for a key or token of the user's own settings, which
# no plan may show. Made for this run, like HT.
SV=$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')
printf '%s\n' "$HT" "$SV" >> "${AGENT_KIT_TEST_VALUES:?test/run.sh names the file of the values of the run}"
MADE="$HT $SV"
fails=0
# The values made for this run (hex, separated by spaces). ok and not_ok
# print each of them as <made value>, also in the details of a failure.
MADE=${MADE:-}
hide() {
  h=$1
  for v in $MADE; do h=$(printf '%s\n' "$h" | sed "s/$v/<made value>/g"); done
  printf '%s' "$h"
}
ok() { echo "ok - $(hide "$1")"; }
not_ok() { echo "not ok - $(hide "$1")"; fails=$((fails + 1)); }
same() { if cmp -s "$1" "$2"; then ok "$3"; else not_ok "$3"; fi; }

# --- Claude Code, with a settings.local.json that has its own formatting
P="$T/project"
mkdir -p "$P/.claude"
printf '{"permissions":{"allow":["Bash(ls)"]},\n  "env": {"FOO": "bar"}}' > "$P/.claude/settings.local.json"
chmod 640 "$P/.claude/settings.local.json"
cp -p "$P/.claude/settings.local.json" "$T/before.json"

out=$("$CONNECT" claude-code plan --project "$P")
case $out in *'"ANTHROPIC_BASE_URL": "http://127.0.0.1:18499"'*) ok "plan shows the line it adds";; *) not_ok "plan shows the line it adds";; esac
same "$P/.claude/settings.local.json" "$T/before.json" "plan changes nothing"
if "$CONNECT" claude-code apply --project "$P" >/dev/null 2>&1; then not_ok "apply without --yes fails"; else ok "apply without --yes fails"; fi
same "$P/.claude/settings.local.json" "$T/before.json" "apply without --yes changes nothing"

"$CONNECT" claude-code apply --yes --project "$P" >/dev/null
v=$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["env"]["ANTHROPIC_BASE_URL"], d["env"]["FOO"], d["permissions"]["allow"][0])' "$P/.claude/settings.local.json")
[ "$v" = "http://127.0.0.1:18499 bar Bash(ls)" ] && ok "apply sets ANTHROPIC_BASE_URL and keeps the rest" || not_ok "apply sets ANTHROPIC_BASE_URL and keeps the rest ($v)"
"$CONNECT" claude-code apply --yes --project "$P" >/dev/null && ok "apply again is accepted" || not_ok "apply again is accepted"
"$CONNECT" claude-code undo --project "$P" >/dev/null
same "$P/.claude/settings.local.json" "$T/before.json" "undo restores settings.local.json byte for byte"
m=$(ls -l "$P/.claude/settings.local.json" | cut -c1-10)
[ "$m" = "-rw-r-----" ] && ok "undo restores the mode" || not_ok "undo restores the mode ($m)"
out=$("$CONNECT" claude-code undo --project "$P")
case $out in *"nothing to undo"*) ok "a second undo does nothing";; *) not_ok "a second undo does nothing";; esac

# --- Claude Code, without .claude/ in the project
P2="$T/project2"
mkdir -p "$P2"
"$CONNECT" claude-code apply --yes --project "$P2" >/dev/null
[ -f "$P2/.claude/settings.local.json" ] && ok "apply creates settings.local.json" || not_ok "apply creates settings.local.json"
"$CONNECT" claude-code undo --project "$P2" >/dev/null
[ ! -e "$P2/.claude" ] && ok "undo removes the file and the directory that apply created" || not_ok "undo removes the file and the directory that apply created"

# --- Claude Code, edited by the user after apply
"$CONNECT" claude-code apply --yes --project "$P" >/dev/null
printf '{}\n' > "$P/.claude/settings.local.json"
if "$CONNECT" claude-code undo --project "$P" >/dev/null 2>&1; then not_ok "undo refuses a file changed after apply"; else ok "undo refuses a file changed after apply"; fi
[ "$(cat "$P/.claude/settings.local.json")" = "{}" ] && ok "the refused undo leaves the file" || not_ok "the refused undo leaves the file"
"$CONNECT" claude-code undo --force --project "$P" >/dev/null
same "$P/.claude/settings.local.json" "$T/before.json" "undo --force restores the copy kept before apply"

# --- Claude Code, which saves a permission grant after apply
"$CONNECT" claude-code apply --yes --project "$P" >/dev/null
python3 -I -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["permissions"]["allow"].append("Bash(make)"); open(p,"w").write(json.dumps(d, indent=2))' "$P/.claude/settings.local.json"
"$CONNECT" claude-code undo --project "$P" >/dev/null && ok "undo accepts a file that the agent changed after apply" || not_ok "undo accepts a file that the agent changed after apply"
v=$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(sorted(d["env"]), d["permissions"]["allow"])' "$P/.claude/settings.local.json")
[ "$v" = "['FOO'] ['Bash(ls)', 'Bash(make)']" ] && ok "undo removes only ANTHROPIC_BASE_URL and keeps the agent's change" || not_ok "undo removes only ANTHROPIC_BASE_URL and keeps the agent's change ($v)"
cp -p "$T/before.json" "$P/.claude/settings.local.json"

P3="$T/project3"
mkdir -p "$P3"
"$CONNECT" claude-code apply --yes --project "$P3" >/dev/null
printf '{"env":{"ANTHROPIC_BASE_URL":"http://127.0.0.1:18499"},"permissions":{"allow":["Read"]}}\n' > "$P3/.claude/settings.local.json"
"$CONNECT" claude-code undo --project "$P3" >/dev/null
v=$(cat "$P3/.claude/settings.local.json" | tr -d ' \n')
[ "$v" = '{"permissions":{"allow":["Read"]}}' ] && ok "undo of a file that apply created keeps what the agent added" || not_ok "undo of a file that apply created keeps what the agent added ($v)"

# --- Codex, with a config.toml without a final newline
mkdir -p "$CODEX_HOME"
printf 'model = "gpt-x"\n\n[profiles.old]\nmodel = "y"' > "$CODEX_HOME/config.toml"
cp -p "$CODEX_HOME/config.toml" "$T/before.toml"
out=$("$CONNECT" codex plan)
case $out in *'base_url = "http://127.0.0.1:18499/v1"'*'wire_api = "responses"'*'model_provider = "ngx_mruby_agent_kit"'*) ok "codex plan shows the provider and the profile";; *) not_ok "codex plan shows the provider and the profile";; esac
same "$CODEX_HOME/config.toml" "$T/before.toml" "codex plan changes nothing"
"$CONNECT" codex apply --yes >/dev/null
grep -q '^\[model_providers.ngx_mruby_agent_kit\]$' "$CODEX_HOME/config.toml" && ok "codex apply appends the provider" || not_ok "codex apply appends the provider"
grep -q '^env_key = "OPENAI_API_KEY"$' "$CODEX_HOME/config.toml" && ok "codex provider names env_key" || not_ok "codex provider names env_key"
[ -f "$CODEX_HOME/agent-kit.config.toml" ] && ok "codex apply writes the profile file" || not_ok "codex apply writes the profile file"
if python3 -I -c 'import sys, tomllib' 2>/dev/null; then
  python3 -I -c 'import sys, tomllib; d=tomllib.load(open(sys.argv[1],"rb")); p=d["model_providers"]["ngx_mruby_agent_kit"]; assert p["wire_api"]=="responses" and p["base_url"]=="http://127.0.0.1:18499/v1"; tomllib.load(open(sys.argv[2],"rb"))' "$CODEX_HOME/config.toml" "$CODEX_HOME/agent-kit.config.toml" \
    && ok "codex files parse as TOML" || not_ok "codex files parse as TOML"
else
  echo "skip - codex files parse as TOML (python3 has no tomllib)"
fi
"$CONNECT" codex undo >/dev/null
same "$CODEX_HOME/config.toml" "$T/before.toml" "codex undo restores config.toml byte for byte"
[ ! -e "$CODEX_HOME/agent-kit.config.toml" ] && ok "codex undo removes the profile file" || not_ok "codex undo removes the profile file"

# --- Codex, which saves a trusted project after apply
"$CONNECT" codex apply --yes >/dev/null
printf '\n[projects."/work"]\ntrust_level = "trusted"\n' >> "$CODEX_HOME/config.toml"
"$CONNECT" codex undo >/dev/null && ok "codex undo accepts a config.toml that Codex changed after apply" || not_ok "codex undo accepts a config.toml that Codex changed after apply"
{ cat "$T/before.toml"; printf '\n\n[projects."/work"]\ntrust_level = "trusted"\n'; } > "$T/expected.toml"
same "$CODEX_HOME/config.toml" "$T/expected.toml" "codex undo removes only the appended block and keeps the trusted project"
[ ! -e "$CODEX_HOME/agent-kit.config.toml" ] && ok "codex undo removes the profile file then" || not_ok "codex undo removes the profile file then"
cp -p "$T/before.toml" "$CODEX_HOME/config.toml"

# --- Codex, with an edited profile: undo changes nothing
"$CONNECT" codex apply --yes >/dev/null
cp -p "$CODEX_HOME/config.toml" "$T/applied.toml"
printf 'model = "other"\n' >> "$CODEX_HOME/agent-kit.config.toml"
if "$CONNECT" codex undo >/dev/null 2>&1; then not_ok "codex undo refuses an edited profile file"; else ok "codex undo refuses an edited profile file"; fi
same "$CODEX_HOME/config.toml" "$T/applied.toml" "the refused codex undo leaves config.toml as it was"
[ -f "$CODEX_HOME/agent-kit.config.toml" ] && ok "the refused codex undo leaves the profile file" || not_ok "the refused codex undo leaves the profile file"
"$CONNECT" codex undo --force >/dev/null
same "$CODEX_HOME/config.toml" "$T/before.toml" "codex undo --force restores config.toml"

# --- Codex, with config.toml as a symbolic link
mkdir -p "$T/dotfiles"
mv "$CODEX_HOME/config.toml" "$T/dotfiles/config.toml"
ln -s "$T/dotfiles/config.toml" "$CODEX_HOME/config.toml"
"$CONNECT" codex apply --yes >/dev/null
[ -L "$CODEX_HOME/config.toml" ] && grep -q ngx_mruby_agent_kit "$T/dotfiles/config.toml" && ok "codex apply writes through a symbolic link and keeps it" || not_ok "codex apply writes through a symbolic link and keeps it"
"$CONNECT" codex undo >/dev/null
[ -L "$CODEX_HOME/config.toml" ] && ok "codex undo keeps the symbolic link" || not_ok "codex undo keeps the symbolic link"
same "$T/dotfiles/config.toml" "$T/before.toml" "codex undo restores the linked file byte for byte"

# --- Codex, without CODEX_HOME
rm -rf "$CODEX_HOME"
"$CONNECT" codex apply --yes >/dev/null
"$CONNECT" codex undo >/dev/null
[ ! -e "$CODEX_HOME" ] && ok "codex undo removes what apply created" || not_ok "codex undo removes what apply created"

# --- Claude Code, subscription track: ~/.claude/settings.json and the hook files
mkdir -p "$AGENT_KIT_STATE_DIR" "$HOME/.claude"
printf 'AGENT_KIT_PORT=18499\nAGENT_KIT_HOOK_TOKEN=%s\n' "$HT" > "$AGENT_KIT_STATE_DIR/kit.env"
U="$HOME/.claude/settings.json"
D="$T/plugin-data"
printf '{\n    "model": "opus",\n    "env": {"KEEP": "1"},\n    "permissions": {"allow": ["Bash(ls)"]}\n}' > "$U"
chmod 600 "$U"
cp -p "$U" "$T/before-user.json"
out=$("$CONNECT" claude-code-subscription plan --data-dir "$D")
case $out in *'"OTEL_EXPORTER_OTLP_LOGS_PROTOCOL": "http/json"'*'"OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": "http://127.0.0.1:18499/otlp/v1/logs"'*'hook.curl'*) ok "subscription plan shows the telemetry lines and the hook file";; *) not_ok "subscription plan shows the telemetry lines and the hook file";; esac
case $out in *"$HT"*) not_ok "subscription plan does not show the hook token";; *) ok "subscription plan does not show the hook token";; esac
same "$U" "$T/before-user.json" "subscription plan changes nothing"
[ ! -e "$D" ] && ok "subscription plan writes no hook file" || not_ok "subscription plan writes no hook file"
if "$CONNECT" claude-code-subscription apply --data-dir "$D" >/dev/null 2>&1; then not_ok "subscription apply without --yes fails"; else ok "subscription apply without --yes fails"; fi
same "$U" "$T/before-user.json" "subscription apply without --yes changes nothing"
"$CONNECT" claude-code-subscription apply --yes --data-dir "$D" >/dev/null
v=$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); e=d["env"]; print(e["CLAUDE_CODE_ENABLE_TELEMETRY"], e["OTEL_LOGS_EXPORTER"], e["OTEL_EXPORTER_OTLP_LOGS_PROTOCOL"], e["OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"], e["KEEP"], d["model"])' "$U" || true)
[ "$v" = "1 otlp http/json http://127.0.0.1:18499/otlp/v1/logs 1 opus" ] && ok "subscription apply sets the telemetry variables and keeps the rest" || not_ok "subscription apply sets the telemetry variables and keeps the rest ($v)"
grep -q 'url = "http://127.0.0.1:18499/hooks/claude-code"' "$D/hook.curl" && grep -q "Bearer $HT" "$D/hook.curl" \
  && ok "subscription apply writes the URL and the token into hook.curl" || not_ok "subscription apply writes the URL and the token into hook.curl"
m=$(ls -l "$D/hook.curl" | cut -c1-10)
[ "$m" = "-rw-------" ] && ok "hook.curl is readable by its owner only" || not_ok "hook.curl is readable by its owner only ($m)"
[ ! -e "$D/hook-block-on-failure" ] && ok "the hook fails open by default" || not_ok "the hook fails open by default"
"$CONNECT" claude-code-subscription apply --yes --block-on-failure --data-dir "$D" >/dev/null
[ -e "$D/hook-block-on-failure" ] && ok "--block-on-failure makes the hook block" || not_ok "--block-on-failure makes the hook block"
# The setup run again without --block-on-failure lets calls go on again.
"$CONNECT" claude-code-subscription apply --yes --data-dir "$D" >/dev/null
[ ! -e "$D/hook-block-on-failure" ] && [ -e "$D/hook.curl" ] && ok "apply again without --block-on-failure removes hook-block-on-failure" || not_ok "apply again without --block-on-failure removes hook-block-on-failure"
"$CONNECT" claude-code-subscription apply --yes --block-on-failure --data-dir "$D" >/dev/null
"$CONNECT" claude-code-subscription undo --data-dir "$D" >/dev/null
same "$U" "$T/before-user.json" "subscription undo restores settings.json byte for byte"
m=$(ls -l "$U" | cut -c1-10)
[ "$m" = "-rw-------" ] && ok "subscription undo restores the mode" || not_ok "subscription undo restores the mode ($m)"
[ ! -e "$D/hook.curl" ] && [ ! -e "$D/hook-block-on-failure" ] && ok "subscription undo removes the hook files" || not_ok "subscription undo removes the hook files"

# Claude Code saves a setting of its own after apply: undo keeps it.
"$CONNECT" claude-code-subscription apply --yes --data-dir "$D" >/dev/null
python3 -I -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["permissions"]["allow"].append("Bash(make)"); open(p,"w").write(json.dumps(d, indent=2))' "$U"
"$CONNECT" claude-code-subscription undo --data-dir "$D" >/dev/null && ok "subscription undo accepts a file that the agent changed" || not_ok "subscription undo accepts a file that the agent changed"
v=$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(sorted(d["env"]), d["permissions"]["allow"], d["model"])' "$U")
[ "$v" = "['KEEP'] ['Bash(ls)', 'Bash(make)'] opus" ] && ok "subscription undo removes only its variables" || not_ok "subscription undo removes only its variables ($v)"
cp -p "$T/before-user.json" "$U"

# An edited variable: undo refuses, and --force restores the copy.
"$CONNECT" claude-code-subscription apply --yes --data-dir "$D" >/dev/null
python3 -I -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["env"]["OTEL_LOGS_EXPORTER"]="console"; open(p,"w").write(json.dumps(d))' "$U"
cp -p "$U" "$T/edited-user.json"
if "$CONNECT" claude-code-subscription undo --data-dir "$D" >/dev/null 2>&1; then not_ok "subscription undo refuses an edited variable"; else ok "subscription undo refuses an edited variable"; fi
same "$U" "$T/edited-user.json" "the refused subscription undo leaves settings.json"
"$CONNECT" claude-code-subscription undo --force --data-dir "$D" >/dev/null
same "$U" "$T/before-user.json" "subscription undo --force restores the copy"

# Telemetry already exported elsewhere: apply refuses and changes nothing.
printf '{"env": {"OTEL_EXPORTER_OTLP_ENDPOINT": "https://collector.example.test"}}\n' > "$U"
cp -p "$U" "$T/other.json"
if "$CONNECT" claude-code-subscription apply --yes --data-dir "$D" >/dev/null 2>&1; then not_ok "subscription apply refuses a collector of the user"; else ok "subscription apply refuses a collector of the user"; fi
same "$U" "$T/other.json" "the refused subscription apply leaves settings.json"

# No settings.json and no ~/.claude, and no CLAUDE_CONFIG_DIR: the default
# is ~/.claude in the temporary HOME, and undo removes what apply created.
rm -rf "$HOME/.claude"
env -u CLAUDE_CONFIG_DIR "$CONNECT" claude-code-subscription apply --yes --data-dir "$D" >/dev/null
[ -f "$U" ] && ok "subscription apply creates settings.json" || not_ok "subscription apply creates settings.json"
env -u CLAUDE_CONFIG_DIR "$CONNECT" claude-code-subscription undo --data-dir "$D" >/dev/null
[ ! -e "$HOME/.claude" ] && ok "subscription undo removes the file and the directory that apply created" || not_ok "subscription undo removes the file and the directory that apply created"

# Without kit.env's hook token, apply refuses before it writes.
rm "$AGENT_KIT_STATE_DIR/kit.env"
if "$CONNECT" claude-code-subscription apply --yes --data-dir "$D" >/dev/null 2>&1; then not_ok "subscription apply needs the hook token"; else ok "subscription apply needs the hook token"; fi
[ ! -e "$HOME/.claude" ] && ok "the refused subscription apply writes no settings" || not_ok "the refused subscription apply writes no settings"

# CLAUDE_CONFIG_DIR moves the user's settings, as it moves Claude Code's.
printf 'AGENT_KIT_HOOK_TOKEN=%s\n' "$HT" > "$AGENT_KIT_STATE_DIR/kit.env"
CLAUDE_CONFIG_DIR="$T/config" "$CONNECT" claude-code-subscription apply --yes --data-dir "$D" >/dev/null
[ -f "$T/config/settings.json" ] && [ ! -e "$HOME/.claude" ] && ok "subscription apply follows CLAUDE_CONFIG_DIR" || not_ok "subscription apply follows CLAUDE_CONFIG_DIR"
CLAUDE_CONFIG_DIR="$T/config" "$CONNECT" claude-code-subscription undo --data-dir "$D" >/dev/null
[ ! -e "$T/config" ] && ok "subscription undo follows CLAUDE_CONFIG_DIR" || not_ok "subscription undo follows CLAUDE_CONFIG_DIR"

# --- Claude Code, the plan usage option: statusLine wraps the command that was there
mkdir -p "$HOME/.claude"
printf 'AGENT_KIT_PORT=18499\nAGENT_KIT_HOOK_TOKEN=%s\n' "$HT" > "$AGENT_KIT_STATE_DIR/kit.env"
printf '{\n  "statusLine": {"type": "command", "command": "echo \\"my line\\"; cat >/dev/null", "padding": 1, "refreshInterval": 5},\n  "env": {"KEEP": "1"}\n}\n' > "$U"
cp -p "$U" "$T/before-sl.json"
out=$("$CONNECT" claude-code-subscription plan --plan-usage --data-dir "$D")
case $out in *'"OTEL_LOGS_EXPORTER": "otlp"'*'statusline'*'the other keys of statusLine stay: padding, refreshInterval'*'plan-usage'*'the session id and the used percentage'*) ok "plan usage plan shows the telemetry, the status line, the keys it keeps and every field it sends";; *) not_ok "plan usage plan shows the telemetry, the status line, the keys it keeps and every field it sends ($out)";; esac
case $out in *'my line'*) not_ok "plan usage plan does not show the status line command that it wraps";; *) ok "plan usage plan does not show the status line command that it wraps";; esac
same "$U" "$T/before-sl.json" "plan usage plan changes nothing"
[ ! -e "$D/statusline" ] && ok "plan usage plan writes no status line command" || not_ok "plan usage plan writes no status line command"
if "$CONNECT" claude-code-subscription apply --plan-usage --data-dir "$D" >/dev/null 2>&1; then not_ok "plan usage apply without --yes fails"; else ok "plan usage apply without --yes fails"; fi
[ ! -e "$D/statusline" ] && [ ! -e "$D/hook.curl" ] && ok "plan usage apply without --yes copies no status line command" || not_ok "plan usage apply without --yes copies no status line command"
same "$U" "$T/before-sl.json" "plan usage apply without --yes changes nothing"
"$CONNECT" claude-code-subscription apply --yes --plan-usage --data-dir "$D" >/dev/null
v=$(python3 -I -c 'import json,os,sys,shlex; d=json.load(open(sys.argv[1])); s=d["statusLine"]; w=shlex.split(s["command"]); print(w[0]==os.path.abspath(sys.argv[2]), w[1], s["padding"], s["refreshInterval"], s["type"], d["env"]["OTEL_LOGS_EXPORTER"])' "$U" "$D/statusline")
[ "$v" = 'True echo "my line"; cat >/dev/null 1 5 command otlp' ] && ok "plan usage apply wraps the status line and keeps its keys" || not_ok "plan usage apply wraps the status line and keeps its keys ($v)"
[ -x "$D/statusline" ] && cmp -s "$D/statusline" "$ROOT/bin/agent-kit-statusline" && ok "plan usage apply copies the status line command into the data directory" || not_ok "plan usage apply copies the status line command into the data directory"
cmd=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["statusLine"]["command"])' "$U")
out=$(printf '{"session_id":"s","rate_limits":{"five_hour":{"used_percentage":10,"resets_at":1}}}' | sh -c "$cmd"; echo "exit=$?")
[ "$out" = "my line
exit=0" ] && ok "the status line shows the output of the command that it wraps" || not_ok "the status line shows the output of the command that it wraps ($out)"
out=$(set +e; printf '{}' | "$D/statusline" 'echo partial; exit 3'; echo "exit=$?")
[ "$out" = "partial
exit=3" ] && ok "the status line keeps the exit status of the command that it wraps" || not_ok "the status line keeps the exit status of the command that it wraps ($out)"
out=$(printf '{}' | "$D/statusline"; echo "exit=$?")
[ "$out" = "exit=0" ] && ok "the status line without a command prints nothing" || not_ok "the status line without a command prints nothing ($out)"
python3 -I -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["statusLine"]["command"]="echo mine"; open(p,"w").write(json.dumps(d, indent=2))' "$U"
cp -p "$U" "$T/edited-sl.json"
if "$CONNECT" claude-code-subscription undo --data-dir "$D" >/dev/null 2>&1; then not_ok "plan usage undo refuses a status line changed after apply"; else ok "plan usage undo refuses a status line changed after apply"; fi
same "$U" "$T/edited-sl.json" "the refused plan usage undo keeps the status line that the user set"
[ -e "$D/statusline" ] && [ -e "$D/hook.curl" ] && ok "the refused plan usage undo keeps the files of the data directory" || not_ok "the refused plan usage undo keeps the files of the data directory"
"$CONNECT" claude-code-subscription undo --force --data-dir "$D" >/dev/null
same "$U" "$T/before-sl.json" "plan usage undo --force restores settings.json byte for byte"
"$CONNECT" claude-code-subscription apply --yes --plan-usage --data-dir "$D" >/dev/null
"$CONNECT" claude-code-subscription undo --data-dir "$D" >/dev/null
same "$U" "$T/before-sl.json" "plan usage undo restores settings.json byte for byte"
[ ! -e "$D/statusline" ] && [ ! -e "$D/hook.curl" ] && ok "plan usage undo removes the status line command and the hook file" || not_ok "plan usage undo removes the status line command and the hook file"

# The option added after the track: two records on one file, undone together.
"$CONNECT" claude-code-subscription apply --yes --data-dir "$D" >/dev/null
out=$("$CONNECT" claude-code-subscription plan --plan-usage --data-dir "$D")
case $out in *'set up already'*'statusline'*) ok "the option can be added to a track that is set up";; *) not_ok "the option can be added to a track that is set up ($out)";; esac
"$CONNECT" claude-code-subscription apply --yes --plan-usage --data-dir "$D" >/dev/null
python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); assert "statusline" in d["statusLine"]["command"] and d["env"]["OTEL_LOGS_EXPORTER"]=="otlp"' "$U" \
  && ok "the option added later writes the status line beside the telemetry" || not_ok "the option added later writes the status line beside the telemetry"
python3 -I -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["model"]="sonnet"; open(p,"w").write(json.dumps(d, indent=2))' "$U"
"$CONNECT" claude-code-subscription undo --data-dir "$D" >/dev/null
v=$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["statusLine"]["command"], sorted(d["env"]), d["model"])' "$U")
[ "$v" = "echo \"my line\"; cat >/dev/null ['KEEP'] sonnet" ] && ok "undo after a change of Claude Code puts the status line back and keeps the change" || not_ok "undo after a change of Claude Code puts the status line back and keeps the change ($v)"

# No status line before: undo removes the key.
printf '{"env": {"KEEP": "1"}}\n' > "$U"
cp -p "$U" "$T/before-nosl.json"
"$CONNECT" claude-code-subscription apply --yes --plan-usage --data-dir "$D" >/dev/null
v=$(python3 -I -c 'import json,sys,shlex; print(len(shlex.split(json.load(open(sys.argv[1]))["statusLine"]["command"])))' "$U")
[ "$v" = "1" ] && ok "without a status line, the command has no argument" || not_ok "without a status line, the command has no argument ($v)"
"$CONNECT" claude-code-subscription undo --data-dir "$D" >/dev/null
same "$U" "$T/before-nosl.json" "undo removes the status line that apply added"

# The plan names the documented cases in which Claude Code would not run
# the status line of the user's settings.
printf '{"disableAllHooks": true}\n' > "$U"
mkdir -p "$T/slproject/.claude"
printf '{"statusLine": {"type": "command", "command": "echo project"}}\n' > "$T/slproject/.claude/settings.json"
out=$("$CONNECT" claude-code-subscription plan --plan-usage --data-dir "$D" --project "$T/slproject")
case $out in *"$U sets disableAllHooks to true"*) ok "plan usage plan warns of disableAllHooks in the user's settings";; *) not_ok "plan usage plan warns of disableAllHooks in the user's settings ($out)";; esac
case $out in *"/slproject/.claude/settings.json sets its own statusLine"*) ok "plan usage plan warns of a project's statusLine";; *) not_ok "plan usage plan warns of a project's statusLine ($out)";; esac
case $out in *"workspace trust"*) ok "plan usage plan says that the folder must be trusted";; *) not_ok "plan usage plan says that the folder must be trusted";; esac

# The plans show only what apply adds: no value of the user's around it.
printf '{\n    "env": {\n        "ANTHROPIC_API_KEY": "%s"\n    },\n    "statusLine": {"type": "command", "command": "TOKEN=%s ~/bin/line"}\n}\n' "$SV" "$SV" > "$U"
out=$("$CONNECT" claude-code-subscription plan --plan-usage --data-dir "$D")
case $out in *"$SV"*) not_ok "the subscription plan shows no value of the user's settings ($out)";; *) ok "the subscription plan shows no value of the user's settings";; esac
case $out in *"its layout changes"*) ok "the subscription plan says that the file is written back indented by two spaces";; *) not_ok "the subscription plan says that the file is written back indented by two spaces";; esac
mkdir -p "$T/secretproject/.claude"
printf '{"env": {"ANTHROPIC_AUTH_TOKEN": "%s"}}' "$SV" > "$T/secretproject/.claude/settings.local.json"
out=$("$CONNECT" claude-code plan --project "$T/secretproject")
case $out in *"$SV"*) not_ok "the API key track's plan shows no value of the user's settings ($out)";; *'"ANTHROPIC_BASE_URL": "http://127.0.0.1:18499"'*) ok "the API key track's plan shows no value of the user's settings";; *) not_ok "the API key track's plan shows its line ($out)";; esac

# A status line that is not a command is refused.
printf '{"statusLine": "text"}\n' > "$U"
if "$CONNECT" claude-code-subscription apply --yes --plan-usage --data-dir "$D" >/dev/null 2>&1; then not_ok "the option refuses a status line that is not a command"; else ok "the option refuses a status line that is not a command"; fi
rm -f "$U"; rm -rf "$D"

# --- Codex, subscription track: [otel] in config.toml and the hook file
H="$AGENT_KIT_STATE_DIR/codex"
mkdir -p "$CODEX_HOME"
printf 'model = "gpt-x"\n\n[projects."/work"]\ntrust_level = "trusted"' > "$CODEX_HOME/config.toml"
cp -p "$CODEX_HOME/config.toml" "$T/before-cx.toml"
out=$("$CONNECT" codex-subscription plan)
case $out in *'[otel]'*'exporter = { otlp-http = { endpoint = "http://127.0.0.1:18499/otlp/v1/logs", protocol = "json" } }'*'/hooks/codex'*) ok "codex subscription plan shows the [otel] table and the hook file";; *) not_ok "codex subscription plan shows the [otel] table and the hook file ($out)";; esac
case $out in *"$HT"*) not_ok "codex subscription plan does not show the hook token";; *) ok "codex subscription plan does not show the hook token";; esac
same "$CODEX_HOME/config.toml" "$T/before-cx.toml" "codex subscription plan changes nothing"
if "$CONNECT" codex-subscription apply >/dev/null 2>&1; then not_ok "codex subscription apply without --yes fails"; else ok "codex subscription apply without --yes fails"; fi
"$CONNECT" codex-subscription apply --yes >/dev/null
if python3 -I -c 'import tomllib' 2>/dev/null; then
  python3 -I -c 'import sys, tomllib; d=tomllib.load(open(sys.argv[1],"rb")); e=d["otel"]["exporter"]["otlp-http"]; assert e=={"endpoint":"http://127.0.0.1:18499/otlp/v1/logs","protocol":"json"}, e; assert d["projects"]["/work"]["trust_level"]=="trusted"' "$CODEX_HOME/config.toml" \
    && ok "codex subscription apply appends [otel] with the exporter, and the file parses" || not_ok "codex subscription apply appends [otel] with the exporter, and the file parses"
else
  echo "skip - codex subscription config.toml parses as TOML (python3 has no tomllib)"
fi
grep -q 'url = "http://127.0.0.1:18499/hooks/codex"' "$H/hook.curl" && [ "$(ls -l "$H/hook.curl" | cut -c1-10)" = "-rw-------" ] \
  && ok "codex subscription apply writes hook.curl for /hooks/codex, mode 600" || not_ok "codex subscription apply writes hook.curl for /hooks/codex, mode 600"
"$CONNECT" codex-subscription undo >/dev/null
same "$CODEX_HOME/config.toml" "$T/before-cx.toml" "codex subscription undo restores config.toml byte for byte"
[ ! -e "$H/hook.curl" ] && ok "codex subscription undo removes hook.curl" || not_ok "codex subscription undo removes hook.curl"

# An [otel] table of the user's: the line goes under its header, and undo takes it out.
printf 'model = "gpt-x"\n\n[otel]\nlog_user_prompt = false\n\n[otel.tool_result]\nmax_bytes = 10\n' > "$CODEX_HOME/config.toml"
cp -p "$CODEX_HOME/config.toml" "$T/before-otel.toml"
"$CONNECT" codex-subscription apply --yes >/dev/null
[ "$(grep -c '^\[otel\]$' "$CODEX_HOME/config.toml")" = "1" ] && sed -n '/^\[otel\]$/{n;n;p;}' "$CODEX_HOME/config.toml" | grep -q '^exporter = ' \
  && ok "codex subscription apply adds the exporter under the [otel] that is there" || not_ok "codex subscription apply adds the exporter under the [otel] that is there"
printf '\n[projects."/x"]\ntrust_level = "trusted"\n' >> "$CODEX_HOME/config.toml"
"$CONNECT" codex-subscription undo >/dev/null
{ cat "$T/before-otel.toml"; printf '\n[projects."/x"]\ntrust_level = "trusted"\n'; } > "$T/expected-otel.toml"
same "$CODEX_HOME/config.toml" "$T/expected-otel.toml" "codex subscription undo removes only its line and keeps what Codex added"

# The inserted line edited after apply: undo refuses, --force restores.
cp -p "$CODEX_HOME/config.toml" "$T/before-insert.toml"
"$CONNECT" codex-subscription apply --yes >/dev/null
sed -i.bak 's/protocol = "json"/protocol = "json" /' "$CODEX_HOME/config.toml" && rm -f "$CODEX_HOME/config.toml.bak"
cp -p "$CODEX_HOME/config.toml" "$T/edited-insert.toml"
if "$CONNECT" codex-subscription undo >/dev/null 2>&1; then not_ok "codex subscription undo refuses an inserted line changed after apply"; else ok "codex subscription undo refuses an inserted line changed after apply"; fi
same "$CODEX_HOME/config.toml" "$T/edited-insert.toml" "the refused codex subscription undo leaves config.toml"
"$CONNECT" codex-subscription undo --force >/dev/null
same "$CODEX_HOME/config.toml" "$T/before-insert.toml" "codex subscription undo --force restores the copy"

# The plans show only the lines that apply adds, not the lines around them.
printf '[mcp_servers.docs]\nurl = "https://mcp.example.test"\nhttp_headers = { "Authorization" = "Bearer %s" }\n' "$SV" > "$CODEX_HOME/config.toml"
out=$("$CONNECT" codex-subscription plan)
case $out in *"$SV"*) not_ok "codex subscription plan shows no line of the user's ($out)";; *'exporter = { otlp-http'*) ok "codex subscription plan shows no line of the user's";; *) not_ok "codex subscription plan shows its lines ($out)";; esac
out=$("$CONNECT" codex plan)
case $out in *"$SV"*) not_ok "codex plan shows no line of the user's ($out)";; *'base_url = "http://127.0.0.1:18499/v1"'*) ok "codex plan shows no line of the user's";; *) not_ok "codex plan shows its lines ($out)";; esac
printf 'bearer_token = "%s"\n[otel]\nenvironment = "%s"\n' "$SV" "$SV" > "$CODEX_HOME/config.toml"
out=$("$CONNECT" codex-subscription plan)
case $out in *"$SV"*) not_ok "codex subscription plan shows no line around the [otel] header ($out)";; *'(under the line [otel])'*) ok "codex subscription plan shows no line around the [otel] header";; *) not_ok "codex subscription plan says where it inserts ($out)";; esac

# An exporter that is there already, or otel in another form: apply refuses,
# with Python's tomllib and without it (before Python 3.11, the line checks
# alone decide). Each form has the message of the check that finds it.
NOTOML=$T/notoml.py
printf 'import runpy, sys\nsys.modules["tomllib"] = None\nsys.argv = sys.argv[1:]\nrunpy.run_path(sys.argv[0], run_name="__main__")\n' > "$NOTOML"
python3 -I "$NOTOML" "$ROOT/scripts/agent_settings.py" codex-subscription plan >/dev/null 2>&1 || true
for case in \
    'exporter in [otel]|[otel]\nexporter = "none"\n' \
    'exporter in [otel]|[otel]\nexporter.otlp-http.endpoint = "https://collector.example.test/v1/logs"\n' \
    'exporter in [otel]|['"'"'otel'"'"']\n"exporter" . otlp-http.protocol = "json"\n' \
    'an exporter of [otel]|[otel.exporter.otlp-http]\nendpoint = "https://collector.example.test/v1/logs"\nprotocol = "binary"\n' \
    'an exporter of [otel]|["otel".'"'"'exporter'"'"']\nnone = {}\n' \
    'dotted key or an inline table|otel.exporter = "none"\n' \
    'dotted key or an inline table|'"'"'otel'"'"' = { exporter = "none" }\n'; do
  want=${case%%|*}; form=${case#*|}
  printf "$form" > "$CODEX_HOME/config.toml"
  cp -p "$CODEX_HOME/config.toml" "$T/refused.toml"
  for py in with without; do
    if [ $py = with ]; then
      python3 -I -c 'import tomllib' 2>/dev/null || { echo "skip - codex subscription apply with tomllib (python3 has none)"; continue; }
      err=$(python3 -I "$ROOT/scripts/agent_settings.py" codex-subscription apply --yes 2>&1 >/dev/null) && st=0 || st=$?
    else
      err=$(python3 -I "$NOTOML" "$ROOT/scripts/agent_settings.py" codex-subscription apply --yes 2>&1 >/dev/null) && st=0 || st=$?
    fi
    case "$st $err" in
      "0 "*) not_ok "codex subscription apply $py tomllib refuses: $form" ;;
      *"$want"*) ok "codex subscription apply $py tomllib refuses ($want)" ;;
      *) not_ok "codex subscription apply $py tomllib refuses with the message of its check ($want): $err" ;;
    esac
    same "$CODEX_HOME/config.toml" "$T/refused.toml" "the refused codex subscription apply leaves config.toml"
  done
done
[ ! -e "$H/hook.curl" ] && ok "a refused codex subscription apply writes no hook file" || not_ok "a refused codex subscription apply writes no hook file"

# Lines added under the appended [otel] after apply: undo refuses, --force restores.
printf 'model = "gpt-x"\n' > "$CODEX_HOME/config.toml"
cp -p "$CODEX_HOME/config.toml" "$T/before-add.toml"
"$CONNECT" codex-subscription apply --yes >/dev/null
printf 'log_user_prompt = true\n' >> "$CODEX_HOME/config.toml"
if "$CONNECT" codex-subscription undo >/dev/null 2>&1; then not_ok "codex subscription undo refuses lines added under its table"; else ok "codex subscription undo refuses lines added under its table"; fi
"$CONNECT" codex-subscription undo --force >/dev/null
same "$CODEX_HOME/config.toml" "$T/before-add.toml" "codex subscription undo --force restores the copy"

# Both Codex tracks on one config.toml: each undo keeps the other's change.
# (Each apply ends a last line without a newline with one, which an undo
# that removes its lines leaves; so this file ends with a newline.)
printf 'model = "gpt-x"\n\n[projects."/work"]\ntrust_level = "trusted"\n' > "$CODEX_HOME/config.toml"
cp -p "$CODEX_HOME/config.toml" "$T/before-both.toml"
"$CONNECT" codex apply --yes >/dev/null
"$CONNECT" codex-subscription apply --yes >/dev/null
"$CONNECT" codex undo >/dev/null
grep -q '^\[otel\]$' "$CODEX_HOME/config.toml" && ! grep -q ngx_mruby_agent_kit "$CODEX_HOME/config.toml" \
  && ok "undo of the API key track keeps the [otel] table of the subscription track" || not_ok "undo of the API key track keeps the [otel] table of the subscription track"
"$CONNECT" codex-subscription undo >/dev/null
same "$CODEX_HOME/config.toml" "$T/before-both.toml" "then undo of the subscription track gives back config.toml byte for byte"
cp -p "$T/before-cx.toml" "$CODEX_HOME/config.toml"
"$CONNECT" codex-subscription apply --yes >/dev/null
"$CONNECT" codex apply --yes >/dev/null
"$CONNECT" codex undo >/dev/null
"$CONNECT" codex-subscription undo >/dev/null
same "$CODEX_HOME/config.toml" "$T/before-cx.toml" "undo in the order of apply gives back config.toml byte for byte"

# undo --force of one Codex setup while the other is set up undoes both,
# back to the copy kept before the first of them, in either order.
for first in codex-subscription codex; do
  if [ $first = codex ]; then second=codex-subscription; else second=codex; fi
  cp -p "$T/before-cx.toml" "$CODEX_HOME/config.toml"
  "$CONNECT" $first apply --yes >/dev/null
  "$CONNECT" $second apply --yes >/dev/null
  sed -i.bak 's/protocol = "json"/protocol = "json" /' "$CODEX_HOME/config.toml" && rm -f "$CODEX_HOME/config.toml.bak"
  if "$CONNECT" codex-subscription undo >/dev/null 2>&1; then not_ok "codex subscription undo refuses the edited exporter ($first first)"; else ok "codex subscription undo refuses the edited exporter ($first first)"; fi
  for forced in codex-subscription codex; do
    [ $forced = codex ] && [ $first = codex ] && continue
    [ $forced = codex ] && cp -p "$T/before-cx.toml" "$CODEX_HOME/config.toml" && "$CONNECT" codex apply --yes >/dev/null && "$CONNECT" codex-subscription apply --yes >/dev/null \
      && printf '# edited\n' >> "$CODEX_HOME/agent-kit.config.toml"
    out=$("$CONNECT" $forced undo --force)
    case $out in *"undoes both"*) ok "$forced undo --force says that it undoes both setups ($first first)";; *) not_ok "$forced undo --force says that it undoes both setups ($first first): $out";; esac
    same "$CODEX_HOME/config.toml" "$T/before-cx.toml" "$forced undo --force restores config.toml as it was before both ($first first)"
    [ ! -e "$CODEX_HOME/agent-kit.config.toml" ] && [ ! -e "$H/hook.curl" ] && ok "$forced undo --force removes the profile and the hook file ($first first)" || not_ok "$forced undo --force removes the profile and the hook file ($first first)"
    case "$("$CONNECT" codex undo) $("$CONNECT" codex-subscription undo)" in *"nothing to undo"*"nothing to undo"*) ok "no record of either setup is left ($first first)";; *) not_ok "no record of either setup is left ($first first)";; esac
  done
done

# --- Antigravity CLI, API key track: modelProvider in its settings
G="$HOME/.gemini/antigravity-cli/settings.json"
mkdir -p "$(dirname "$G")"
printf '{\n  "theme": "dark",\n  "permissions": {"allow": ["command(ls)"]}\n}' > "$G"
chmod 600 "$G"
cp -p "$G" "$T/before-agy.json"
out=$("$CONNECT" antigravity plan)
case $out in *'"modelProvider": "gemini"'*'export GEMINI_API_KEY=<your Gemini API key>'*'export GOOGLE_GEMINI_BASE_URL=http://127.0.0.1:18499'*) ok "antigravity plan shows modelProvider and the two shell variables";; *) not_ok "antigravity plan shows modelProvider and the two shell variables";; esac
case $out in *'does not start in a shell without GEMINI_API_KEY'*'agent-kit-connect antigravity undo'*) ok "antigravity plan says that the CLI does not start without the key, and how to go back";; *) not_ok "antigravity plan says that the CLI does not start without the key, and how to go back";; esac
same "$G" "$T/before-agy.json" "antigravity plan changes nothing"
if "$CONNECT" antigravity apply >/dev/null 2>&1; then not_ok "antigravity apply without --yes fails"; else ok "antigravity apply without --yes fails"; fi
same "$G" "$T/before-agy.json" "antigravity apply without --yes changes nothing"
"$CONNECT" antigravity apply --yes >/dev/null
v=$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["modelProvider"], d["theme"], d["permissions"]["allow"][0])' "$G")
[ "$v" = "gemini dark command(ls)" ] && ok "antigravity apply sets modelProvider and keeps the rest" || not_ok "antigravity apply sets modelProvider and keeps the rest ($v)"
"$CONNECT" antigravity undo >/dev/null
same "$G" "$T/before-agy.json" "antigravity undo restores settings.json byte for byte"
m=$(ls -l "$G" | cut -c1-10)
[ "$m" = "-rw-------" ] && ok "antigravity undo restores the mode" || not_ok "antigravity undo restores the mode ($m)"

# The CLI saves a setting of its own after apply: undo keeps it.
"$CONNECT" antigravity apply --yes >/dev/null
python3 -I -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["theme"]="light"; open(p,"w").write(json.dumps(d, indent=2))' "$G"
"$CONNECT" antigravity undo >/dev/null && ok "antigravity undo accepts a file that the CLI changed" || not_ok "antigravity undo accepts a file that the CLI changed"
v=$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(sorted(d), d["theme"])' "$G")
[ "$v" = "['permissions', 'theme'] light" ] && ok "antigravity undo removes only modelProvider" || not_ok "antigravity undo removes only modelProvider ($v)"
cp -p "$T/before-agy.json" "$G"

# A changed modelProvider: undo refuses, and --force restores the copy.
"$CONNECT" antigravity apply --yes >/dev/null
python3 -I -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["modelProvider"]="other"; open(p,"w").write(json.dumps(d))' "$G"
if "$CONNECT" antigravity undo >/dev/null 2>&1; then not_ok "antigravity undo refuses a changed modelProvider"; else ok "antigravity undo refuses a changed modelProvider"; fi
"$CONNECT" antigravity undo --force >/dev/null
same "$G" "$T/before-agy.json" "antigravity undo --force restores the copy"

# modelProvider removed after apply, the CLI's own step back to the Google
# sign-in: undo forgets the record and keeps the file, and apply works again.
"$CONNECT" antigravity apply --yes >/dev/null
python3 -I -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["theme"]="light"; del d["modelProvider"]; open(p,"w").write(json.dumps(d, indent=2))' "$G"
cp -p "$G" "$T/agy-removed.json"
out=$("$CONNECT" antigravity undo 2>&1) && ok "antigravity undo accepts a removed modelProvider" || not_ok "antigravity undo accepts a removed modelProvider ($out)"
same "$G" "$T/agy-removed.json" "antigravity undo keeps the file when modelProvider was removed"
"$CONNECT" antigravity apply --yes >/dev/null 2>&1 && ok "antigravity apply works again after that undo" || not_ok "antigravity apply works again after that undo"
"$CONNECT" antigravity undo >/dev/null
same "$G" "$T/agy-removed.json" "the next antigravity undo restores the file as it was before the new apply"
cp -p "$T/before-agy.json" "$G"

# modelProvider set before the setup: nothing to write; another value: refused.
printf '{"modelProvider": "gemini"}\n' > "$G"
cp -p "$G" "$T/agy-gemini.json"
out=$("$CONNECT" antigravity apply --yes)
case $out in *'already has "modelProvider": "gemini"'*) ok "antigravity apply leaves a modelProvider that was there";; *) not_ok "antigravity apply leaves a modelProvider that was there";; esac
same "$G" "$T/agy-gemini.json" "antigravity apply writes nothing then"
printf '{"modelProvider": "vertex"}\n' > "$G"
cp -p "$G" "$T/agy-other.json"
if "$CONNECT" antigravity apply --yes >/dev/null 2>&1; then not_ok "antigravity apply refuses another modelProvider"; else ok "antigravity apply refuses another modelProvider"; fi
same "$G" "$T/agy-other.json" "the refused antigravity apply leaves the file"

# No settings file and no directory: undo removes what apply created.
rm -rf "$HOME/.gemini"
"$CONNECT" antigravity apply --yes >/dev/null
[ -f "$G" ] && ok "antigravity apply creates settings.json" || not_ok "antigravity apply creates settings.json"
"$CONNECT" antigravity undo >/dev/null
[ ! -e "$HOME/.gemini" ] && ok "antigravity undo removes the file and the directories that apply created" || not_ok "antigravity undo removes the file and the directories that apply created"
# The same, after modelProvider was removed from the file that apply created.
"$CONNECT" antigravity apply --yes >/dev/null
printf '{}\n' > "$G"
"$CONNECT" antigravity undo >/dev/null 2>&1 && [ ! -e "$HOME/.gemini" ] && ok "antigravity undo removes a created file that holds nothing else" || not_ok "antigravity undo removes a created file that holds nothing else"

# --- Antigravity CLI, hooks: hook.curl in the kit's state directory
A="$AGENT_KIT_STATE_DIR/antigravity"
printf 'AGENT_KIT_PORT=18499\nAGENT_KIT_HOOK_TOKEN=%s\n' "$HT" > "$AGENT_KIT_STATE_DIR/kit.env"
out=$("$CONNECT" antigravity-hooks plan)
case $out in *"$A/hook.curl"*'/hooks/antigravity'*'go on'*) ok "antigravity-hooks plan names the file, the URL and the default";; *) not_ok "antigravity-hooks plan names the file, the URL and the default";; esac
case $out in *"$HT"*) not_ok "antigravity-hooks plan does not show the hook token";; *) ok "antigravity-hooks plan does not show the hook token";; esac
[ ! -e "$A" ] && ok "antigravity-hooks plan writes nothing" || not_ok "antigravity-hooks plan writes nothing"
if "$CONNECT" antigravity-hooks apply >/dev/null 2>&1; then not_ok "antigravity-hooks apply without --yes fails"; else ok "antigravity-hooks apply without --yes fails"; fi
[ ! -e "$A" ] && ok "antigravity-hooks apply without --yes writes nothing" || not_ok "antigravity-hooks apply without --yes writes nothing"
"$CONNECT" antigravity-hooks apply --yes >/dev/null
grep -q 'url = "http://127.0.0.1:18499/hooks/antigravity"' "$A/hook.curl" && grep -q "Bearer $HT" "$A/hook.curl" \
  && ok "antigravity-hooks apply writes the URL and the token into hook.curl" || not_ok "antigravity-hooks apply writes the URL and the token into hook.curl"
m=$(ls -l "$A/hook.curl" | cut -c1-10)
[ "$m" = "-rw-------" ] && ok "Antigravity CLI's hook.curl is readable by its owner only" || not_ok "Antigravity CLI's hook.curl is readable by its owner only ($m)"
[ ! -e "$A/hook-block-on-failure" ] && ok "Antigravity CLI's hook fails open by default" || not_ok "Antigravity CLI's hook fails open by default"
"$CONNECT" antigravity-hooks apply --yes --block-on-failure >/dev/null
[ -e "$A/hook-block-on-failure" ] && ok "antigravity-hooks --block-on-failure makes the hook block" || not_ok "antigravity-hooks --block-on-failure makes the hook block"
# The setup run again without --block-on-failure lets calls go on again.
"$CONNECT" antigravity-hooks apply --yes >/dev/null
[ ! -e "$A/hook-block-on-failure" ] && [ -e "$A/hook.curl" ] && ok "antigravity-hooks apply again without --block-on-failure removes hook-block-on-failure" || not_ok "antigravity-hooks apply again without --block-on-failure removes hook-block-on-failure"
"$CONNECT" antigravity-hooks apply --yes --block-on-failure >/dev/null
"$CONNECT" antigravity-hooks undo >/dev/null
[ ! -e "$A/hook.curl" ] && [ ! -e "$A/hook-block-on-failure" ] && ok "antigravity-hooks undo removes the hook files" || not_ok "antigravity-hooks undo removes the hook files"
rm "$AGENT_KIT_STATE_DIR/kit.env"
if "$CONNECT" antigravity-hooks apply --yes >/dev/null 2>&1; then not_ok "antigravity-hooks apply needs the hook token"; else ok "antigravity-hooks apply needs the hook token"; fi

# --- the temporary file of a write is a new file of the setup's own: a link
# that is in the directory already, under any name, is left alone, and so
# is the file that it points to
P4="$T/project4"
mkdir -p "$P4/.claude"
printf 'kept\n' > "$T/kept.txt"
cp "$T/kept.txt" "$T/kept.before"
ln -s "$T/kept.txt" "$P4/.claude/settings.local.json.agent-kit.tmp"
"$CONNECT" claude-code apply --yes --project "$P4" >/dev/null
same "$T/kept.txt" "$T/kept.before" "apply leaves the file that another link of the directory points to"
[ -f "$P4/.claude/settings.local.json" ] && [ ! -L "$P4/.claude/settings.local.json" ] && ok "apply writes settings.local.json as a file" || not_ok "apply writes settings.local.json as a file"
[ -L "$P4/.claude/settings.local.json.agent-kit.tmp" ] && ok "apply leaves that link" || not_ok "apply leaves that link"
"$CONNECT" claude-code undo --project "$P4" >/dev/null
[ -e "$T/kept.txt" ] && ok "undo leaves the file that the link points to" || not_ok "undo leaves the file that the link points to"
v=$(ls -A "$P4/.claude" 2>/dev/null || true)
[ "$v" = settings.local.json.agent-kit.tmp ] && ok "apply and undo leave no file of their own behind" || not_ok "apply and undo leave no file of their own behind ($v)"

# --- a file is private from the moment it exists until it has its content:
# the mode that a write asks for is set on a file that only the user can read
v=$(umask 022; python3 -I -B -c '
import os, stat, sys
sys.path.insert(0, sys.argv[1])
import agent_settings as a
seen = []
def spy(real):
    def change(f, mode, *args, **kw):
        seen.append(stat.S_IMODE(os.stat(f).st_mode))
        return real(f, mode, *args, **kw)
    return change
os.chmod, os.fchmod = spy(os.chmod), spy(os.fchmod)
path = os.path.join(sys.argv[2], "written")
a.write_file(path, b"x\n", 0o640)
print(" ".join(oct(m) for m in seen) or "none", oct(stat.S_IMODE(os.stat(path).st_mode)), open(path).read().strip())
' "$ROOT/scripts" "$T")
[ "$v" = "0o600 0o640 x" ] && ok "a file that the setup writes is private until it is complete" || not_ok "a file that the setup writes is private until it is complete ($v)"
# Python has os.fchmod on Windows only since 3.13: a setup does without it.
mkdir -p "$T/project8"
v=$(python3 -I -B -c '
import json, os, runpy, sys
if hasattr(os, "fchmod"):
    del os.fchmod
script, project = sys.argv[1:]
sys.argv = [script, "claude-code", "apply", "--yes", "--project", project]
try:
    runpy.run_path(script, run_name="__main__")
except SystemExit as e:
    if e.code:
        raise
print(json.load(open(os.path.join(project, ".claude", "settings.local.json")))["env"]["ANTHROPIC_BASE_URL"])
' "$ROOT/scripts/agent_settings.py" "$T/project8" 2>&1 | tail -1) || true
[ "$v" = "http://127.0.0.1:18499" ] && ok "a setup works with a Python that has no os.fchmod" || not_ok "a setup works with a Python that has no os.fchmod ($v)"
"$CONNECT" claude-code undo --project "$T/project8" >/dev/null 2>&1 || true
v=$(find "$AGENT_KIT_STATE_DIR/records" -type f ! -perm 600 | wc -l | tr -d ' ')
"$CONNECT" claude-code apply --yes --project "$P2" >/dev/null
w=$(find "$AGENT_KIT_STATE_DIR/records" -type f ! -perm 600 | wc -l | tr -d ' ')
"$CONNECT" claude-code undo --project "$P2" >/dev/null
[ "$v $w" = "0 0" ] && ok "the records of the setups have mode 600" || not_ok "the records of the setups have mode 600 ($v $w)"

# --- a project's settings file whose real place is outside the project: the
# plan names that place and stops, and only --outside-project goes on
R=$(cd "$T" && pwd -P)
mkdir -p "$T/shared" "$T/project5/.claude" "$T/project6" "$T/project7/.claude" "$T/project7/conf"
printf '{"model": "m"}' > "$T/shared/settings.local.json"
cp "$T/shared/settings.local.json" "$T/shared.before"
ln -s "../../shared/settings.local.json" "$T/project5/.claude/settings.local.json"
ln -s "../shared" "$T/project6/.claude"
printf '{"model": "m"}' > "$T/project7/conf/own.json"
ln -s "../conf/own.json" "$T/project7/.claude/settings.local.json"
for n in 5 6; do
  D="$T/project$n"
  what=$([ $n = 5 ] && echo "a settings file that is a link out of the project" || echo "a .claude that is a link out of the project")
  if out=$("$CONNECT" claude-code plan --project "$D" 2>&1); then not_ok "plan stops at $what"; else
    case $out in *"$R/shared/settings.local.json"*"--outside-project"*) ok "plan stops at $what, and names the file" ;; *) not_ok "plan stops at $what, and names the file ($out)" ;; esac
  fi
  if "$CONNECT" claude-code apply --yes --project "$D" >/dev/null 2>&1; then not_ok "apply stops at $what"; else ok "apply stops at $what"; fi
  same "$T/shared/settings.local.json" "$T/shared.before" "that file stays as it was"
done
D="$T/project5"
out=$("$CONNECT" claude-code plan --outside-project --project "$D" 2>&1) || true
case $out in *"ANTHROPIC_BASE_URL"*"$R/shared/settings.local.json"*) ok "plan --outside-project shows the lines and the file that they go into" ;; *) not_ok "plan --outside-project shows the lines and the file that they go into ($out)" ;; esac
"$CONNECT" claude-code apply --yes --outside-project --project "$D" >/dev/null 2>&1 || true
[ -L "$D/.claude/settings.local.json" ] && grep -q ANTHROPIC_BASE_URL "$T/shared/settings.local.json" && ok "apply --outside-project writes that file and keeps the link" || not_ok "apply --outside-project writes that file and keeps the link"
# After apply, the link leads to another file: undo does not touch it.
mkdir -p "$T/elsewhere"
printf 'kept\n' > "$T/elsewhere/other"
cp "$T/elsewhere/other" "$T/other.before"
ln -sf "../../elsewhere/other" "$D/.claude/settings.local.json"
for f in "" --force; do
  if "$CONNECT" claude-code undo $f --project "$D" >/dev/null 2>&1; then not_ok "undo${f:+ $f} stops when the link leads out of the project to another file than at apply"; else ok "undo${f:+ $f} stops when the link leads out of the project to another file than at apply"; fi
  same "$T/elsewhere/other" "$T/other.before" "that other file stays as it was"
done
ln -sf "../../shared/settings.local.json" "$D/.claude/settings.local.json"
"$CONNECT" claude-code undo --project "$D" >/dev/null 2>&1 || true
same "$T/shared/settings.local.json" "$T/shared.before" "undo gives the file that apply wrote back byte for byte"
# A link inside the project is followed, and the plan names the file.
out=$("$CONNECT" claude-code plan --project "$T/project7" 2>&1) || true
case $out in *"$R/project7/conf/own.json"*) ok "plan names the file of the project that a link leads to" ;; *) not_ok "plan names the file of the project that a link leads to ($out)" ;; esac
"$CONNECT" claude-code apply --yes --project "$T/project7" >/dev/null 2>&1 || true
[ -L "$T/project7/.claude/settings.local.json" ] && grep -q ANTHROPIC_BASE_URL "$T/project7/conf/own.json" && ok "apply follows a link inside the project" || not_ok "apply follows a link inside the project"
"$CONNECT" claude-code undo --project "$T/project7" >/dev/null 2>&1 || true
same "$T/project7/conf/own.json" "$T/shared.before" "undo follows a link inside the project"
# The user's own files may be links to anywhere: the plan names the place.
mkdir -p "$CODEX_HOME" "$T/dotfiles2"
printf 'model = "m"\n' > "$T/dotfiles2/config.toml"
rm -f "$CODEX_HOME/config.toml"
ln -s "$T/dotfiles2/config.toml" "$CODEX_HOME/config.toml"
out=$("$CONNECT" codex plan)
case $out in *"$R/dotfiles2/config.toml"*) ok "codex plan names the file that config.toml links to" ;; *) not_ok "codex plan names the file that config.toml links to" ;; esac
rm -f "$CODEX_HOME/config.toml"

echo "settings_test: $fails failure(s)"
[ "$fails" -eq 0 ]
