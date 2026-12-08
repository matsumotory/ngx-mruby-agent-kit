#!/bin/sh
# Checks that bin/agent-kit-connect changes the agents' settings only with
# --yes, and that undo gives back the files byte for byte. It runs in a
# temporary HOME, so the settings of the machine are never touched.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
T=$(mktemp -d "${TMPDIR:-/tmp}/agent-kit-settings.XXXXXX")
trap 'rm -rf "$T"' EXIT
export HOME="$T/home" CODEX_HOME="$T/home/.codex" AGENT_KIT_STATE_DIR="$T/state" AGENT_KIT_PORT=18499
unset XDG_STATE_HOME
mkdir -p "$HOME"
CONNECT="$ROOT/bin/agent-kit-connect"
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

# --- Codex, without CODEX_HOME
rm -rf "$CODEX_HOME"
"$CONNECT" codex apply --yes >/dev/null
"$CONNECT" codex undo >/dev/null
[ ! -e "$CODEX_HOME" ] && ok "codex undo removes what apply created" || not_ok "codex undo removes what apply created"

echo "settings_test: $fails failure(s)"
[ "$fails" -eq 0 ]
