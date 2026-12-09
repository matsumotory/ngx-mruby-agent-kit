#!/bin/sh
# Checks that bin/agent-kit-mcp connect points an agent's registration of a
# remote MCP server at the kit only with --yes, never shows or copies a
# header value, and that undo gives the file back byte for byte. It runs in
# a temporary HOME, so the settings of the machine are never touched, and
# calls no agent and no server.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
T=$(mktemp -d "${TMPDIR:-/tmp}/agent-kit-mcp-settings.XXXXXX")
trap 'rm -rf "$T"' EXIT
# Every directory that names a configuration points into $T before
# anything runs (AGENTS.md, "Build and test").
export HOME="$T/home" CLAUDE_CONFIG_DIR="$T/home/.claude" CODEX_HOME="$T/home/.codex" \
  AGENT_KIT_STATE_DIR="$T/state" XDG_CONFIG_HOME="$T/xdg/config" XDG_STATE_HOME="$T/xdg/state" \
  XDG_DATA_HOME="$T/xdg/data" XDG_CACHE_HOME="$T/xdg/cache" AGENT_KIT_PORT=18499
inside() {
  case $1 in
    "$T"/*) ;;
    *) echo "mcp_settings_test: $2 ($1) is outside the temporary directory; stopping before anything is written" >&2; exit 1 ;;
  esac
}
for v in HOME CLAUDE_CONFIG_DIR CODEX_HOME AGENT_KIT_STATE_DIR XDG_CONFIG_HOME XDG_STATE_HOME XDG_DATA_HOME XDG_CACHE_HOME; do
  eval "inside \"\${$v}\" $v"
done
for target in $(env | sed -n 's/^\(XDG_[A-Z_]*\)=.*/\1/p'); do
  eval "export $target=\"\$T/xdg/$target\""
  eval "inside \"\${$target}\" $target"
done
mkdir -p "$HOME" "$CLAUDE_CONFIG_DIR" "$CODEX_HOME"
MCP="$ROOT/bin/agent-kit-mcp"
# The files that the script reads and writes, as it names them.
for f in $(python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import mcp_settings as m; print(m.servers_path(), m.claude_json_path(), m.codex_config())' "$ROOT/scripts"); do
  inside "$f" "a file that agent-kit-mcp reads or writes"
done
fails=0
ok() { echo "ok - $1"; }
not_ok() { echo "not ok - $1"; fails=$((fails + 1)); }
same() { if cmp -s "$1" "$2"; then ok "$3"; else not_ok "$3"; fi; }
has() { case $1 in *"$2"*) return 0;; esac; return 1; }
# The header values of the tests: none of them may be printed or copied.
SECRET1=SECRET-HEADER-VALUE-1a2b
SECRET2=SECRET-HEADER-VALUE-3c4d
SECRET3=SECRET-HEADER-VALUE-5e6f
no_secret() {
  if has "$1" "$SECRET1" || has "$1" "$SECRET2" || has "$1" "$SECRET3" || has "$1" "QUERYKEY"; then not_ok "$2"; else ok "$2"; fi
}
no_copy() {
  if grep -r -l -e "$SECRET1" -e "$SECRET2" -e "$SECRET3" "$AGENT_KIT_STATE_DIR" >/dev/null 2>&1; then not_ok "$1"; else ok "$1"; fi
}
reg() {
  python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1]))["servers"].get(sys.argv[2]); print(json.dumps(d, sort_keys=True) if d else "none")' \
    "$AGENT_KIT_STATE_DIR/mcp/servers.json" "$1" 2>/dev/null || echo none
}

# --- Claude Code: a server of the project's .mcp.json
P="$T/project"
mkdir -p "$P"
cat > "$P/.mcp.json" <<EOF
{
  "mcpServers": {
    "docs": {
      "type": "http",
      "url": "https://docs.example.test/mcp?key=QUERYKEY",
      "headers": { "Authorization": "Bearer $SECRET1" }
    },
    "open": { "type": "http", "url": "https://open.example.test/mcp" },
    "local": { "command": "npx", "args": ["-y", "some-server"] }
  }
}
EOF
chmod 640 "$P/.mcp.json"
cp -p "$P/.mcp.json" "$T/before.mcp.json"

