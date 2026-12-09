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
inside "$("$CONNECT" antigravity plan | sed -n '1{s/ does not exist.*//;s/: apply.*//;p;}')" "the settings of Antigravity CLI"
inside "$("$CONNECT" antigravity-hooks plan | sed -n '1{s/^Apply writes //;s/ (mode 600).*//;p;}')" "the hook file of Antigravity CLI"
# The hook token of kit.env, made for this run. test/run.sh searches the
# output of the run for it (AGENT_KIT_TEST_VALUES).
HT=$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')
printf '%s\n' "$HT" >> "${AGENT_KIT_TEST_VALUES:?test/run.sh names the file of the values of the run}"
MADE=$HT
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

echo "settings_test: $fails failure(s)"
[ "$fails" -eq 0 ]
