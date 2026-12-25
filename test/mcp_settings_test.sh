#!/bin/sh
# Checks that bin/agent-kit-mcp connect points an agent's registration of a
# remote MCP server at the kit only with --yes, never shows or copies a
# header value, and that undo gives the file back byte for byte. It runs in
# a temporary HOME, so the settings of the machine are never touched, and
# calls no agent and no server.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
T=$(mktemp -d "${TMPDIR:-/tmp}/agent-kit-mcp-settings.XXXXXX")
# The directory without symbolic links or doubled "/", as the script prints it.
T=$(cd "$T" && pwd -P)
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
for f in $(python3 -I -B -c 'import sys; sys.path.insert(0, sys.argv[1]); import mcp_settings as m; print(m.servers_path(), m.claude_json_path(), m.codex_config())' "$ROOT/scripts"); do
  inside "$f" "a file that agent-kit-mcp reads or writes"
done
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
has() { case $1 in *"$2"*) return 0;; esac; return 1; }
# The header values, the key in a URL's query and the key in a URL's path,
# made for this run from random values: none of them may be printed or
# copied.
rand() { od -An -N8 -tx1 /dev/urandom | tr -d ' \n'; }
SECRET1=$(rand)
SECRET2=$(rand)
SECRET3=$(rand)
QK=$(rand)
PK=$(rand)
# test/run.sh searches the output of the run for each of them.
printf '%s\n' "$SECRET1" "$SECRET2" "$SECRET3" "$QK" "$PK" >> "${AGENT_KIT_TEST_VALUES:?test/run.sh names the file of the values of the run}"
MADE="$SECRET1 $SECRET2 $SECRET3 $QK $PK"
no_secret() {
  if has "$1" "$SECRET1" || has "$1" "$SECRET2" || has "$1" "$SECRET3" || has "$1" "$QK"; then not_ok "$2"; else ok "$2"; fi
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
      "url": "https://docs.example.test/mcp?key=$QK",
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
has "$out" "https://docs.example.test/…" && ok "plan shows the server's scheme and host only" || not_ok "plan shows the server's scheme and host only ($out)"
has "$out" "docs.example.test/mcp" && not_ok "plan does not show the server's path" || ok "plan does not show the server's path"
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
old, new = b"\"https://docs.example.test/mcp?key=" + sys.argv[3].encode() + b"\"", b"\"http://127.0.0.1:18499/mcp/docs\""
sys.exit(0 if a.replace(old, new) == b else 1)' "$T/before.mcp.json" "$P/.mcp.json" "$QK" \
  && ok "apply changes the URL's value and no other byte" || not_ok "apply changes the URL's value and no other byte"
m=$(ls -l "$P/.mcp.json" | cut -c1-10)
[ "$m" = "-rw-r-----" ] && ok "apply keeps the mode" || not_ok "apply keeps the mode ($m)"
[ "$(reg docs)" = "{\"allow\": [\"echo\", \"search\"], \"url\": \"https://docs.example.test/mcp?key=$QK\"}" ] \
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
[ "$v" = "https://docs.example.test/mcp?key=$QK ['docs', 'local', 'new', 'open']" ] && ok "undo puts the URL back and keeps the later change" || not_ok "undo puts the URL back and keeps the later change ($v)"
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
 "headers": {"X-Api-Key": "$SECRET2"}},
 "plain": {"type": "http", "url": "https://plain.example.test/", "headers": {"X-Api-Key": "$SECRET2"}},
 "q": {"type": "http", "url": "https://q.example.test/mcp?key=$QK", "headers": {"X-Api-Key": "$SECRET2"}},
 "h": {"type": "http", "url": "https://h.example.test/mcp", "headers": {"X-Team": "$SECRET1"},
       "headersHelper": "/x/helper.sh"},
 "docs": {"type": "http", "url": "https://docs-user.example.test/mcp", "headers": {"X": "$SECRET1"}}},
 "projects": {"$P": {"mcpServers": {"wiki": {"type": "http", "url": "https://wiki.example.test/mcp",
 "headers": {"Authorization": "Bearer $SECRET3"}},
 "open": {"type": "http", "url": "https://open-local.example.test/mcp", "headers": {"X": "$SECRET1"}}}}}}