out=$("$MCP" connect claude-code docs plan --project "$P")
has "$out" "-> http://127.0.0.1:18499/mcp/docs" && ok "plan shows the kit's URL" || not_ok "plan shows the kit's URL"
has "$out" "https://docs.example.test/mcp?…" && ok "plan shows the server's URL without its query" || not_ok "plan shows the server's URL without its query"
no_secret "$out" "plan shows no header value and no query"
same "$P/.mcp.json" "$T/before.mcp.json" "plan changes nothing"
[ ! -e "$AGENT_KIT_STATE_DIR/mcp/servers.json" ] && ok "plan registers nothing" || not_ok "plan registers nothing"
if "$MCP" connect claude-code docs apply --project "$P" >/dev/null 2>&1; then not_ok "apply without --yes fails"; else ok "apply without --yes fails"; fi
same "$P/.mcp.json" "$T/before.mcp.json" "apply without --yes changes nothing"

out=$("$MCP" connect claude-code docs apply --yes --project "$P" --allow echo,search)
no_secret "$out" "apply prints no header value"
v=$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1]))["mcpServers"]["docs"]; print(d["url"], d["headers"]["Authorization"])' "$P/.mcp.json")
[ "$v" = "http://127.0.0.1:18499/mcp/docs Bearer $SECRET1" ] && ok "apply changes the URL and keeps the header" || not_ok "apply changes the URL and keeps the header ($v)"
python3 -I -c '
import sys
a, b = open(sys.argv[1], "rb").read(), open(sys.argv[2], "rb").read()
old, new = b"\"https://docs.example.test/mcp?key=QUERYKEY\"", b"\"http://127.0.0.1:18499/mcp/docs\""
sys.exit(0 if a.replace(old, new) == b else 1)' "$T/before.mcp.json" "$P/.mcp.json" \
  && ok "apply changes the URL's value and no other byte" || not_ok "apply changes the URL's value and no other byte"
m=$(ls -l "$P/.mcp.json" | cut -c1-10)
[ "$m" = "-rw-r-----" ] && ok "apply keeps the mode" || not_ok "apply keeps the mode ($m)"
[ "$(reg docs)" = '{"allow": ["echo", "search"], "url": "https://docs.example.test/mcp?key=QUERYKEY"}' ] \
  && ok "apply registers the server's URL and the allow-list in the kit" || not_ok "apply registers the server's URL and the allow-list in the kit ($(reg docs))"
m=$(ls -l "$AGENT_KIT_STATE_DIR/mcp/servers.json" | cut -c1-10)
[ "$m" = "-rw-------" ] && ok "servers.json is readable by its owner only" || not_ok "servers.json is readable by its owner only ($m)"
no_copy "apply keeps no copy of a header value in the kit's state"
out=$("$MCP" connect claude-code docs apply --yes --project "$P")
has "$out" "already points at the kit" && ok "apply again changes nothing" || not_ok "apply again changes nothing"
"$MCP" connect claude-code docs undo --project "$P" >/dev/null
same "$P/.mcp.json" "$T/before.mcp.json" "undo restores .mcp.json byte for byte"
[ "$(reg docs)" = none ] && ok "undo removes the registration" || not_ok "undo removes the registration"
out=$("$MCP" connect claude-code docs undo --project "$P")
has "$out" "nothing to undo" && ok "a second undo does nothing" || not_ok "a second undo does nothing"

# The file is rewritten after apply (another server added): undo keeps that.
"$MCP" connect claude-code docs apply --yes --project "$P" >/dev/null
python3 -I -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["mcpServers"]["new"]={"type":"http","url":"https://new.example.test/mcp","headers":{"X":"y"}}; open(p,"w").write(json.dumps(d, indent=4))' "$P/.mcp.json"
"$MCP" connect claude-code docs undo --project "$P" >/dev/null && ok "undo accepts a file rewritten after apply" || not_ok "undo accepts a file rewritten after apply"
v=$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1]))["mcpServers"]; print(d["docs"]["url"], sorted(d))' "$P/.mcp.json")
[ "$v" = "https://docs.example.test/mcp?key=QUERYKEY ['docs', 'local', 'new', 'open']" ] && ok "undo puts the URL back and keeps the later change" || not_ok "undo puts the URL back and keeps the later change ($v)"
cp -p "$T/before.mcp.json" "$P/.mcp.json"

