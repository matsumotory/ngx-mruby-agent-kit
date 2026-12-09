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
fails=0
ok() { echo "ok - $1"; }
not_ok() { echo "not ok - $1"; fails=$((fails + 1)); }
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
printf 'AGENT_KIT_PORT=18499\nAGENT_KIT_HOOK_TOKEN=test-hook-token-for-settings-0123\n' > "$AGENT_KIT_STATE_DIR/kit.env"
U="$HOME/.claude/settings.json"
D="$T/plugin-data"
printf '{\n    "model": "opus",\n    "env": {"KEEP": "1"},\n    "permissions": {"allow": ["Bash(ls)"]}\n}' > "$U"
chmod 600 "$U"
cp -p "$U" "$T/before-user.json"
out=$("$CONNECT" claude-code-subscription plan --data-dir "$D")
case $out in *'"OTEL_EXPORTER_OTLP_LOGS_PROTOCOL": "http/json"'*'"OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": "http://127.0.0.1:18499/otlp/v1/logs"'*'hook.curl'*) ok "subscription plan shows the telemetry lines and the hook file";; *) not_ok "subscription plan shows the telemetry lines and the hook file";; esac
case $out in *test-hook-token*) not_ok "subscription plan does not show the hook token";; *) ok "subscription plan does not show the hook token";; esac
same "$U" "$T/before-user.json" "subscription plan changes nothing"
[ ! -e "$D" ] && ok "subscription plan writes no hook file" || not_ok "subscription plan writes no hook file"
if "$CONNECT" claude-code-subscription apply --data-dir "$D" >/dev/null 2>&1; then not_ok "subscription apply without --yes fails"; else ok "subscription apply without --yes fails"; fi
same "$U" "$T/before-user.json" "subscription apply without --yes changes nothing"
"$CONNECT" claude-code-subscription apply --yes --data-dir "$D" >/dev/null
v=$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); e=d["env"]; print(e["CLAUDE_CODE_ENABLE_TELEMETRY"], e["OTEL_LOGS_EXPORTER"], e["OTEL_EXPORTER_OTLP_LOGS_PROTOCOL"], e["OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"], e["KEEP"], d["model"])' "$U" || true)
[ "$v" = "1 otlp http/json http://127.0.0.1:18499/otlp/v1/logs 1 opus" ] && ok "subscription apply sets the telemetry variables and keeps the rest" || not_ok "subscription apply sets the telemetry variables and keeps the rest ($v)"
grep -q 'url = "http://127.0.0.1:18499/hooks/claude-code"' "$D/hook.curl" && grep -q 'Bearer test-hook-token-for-settings-0123' "$D/hook.curl" \
  && ok "subscription apply writes the URL and the token into hook.curl" || not_ok "subscription apply writes the URL and the token into hook.curl"
m=$(ls -l "$D/hook.curl" | cut -c1-10)
[ "$m" = "-rw-------" ] && ok "hook.curl is readable by its owner only" || not_ok "hook.curl is readable by its owner only ($m)"
[ ! -e "$D/hook-block-on-failure" ] && ok "the hook fails open by default" || not_ok "the hook fails open by default"
"$CONNECT" claude-code-subscription apply --yes --block-on-failure --data-dir "$D" >/dev/null
[ -e "$D/hook-block-on-failure" ] && ok "--block-on-failure makes the hook block" || not_ok "--block-on-failure makes the hook block"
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
printf 'AGENT_KIT_HOOK_TOKEN=test-hook-token-for-settings-0123\n' > "$AGENT_KIT_STATE_DIR/kit.env"
CLAUDE_CONFIG_DIR="$T/config" "$CONNECT" claude-code-subscription apply --yes --data-dir "$D" >/dev/null
[ -f "$T/config/settings.json" ] && [ ! -e "$HOME/.claude" ] && ok "subscription apply follows CLAUDE_CONFIG_DIR" || not_ok "subscription apply follows CLAUDE_CONFIG_DIR"
CLAUDE_CONFIG_DIR="$T/config" "$CONNECT" claude-code-subscription undo --data-dir "$D" >/dev/null
[ ! -e "$T/config" ] && ok "subscription undo follows CLAUDE_CONFIG_DIR" || not_ok "subscription undo follows CLAUDE_CONFIG_DIR"

# --- Claude Code, the plan usage option: statusLine wraps the command that was there
mkdir -p "$HOME/.claude"
printf 'AGENT_KIT_PORT=18499\nAGENT_KIT_HOOK_TOKEN=test-hook-token-for-settings-0123\n' > "$AGENT_KIT_STATE_DIR/kit.env"
printf '{\n  "statusLine": {"type": "command", "command": "echo \\"my line\\"; cat >/dev/null", "padding": 1, "refreshInterval": 5},\n  "env": {"KEEP": "1"}\n}\n' > "$U"
cp -p "$U" "$T/before-sl.json"
out=$("$CONNECT" claude-code-subscription plan --plan-usage --data-dir "$D")
case $out in *'statusline'*'"OTEL_LOGS_EXPORTER": "otlp"'*'plan-usage'*'my line'*) ok "plan usage plan shows the telemetry, the status line and what it wraps";; *) not_ok "plan usage plan shows the telemetry, the status line and what it wraps";; esac
same "$U" "$T/before-sl.json" "plan usage plan changes nothing"
[ ! -e "$D/statusline" ] && ok "plan usage plan writes no status line command" || not_ok "plan usage plan writes no status line command"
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
case $out in *test-hook-token*) not_ok "codex subscription plan does not show the hook token";; *) ok "codex subscription plan does not show the hook token";; esac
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

# An exporter that is there already, or otel in another form: apply refuses.
for form in '[otel]\nexporter = "none"\n' '[otel.exporter.otlp-http]\nendpoint = "https://collector.example.test/v1/logs"\nprotocol = "binary"\n' 'otel.exporter = "none"\n'; do
  printf "$form" > "$CODEX_HOME/config.toml"
  cp -p "$CODEX_HOME/config.toml" "$T/refused.toml"
  if "$CONNECT" codex-subscription apply --yes >/dev/null 2>&1; then not_ok "codex subscription apply refuses: $form"; else ok "codex subscription apply refuses an exporter or otel in another form"; fi
  same "$CODEX_HOME/config.toml" "$T/refused.toml" "the refused codex subscription apply leaves config.toml"
done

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

echo "settings_test: $fails failure(s)"
[ "$fails" -eq 0 ]