EOF
cp -p "$CJ" "$T/before.claude.json"
out=$("$MCP" connect claude-code tracker plan --project "$P")
has "$out" "claude mcp remove tracker --scope user" && has "$out" "--scope user tracker http://127.0.0.1:18499/mcp/tracker --header \"X-Api-Key: <your X-Api-Key value>\"" \
  && ok "plan of a user-scope server prints the claude mcp commands with a placeholder" || not_ok "plan of a user-scope server prints the claude mcp commands with a placeholder ($out)"
no_secret "$out" "the printed commands have no header value"
"$MCP" connect claude-code tracker apply --yes --project "$P" >/dev/null
same "$CJ" "$T/before.claude.json" "apply leaves ~/.claude.json unchanged"
[ "$(reg tracker)" = '{"url": "https://tracker.example.test/mcp"}' ] && ok "apply registers the user-scope server" || not_ok "apply registers the user-scope server"
out=$(cd "$T" && "$MCP" connect claude-code wiki apply --yes --project "$P")
has "$out" "cd $P && claude mcp remove wiki --scope local" && has "$out" "cd $P && claude mcp add --transport http --scope local wiki" \
  && ok "the commands of a local-scope server start in the project's directory" || not_ok "the commands of a local-scope server start in the project's directory ($out)"
no_copy "the kit keeps no copy of a header value of ~/.claude.json"
out=$("$MCP" connect claude-code tracker undo --project "$P")
has "$out" "claude mcp add --transport http --scope user tracker \"\$($ROOT/bin/agent-kit-mcp url tracker)\" --header" \
  && ok "undo prints the commands that point Claude Code at the server again, reading its URL from the kit" || not_ok "undo prints the commands that point Claude Code at the server again, reading its URL from the kit ($out)"
no_secret "$out" "the undo's commands have no header value"
has "$out" "$ROOT/bin/agent-kit-mcp remove tracker" && [ "$(reg tracker)" != none ] \
  && ok "undo keeps the registration whose URL the printed command reads, and prints its removal last" || not_ok "undo keeps the registration whose URL the printed command reads, and prints its removal last ($out)"
[ "$("$MCP" url tracker)" = "https://tracker.example.test/mcp" ] && ok "the printed command's agent-kit-mcp url works after undo" || not_ok "the printed command's agent-kit-mcp url works after undo"
"$MCP" remove tracker >/dev/null
out=$("$MCP" connect claude-code wiki undo --project "$P")
has "$out" "cd $P && claude mcp add --transport http --scope local wiki" && ok "the undo of a local-scope server starts in the project's directory" || not_ok "the undo of a local-scope server starts in the project's directory ($out)"
"$MCP" remove wiki >/dev/null
same "$CJ" "$T/before.claude.json" "~/.claude.json stays unchanged through apply and undo"

# A URL with a key in its query: undo prints no key, and the command it
# prints reads the URL from the kit.
"$MCP" connect claude-code q apply --yes --project "$P" >/dev/null
out=$("$MCP" connect claude-code q undo --project "$P")
no_secret "$out" "the undo of a URL with a query prints no key"
has "$out" "\"\$($ROOT/bin/agent-kit-mcp url q)\"" && [ "$("$MCP" url q)" = "https://q.example.test/mcp?key=$QK" ] \
  && ok "after undo, the printed command reads the URL with its query from the kit" || not_ok "after undo, the printed command reads the URL with its query from the kit ($out)"
"$MCP" remove q >/dev/null
# A URL without a path or a query is printed, and the server is removed.
"$MCP" connect claude-code plain apply --yes --project "$P" >/dev/null
out=$("$MCP" connect claude-code plain undo --project "$P")
has "$out" "--scope user plain https://plain.example.test/ --header" && [ "$(reg plain)" = none ] \
  && ok "the undo of a URL without a path prints it and removes the server" || not_ok "the undo of a URL without a path prints it and removes the server ($out)"

# headersHelper with static headers: add-json keeps both.
out=$("$MCP" connect claude-code h plan --project "$P")
has "$out" "\"headers\":{\"X-Team\":\"<your X-Team value>\"}" && has "$out" "\"headersHelper\":\"<your headersHelper command>\"" \
  && ok "a server with headersHelper keeps its static headers in the printed add-json" || not_ok "a server with headersHelper keeps its static headers in the printed add-json ($out)"
no_secret "$out" "the add-json command has no header value"

# A name that more than one scope defines: refused, nothing written.
cp -p "$P/.mcp.json" "$T/before2.mcp.json"
if out=$("$MCP" connect claude-code docs apply --yes --project "$P" 2>&1); then not_ok "a name in more than one scope is refused"; else
  has "$out" "more than one scope" && has "$out" "project scope" && has "$out" "user scope" \
    && ok "a name in more than one scope is refused, naming the scopes" || not_ok "a name in more than one scope is refused, naming the scopes ($out)"; fi