# The URL was edited after apply: undo refuses and changes nothing.
"$MCP" connect claude-code docs apply --yes --project "$P" >/dev/null
sed 's#http://127.0.0.1:18499/mcp/docs#https://elsewhere.example.test/mcp#' "$P/.mcp.json" > "$T/edited.json"
cp "$T/edited.json" "$P/.mcp.json"
if "$MCP" connect claude-code docs undo --project "$P" >/dev/null 2>&1; then not_ok "undo refuses a URL edited after apply"; else ok "undo refuses a URL edited after apply"; fi
same "$P/.mcp.json" "$T/edited.json" "the refused undo leaves the file"
rm -f "$AGENT_KIT_STATE_DIR"/records/mcp-*
cp -p "$T/before.mcp.json" "$P/.mcp.json"
printf '{"servers": {}}\n' > "$AGENT_KIT_STATE_DIR/mcp/servers.json"

# A server without a header may sign in with OAuth: refused.
if out=$("$MCP" connect claude-code open apply --yes --project "$P" 2>&1); then not_ok "a server without a header is refused"; else
  has "$out" "OAuth" && ok "a server without a header is refused, naming OAuth" || not_ok "a server without a header is refused, naming OAuth ($out)"; fi
if "$MCP" connect claude-code local apply --yes --project "$P" >/dev/null 2>&1; then not_ok "a stdio server is refused"; else ok "a stdio server is refused"; fi
same "$P/.mcp.json" "$T/before.mcp.json" "the refused applies leave .mcp.json"

# --- Claude Code: servers of ~/.claude.json, which the kit does not write
CJ="$CLAUDE_CONFIG_DIR/.claude.json"
cat > "$CJ" <<EOF
{"numStartups": 3, "mcpServers": {"tracker": {"type": "http", "url": "https://tracker.example.test/mcp",
 "headers": {"X-Api-Key": "$SECRET2"}}},
 "projects": {"$P": {"mcpServers": {"wiki": {"type": "http", "url": "https://wiki.example.test/mcp",
 "headers": {"Authorization": "Bearer $SECRET3"}}}}}}
EOF
cp -p "$CJ" "$T/before.claude.json"
out=$("$MCP" connect claude-code tracker plan --project "$P")
has "$out" "claude mcp remove tracker --scope user" && has "$out" "--scope user tracker http://127.0.0.1:18499/mcp/tracker --header \"X-Api-Key: <your X-Api-Key value>\"" \
  && ok "plan of a user-scope server prints the claude mcp commands with a placeholder" || not_ok "plan of a user-scope server prints the claude mcp commands with a placeholder ($out)"
no_secret "$out" "the printed commands have no header value"
"$MCP" connect claude-code tracker apply --yes --project "$P" >/dev/null
same "$CJ" "$T/before.claude.json" "apply leaves ~/.claude.json unchanged"
[ "$(reg tracker)" = '{"url": "https://tracker.example.test/mcp"}' ] && ok "apply registers the user-scope server" || not_ok "apply registers the user-scope server"
out=$("$MCP" connect claude-code wiki apply --yes --project "$P")
has "$out" "claude mcp remove wiki --scope local" && ok "a local-scope server of the project is found" || not_ok "a local-scope server of the project is found"
no_copy "the kit keeps no copy of a header value of ~/.claude.json"
out=$("$MCP" connect claude-code tracker undo --project "$P")
has "$out" "claude mcp add --transport http --scope user tracker https://tracker.example.test/mcp --header" \
  && ok "undo prints the commands that point Claude Code at the server again" || not_ok "undo prints the commands that point Claude Code at the server again ($out)"
no_secret "$out" "the undo's commands have no header value"
[ "$(reg tracker)" = none ] && ok "undo removes the registration of the user-scope server" || not_ok "undo removes the registration of the user-scope server"
"$MCP" connect claude-code wiki undo --project "$P" >/dev/null
same "$CJ" "$T/before.claude.json" "~/.claude.json stays unchanged through apply and undo"

# --- Codex: a server of config.toml
cat > "$CODEX_HOME/config.toml" <<EOF
model = "gpt-x"

[mcp_servers.docs]
url = "https://docs.example.test/mcp"  # the docs server
bearer_token_env_var = "DOCS_TOKEN"

[mcp_servers.secret]
url = "https://secret.example.test/mcp"
http_headers = { "Authorization" = "Bearer $SECRET1" }

[mcp_servers.open]
url = "https://open.example.test/mcp"