if out=$("$MCP" connect claude-code open apply --yes --project "$P" 2>&1); then not_ok "a local entry above .mcp.json is refused"; else
  has "$out" "uses only the definition of the first, local scope" && ok "a local entry above .mcp.json is refused, saying which one Claude Code uses" || not_ok "a local entry above .mcp.json is refused, saying which one Claude Code uses ($out)"; fi
same "$P/.mcp.json" "$T/before2.mcp.json" "the refused applies leave .mcp.json"
same "$CJ" "$T/before.claude.json" "the refused applies leave ~/.claude.json"
[ "$(reg docs)" = none ] && [ "$(reg open)" = none ] && ok "the refused applies register nothing" || not_ok "the refused applies register nothing"
printf '{"numStartups": 3}\n' > "$CJ"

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
"$MCP" add notes https://notes.example.test/mcp --allow a,b >/dev/null
[ "$(reg notes)" = '{"allow": ["a", "b"], "url": "https://notes.example.test/mcp"}' ] && ok "add registers a server" || not_ok "add registers a server ($(reg notes))"
"$MCP" add notes https://notes.example.test/mcp --allow-unpinned >/dev/null
[ "$(reg notes)" = '{"allow": ["a", "b"], "allow_unpinned": true, "url": "https://notes.example.test/mcp"}' ] \
  && ok "add again with --allow-unpinned keeps the allow-list" || not_ok "add again with --allow-unpinned keeps the allow-list ($(reg notes))"
"$MCP" add notes https://notes.example.test/mcp --allow a,c >/dev/null
[ "$(reg notes)" = '{"allow": ["a", "c"], "allow_unpinned": true, "url": "https://notes.example.test/mcp"}' ] \
  && ok "add again with --allow keeps --allow-unpinned" || not_ok "add again with --allow keeps --allow-unpinned ($(reg notes))"
"$MCP" set notes --allow-more b >/dev/null
[ "$(reg notes)" = '{"allow": ["a", "c", "b"], "allow_unpinned": true, "url": "https://notes.example.test/mcp"}' ] \
  && ok "set --allow-more adds a tool and keeps the rest" || not_ok "set --allow-more adds a tool and keeps the rest ($(reg notes))"
"$MCP" set notes --no-allow-unpinned >/dev/null
[ "$(reg notes)" = '{"allow": ["a", "c", "b"], "url": "https://notes.example.test/mcp"}' ] \
  && ok "set --no-allow-unpinned keeps the allow-list" || not_ok "set --no-allow-unpinned keeps the allow-list ($(reg notes))"
"$MCP" set notes --every-tool --allow-unpinned >/dev/null
[ "$(reg notes)" = '{"allow_unpinned": true, "url": "https://notes.example.test/mcp"}' ] \
  && ok "set --every-tool removes the allow-list" || not_ok "set --every-tool removes the allow-list ($(reg notes))"
if "$MCP" set nothing-here --allow-unpinned >/dev/null 2>&1; then not_ok "set refuses a name that is not registered"; else ok "set refuses a name that is not registered"; fi
if "$MCP" add loop http://127.0.0.1:18499/mcp/notes >/dev/null 2>&1; then not_ok "add refuses the kit's own URL"; else ok "add refuses the kit's own URL"; fi
if "$MCP" add creds https://user:pw@notes.example.test/mcp >/dev/null 2>&1; then not_ok "add refuses user information in the URL"; else ok "add refuses user information in the URL"; fi
out=$("$MCP" list)
has "$out" "notes: https://notes.example.test/… -> http://127.0.0.1:18499/mcp/notes" && ok "list shows the registration, without the URL's path" || not_ok "list shows the registration, without the URL's path ($out)"
out=$("$MCP" add keyed "https://k.example.test/api/s/$PK/mcp")
has "$out" "can use the server without them" && has "$out" "http://127.0.0.1:18499/mcp/keyed" && ! has "$out" "$PK" \
  && ok "add says who can use a server whose URL may hold a key" || not_ok "add says who can use a server whose URL may hold a key ($out)"
"$MCP" remove keyed >/dev/null
out=$("$MCP" add keyed "https://k.example.test/mcp?key=$QK")
has "$out" "can use the server without them" && ! has "$out" "$QK" && ok "add says so for a query too" || not_ok "add says so for a query too ($out)"
"$MCP" remove keyed >/dev/null
out=$("$MCP" add keyed "https://k.example.test/mcp")
has "$out" "can use the server without them" && not_ok "add says nothing of it for the path /mcp" || ok "add says nothing of it for the path /mcp"
"$MCP" remove keyed >/dev/null
"$MCP" add keyed "https://k.example.test/api/s/$PK/mcp" >/dev/null
out=$("$MCP" list)
has "$out" "$PK" && not_ok "list shows no key in a URL's path" || ok "list shows no key in a URL's path"
"$MCP" remove keyed >/dev/null
"$MCP" remove notes >/dev/null
[ "$(reg notes)" = none ] && ok "remove removes the registration" || not_ok "remove removes the registration"

# --- the plan of connect says it before the user agrees
KP="$T/keyed-project"
mkdir -p "$KP"
printf '{"mcpServers":{"keyed":{"type":"http","url":"https://k.example.test/s/%s/mcp","headers":{"X-Team":"a"}}}}' "$PK" > "$KP/.mcp.json"
out=$("$MCP" connect claude-code keyed plan --project "$KP")
has "$out" "can use the server without them" && ! has "$out" "$PK" && ok "the plan of connect says who can use a server whose URL may hold a key" \
  || not_ok "the plan of connect says who can use a server whose URL may hold a key ($out)"

# --- Codex: a server that a project's .codex/config.toml defines
PC="$T/codex-project"
mkdir -p "$PC/.git" "$PC/.codex" "$PC/sub/.codex"
printf '[mcp_servers.docs]\nurl = "https://docs-project.example.test/mcp"\nbearer_token_env_var = "T"\n' > "$PC/.codex/config.toml"
printf '[mcp_servers.other]\nurl = "https://other.example.test/mcp"\nbearer_token_env_var = "T"\n' > "$PC/sub/.codex/config.toml"
if out=$("$MCP" connect codex docs apply --yes --project "$PC/sub" 2>&1); then not_ok "codex: a server of a project's config file is refused"; else
  has "$out" "$PC/.codex/config.toml" && ok "codex: a server of a project's config file is refused, naming the file" || not_ok "codex: a server of a project's config file is refused, naming the file ($out)"; fi
same "$CODEX_HOME/config.toml" "$T/before.toml" "the refused codex apply leaves config.toml"
out=$("$MCP" connect codex docs plan --project "$T")
has "$out" "-> http://127.0.0.1:18499/mcp/docs" && ok "codex: a project without its own config file is set up as before" || not_ok "codex: a project without its own config file is set up as before ($out)"

# --- pins and diff show a name that holds control characters with their
# codes. The proxy pins no such tool, but an earlier version of it did.
out=$(python3 -I -B - "$ROOT/scripts" <<'END' | LC_ALL=C od -An -c
import json
import sys
sys.path.insert(0, sys.argv[1])
import mcp_settings as m
names = ["search\x1b[2K\x1b[8m", "search\ndocs: no change waits for accept", "a\u202eb", "plain"]
entry = {"h": "b" * 64, "at": 2, "text": '{"description":"changed \\u001b[31m","inputSchema":{}}'}
data = {"pins": {"pin:docs:" + n: json.dumps({"h": "a" * 64, "at": 1, "text": '{"description":"first","inputSchema":{}}'})
                 for n in names},
        "changes": {"chg:docs:" + n: json.dumps(entry) for n in names}}
m.control = lambda method, path, body=None: data
m.diff("docs", None)
m.show_pins("docs")
END
)
if has "$out" "033" || has "$out" "342 200 256"; then not_ok "diff and pins print no control character of a tool's name"; else ok "diff and pins print no control character of a tool's name"; fi
out=$(python3 -I -B - "$ROOT/scripts" <<'END'
import json
import sys
sys.path.insert(0, sys.argv[1])
import mcp_settings as m
data = {"pins": {"pin:docs:x\ny": json.dumps({"h": "a" * 64, "at": 1, "text": "{}"})},
        "changes": {"chg:docs:x\ny": json.dumps({"h": "b" * 64, "at": 2, "text": '{"a":1}'})}}
m.control = lambda method, path, body=None: data
m.diff("docs", None)
END
)
has "$out" '== docs "x\ny"' && ! has "$out" "accept docs" && has "$out" "forget docs" \
  && ok "diff names no accept command for such a tool, and says how to remove it" \
  || not_ok "diff names no accept command for such a tool, and says how to remove it ($out)"