[projects."/work"]
trust_level = "trusted"
EOF
printf 'final_line = "without a newline"' >> "$CODEX_HOME/config.toml"
cp -p "$CODEX_HOME/config.toml" "$T/before.toml"
out=$("$MCP" connect codex docs plan)
has "$out" "-> http://127.0.0.1:18499/mcp/docs" && ok "codex plan shows the kit's URL" || not_ok "codex plan shows the kit's URL"
same "$CODEX_HOME/config.toml" "$T/before.toml" "codex plan changes nothing"
"$MCP" connect codex docs apply --yes >/dev/null
grep -q '^url = "http://127.0.0.1:18499/mcp/docs"  # the docs server$' "$CODEX_HOME/config.toml" && ok "codex apply changes the url line in place" || not_ok "codex apply changes the url line in place"
[ "$(grep -c 'secret.example.test' "$CODEX_HOME/config.toml")" = 1 ] && ok "codex apply leaves the other servers" || not_ok "codex apply leaves the other servers"
if python3 -I -c 'import tomllib' 2>/dev/null; then
  python3 -I -c 'import sys, tomllib; d=tomllib.load(open(sys.argv[1],"rb")); s=d["mcp_servers"]["docs"]; assert s["url"]=="http://127.0.0.1:18499/mcp/docs" and s["bearer_token_env_var"]=="DOCS_TOKEN"' "$CODEX_HOME/config.toml" \
    && ok "codex config.toml parses with the kit's URL" || not_ok "codex config.toml parses with the kit's URL"
fi
"$MCP" connect codex docs undo >/dev/null
same "$CODEX_HOME/config.toml" "$T/before.toml" "codex undo restores config.toml byte for byte"
out=$("$MCP" connect codex secret apply --yes)
no_secret "$out" "codex apply prints no header value"
no_copy "codex apply keeps no copy of a header value"
printf '\n[projects."/other"]\ntrust_level = "trusted"\n' >> "$CODEX_HOME/config.toml"
"$MCP" connect codex secret undo >/dev/null && ok "codex undo accepts a config.toml that Codex changed" || not_ok "codex undo accepts a config.toml that Codex changed"
{ cat "$T/before.toml"; printf '\n[projects."/other"]\ntrust_level = "trusted"\n'; } > "$T/expected.toml"
same "$CODEX_HOME/config.toml" "$T/expected.toml" "codex undo puts the URL back and keeps the later change"
cp -p "$T/before.toml" "$CODEX_HOME/config.toml"
if out=$("$MCP" connect codex open apply --yes 2>&1); then not_ok "codex: a server without a header is refused"; else
  has "$out" "OAuth" && ok "codex: a server without a header is refused, naming OAuth" || not_ok "codex: a server without a header is refused, naming OAuth"; fi
same "$CODEX_HOME/config.toml" "$T/before.toml" "the refused codex apply leaves config.toml"

# config.toml as a symbolic link stays a link.
mkdir -p "$T/dotfiles"
mv "$CODEX_HOME/config.toml" "$T/dotfiles/config.toml"
ln -s "$T/dotfiles/config.toml" "$CODEX_HOME/config.toml"
"$MCP" connect codex docs apply --yes >/dev/null
[ -L "$CODEX_HOME/config.toml" ] && grep -q 127.0.0.1:18499 "$T/dotfiles/config.toml" && ok "codex apply writes through a symbolic link" || not_ok "codex apply writes through a symbolic link"
"$MCP" connect codex docs undo >/dev/null
[ -L "$CODEX_HOME/config.toml" ] && ok "codex undo keeps the symbolic link" || not_ok "codex undo keeps the symbolic link"
same "$T/dotfiles/config.toml" "$T/before.toml" "codex undo restores the linked file byte for byte"

# --- the registration commands
"$MCP" add notes https://notes.example.test/mcp --allow a,b --allow-unpinned >/dev/null
[ "$(reg notes)" = '{"allow": ["a", "b"], "allow_unpinned": true, "url": "https://notes.example.test/mcp"}' ] && ok "add registers a server" || not_ok "add registers a server ($(reg notes))"
if "$MCP" add loop http://127.0.0.1:18499/mcp/notes >/dev/null 2>&1; then not_ok "add refuses the kit's own URL"; else ok "add refuses the kit's own URL"; fi
if "$MCP" add creds https://user:pw@notes.example.test/mcp >/dev/null 2>&1; then not_ok "add refuses user information in the URL"; else ok "add refuses user information in the URL"; fi
out=$("$MCP" list)
has "$out" "notes: https://notes.example.test/mcp -> http://127.0.0.1:18499/mcp/notes" && ok "list shows the registration" || not_ok "list shows the registration ($out)"
"$MCP" remove notes >/dev/null
[ "$(reg notes)" = none ] && ok "remove removes the registration" || not_ok "remove removes the registration"

echo "mcp_settings_test: $fails failure(s)"
[ "$fails" -eq 0 ]