# --- the temporary file of a write is a new file of the setup's own, and the
# record of the URL, which may hold a key, has mode 600
P9="$T/project9"
mkdir -p "$P9"
cp "$T/before.mcp.json" "$P9/.mcp.json"
printf 'kept\n' > "$T/kept.txt"
cp "$T/kept.txt" "$T/kept.before"
ln -s "$T/kept.txt" "$P9/.mcp.json.agent-kit.tmp"
# docs may be registered by an earlier part of this test.
"$MCP" remove docs >/dev/null 2>&1 || true
"$MCP" connect claude-code docs apply --yes --project "$P9" >/dev/null
same "$T/kept.txt" "$T/kept.before" "apply leaves the file that another link of the directory points to"
[ ! -L "$P9/.mcp.json" ] && grep -q 127.0.0.1:18499/mcp/docs "$P9/.mcp.json" && ok "apply writes .mcp.json as a file" || not_ok "apply writes .mcp.json as a file"
v=$(find "$AGENT_KIT_STATE_DIR/records" "$AGENT_KIT_STATE_DIR/mcp" -type f ! -perm 600 | wc -l | tr -d ' ')
[ "$v" = 0 ] && ok "the records and the registration have mode 600" || not_ok "the records and the registration have mode 600 ($v do not)"
"$MCP" connect claude-code docs undo --project "$P9" >/dev/null
same "$P9/.mcp.json" "$T/before.mcp.json" "undo gives .mcp.json back byte for byte beside such a link"
same "$T/kept.txt" "$T/kept.before" "undo leaves the file that the link points to"

# --- a project's .mcp.json whose real place is outside the project
P10="$T/project10"
mkdir -p "$P10" "$T/shared"
cp "$T/before.mcp.json" "$T/shared/mcp.json"
ln -s ../shared/mcp.json "$P10/.mcp.json"
for action in plan "apply --yes"; do
  if out=$("$MCP" connect claude-code docs $action --project "$P10" 2>&1); then not_ok "$action stops at a .mcp.json that is a link out of the project"; else
    has "$out" "$T/shared/mcp.json" && has "$out" "--outside-project" && ok "$action stops at a .mcp.json that is a link out of the project, and names the file" || not_ok "$action stops at a .mcp.json that is a link out of the project, and names the file ($out)"
  fi
  same "$T/shared/mcp.json" "$T/before.mcp.json" "that file stays as it was"
  [ "$(reg docs)" = none ] && ok "$action registers nothing then" || not_ok "$action registers nothing then"
done
out=$("$MCP" connect claude-code docs plan --outside-project --project "$P10" 2>&1) || true
has "$out" "$T/shared/mcp.json" && ok "plan --outside-project names the file" || not_ok "plan --outside-project names the file"
"$MCP" connect claude-code docs apply --yes --outside-project --project "$P10" >/dev/null 2>&1 || true
[ -L "$P10/.mcp.json" ] && grep -q 127.0.0.1:18499/mcp/docs "$T/shared/mcp.json" && ok "apply --outside-project writes that file and keeps the link" || not_ok "apply --outside-project writes that file and keeps the link"
mkdir -p "$T/elsewhere"
cp "$T/shared/mcp.json" "$T/elsewhere/mcp.json"
ln -sf ../elsewhere/mcp.json "$P10/.mcp.json"
if "$MCP" connect claude-code docs undo --project "$P10" >/dev/null 2>&1; then not_ok "undo stops when the link leads out of the project to another file than at apply"; else ok "undo stops when the link leads out of the project to another file than at apply"; fi
same "$T/elsewhere/mcp.json" "$T/shared/mcp.json" "that other file stays as it was"
ln -sf ../shared/mcp.json "$P10/.mcp.json"
"$MCP" connect claude-code docs undo --project "$P10" >/dev/null 2>&1 || true
same "$T/shared/mcp.json" "$T/before.mcp.json" "undo gives the file that apply wrote back byte for byte"

# The scripts write no bytecode beside them (it would hold this path).
[ ! -e "$ROOT/scripts/__pycache__" ] && ok "no __pycache__ is written into scripts/" || not_ok "no __pycache__ is written into scripts/ (remove it, and run python3 with -B)"

echo "mcp_settings_test: $fails failure(s)"
[ "$fails" -eq 0 ]
