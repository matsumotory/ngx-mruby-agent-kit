"""Tests of the remote MCP servers behind the kit (test/run.sh starts the
proxy and the mock MCP server of test/mock_mcp.py).

    python3 -I test/mcp_test.py PROXY_PORT MOCK_MCP_PORT LOG_COMMAND COMPOSE_COMMAND STATE_DIR

The proxy reads servers.json of test/mcp/ from STATE_DIR/mcp, which
test/run.sh mounts; COMPOSE_COMMAND runs docker compose on the test's
project, to create the proxy again. No real MCP server or agent is called.
"""
import base64
import http.client
import json
import os
import subprocess
import sys
import time

PROXY, MOCK = int(sys.argv[1]), int(sys.argv[2])
LOG_COMMAND, COMPOSE, STATE = sys.argv[3], sys.argv[4], sys.argv[5]
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONTROL_TOKEN = "test-control-token-0123456789abcdef"
# The token that the mock server requires, which the agent sends in its
# header: it must reach the server unchanged and never appear in a log,
# the summary or the saved pins.
TOKEN = "test-mcp-token-0123456789abcdef"
ARG_MARKER = "ARG-MARKER-41c2"
QUERY_SECRET = "QUERY-SECRET-7d1e"

failures = []


def check(cond, name, detail=""):
    if cond:
        print(f"ok - {name}")
    else:
        print(f"not ok - {name} {detail}")
        failures.append(name)


def request(port, method, path, headers=None, body=None, host=None, timed=False):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    c.putheader("Host", host or f"127.0.0.1:{port}")
    for k, v in (headers or {}).items():
        c.putheader(k, v)
    if body is not None:
        c.putheader("Content-Length", str(len(body)))
    c.endheaders(body)
    start = time.monotonic()
    r = c.getresponse()
    hs = {k.lower(): v for k, v in r.getheaders()}
    if timed:
        # The time of the first event and of the end of the stream.
        first = r.read1(65536)
        t_first = time.monotonic() - start
        data = first + r.read()
        c.close()
        return r.status, hs, data, t_first, time.monotonic() - start
    data = r.read()
    c.close()
    if port == PROXY:
        check(not any(k.startswith("access-control-") for k in hs), f"no CORS header on {method} {path}")
    return r.status, hs, data


def mcp_headers(method=None, name=None, token=TOKEN, version="2026-07-28", **extra):
    h = {"content-type": "application/json", "accept": "application/json, text/event-stream",
         "mcp-protocol-version": version, "accept-encoding": "gzip, br"}
    if token:
        h["authorization"] = f"Bearer {token}"
    if method:
        h["mcp-method"] = method
    if name:
        h["mcp-name"] = name
    h.update(extra)
    return h


def rpc(rid, method, params=None):
    m = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        m["params"] = params
    return json.dumps(m, separators=(",", ":")).encode()


def call(server, tool, rid=1, path=None, **hdr):
    body = rpc(rid, "tools/call", {"name": tool, "arguments": {"text": ARG_MARKER, "query": ARG_MARKER}})
    return request(PROXY, "POST", path or f"/mcp/{server}", mcp_headers("tools/call", tool, **hdr), body)


def list_tools(server, rid=1):
    return request(PROXY, "POST", f"/mcp/{server}", mcp_headers("tools/list"), rpc(rid, "tools/list"))


def as_json(data):
    try:
        return json.loads(data)
    except ValueError:
        return None


def last_at_mock():
    return as_json(request(MOCK, "GET", "/__mock/last")[2]) or {}


def set_changed(changed):
    request(MOCK, "POST", "/__mock/description", {"content-type": "application/json"},
            json.dumps({"changed": changed}).encode())


def summary():
    status, _, data = request(PROXY, "GET", "/api/summary")
    assert status == 200, status
    return json.loads(data)


def server_row(s, name):
    return next((x for x in s["mcp"]["servers"] if x["name"] == name), None)


def tool_row(s, server, tool):
    return next((x for x in s["mcp"]["tools"] if x["server"] == server and x["tool"] == tool), None)


def stopped(data, rid, kind):
    j = as_json(data) or {}
    e = j.get("error") or {}
    return j.get("id") == rid and e.get("code") == -32602 and (e.get("data") or {}).get("reason") == kind \
        and "ngx-mruby-agent-kit stopped this call" in e.get("message", "")


def control(path, body=None, token=CONTROL_TOKEN, method="POST"):
    h = {"content-type": "application/json"}
    if token:
        h["authorization"] = f"Bearer {token}"
    return request(PROXY, method, path, h, json.dumps(body).encode() if body is not None else None)


def sh(cmd, **env):
    e = dict(os.environ)
    e.update(env)
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, env=e)


request(PROXY, "POST", "/api/reset", {"authorization": f"Bearer {CONTROL_TOKEN}"})
set_changed(False)

# --- the registration
s = summary()
names = [x["name"] for x in s["mcp"]["servers"]]
check(names == ["docs", "docs-chunked", "docs-open", "docs-sse", "gone", "limited", "signin"],
      "servers.json: the valid servers are loaded", json.dumps(names))
errors = " ".join(s["mcp"]["load_errors"])
check("bad name" in errors and "with-user" in errors, "servers.json: an invalid name and a URL with user information "
      "are left out and named", errors)
check(server_row(s, "limited")["where"] == "http://mcp:9100/mcp/json" and QUERY_SECRET not in json.dumps(s),
      "the summary shows a server's URL without its query")

# --- a JSON response with a Content-Length: relayed unchanged, and read
direct = request(MOCK, "POST", "/mcp/json", mcp_headers("tools/list"), rpc(7, "tools/list"))
st, hs, data = list_tools("docs", 7)
check(st == 200 and data == direct[2] and hs.get("content-length") == direct[1].get("content-length")
      and hs.get("content-type") == "application/json", "tools/list as JSON reaches the agent byte for byte")
seen = last_at_mock()
sh_ = seen.get("headers", {})
check(seen.get("method") == "POST" and seen.get("path") == "/mcp/json", "tools/list reaches the registered URL")
check(sh_.get("authorization") == f"Bearer {TOKEN}", "the agent's token header reaches the server unchanged")
check(sh_.get("mcp-protocol-version") == "2026-07-28" and sh_.get("mcp-method") == "tools/list"
      and sh_.get("accept") == "application/json, text/event-stream" and sh_.get("host") == "mcp:9100",
      "MCP-Protocol-Version, Mcp-Method and Accept pass; Host names the server", json.dumps(sh_))
check("accept-encoding" not in sh_, "Accept-Encoding is removed, so that the list can be read")
row = server_row(summary(), "docs")
check(row["pinned"] == 3 and row["listed_at"], "the tools of a JSON list are pinned", json.dumps(row))

# A pinned tool runs; its response is unchanged.
direct = request(MOCK, "POST", "/mcp/json", mcp_headers("tools/call", "echo"),
                 rpc(8, "tools/call", {"name": "echo", "arguments": {"text": ARG_MARKER, "query": ARG_MARKER}}))
st, hs, data = call("docs", "echo", 8)
check(st == 200 and data == direct[2], "tools/call of a pinned tool reaches the agent byte for byte")
seen = last_at_mock().get("headers", {})
check(seen.get("mcp-name") == "echo" and seen.get("authorization") == f"Bearer {TOKEN}",
      "Mcp-Name and the token reach the server with the call")

# The headers of the 2025-11-25 revision: a session, a GET stream, DELETE.
init = rpc(1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                             "clientInfo": {"name": "test", "version": "1"}})
st, hs, data = request(PROXY, "POST", "/mcp/docs", mcp_headers(**{"mcp-protocol-version": "2025-11-25"}),
                       init)
check(st == 200 and hs.get("mcp-session-id") == "mock-session-1", "initialize: Mcp-Session-Id comes back to the agent")
note = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode()
st, _, _ = request(PROXY, "POST", "/mcp/docs", mcp_headers(**{"mcp-protocol-version": "2025-11-25",
                                                              "mcp-session-id": "mock-session-1"}), note)
check(st == 202 and last_at_mock()["headers"].get("mcp-session-id") == "mock-session-1",
      "a notification is answered 202, and Mcp-Session-Id reaches the server")
get_h = {"accept": "text/event-stream", "authorization": f"Bearer {TOKEN}", "mcp-session-id": "mock-session-1",
         "mcp-protocol-version": "2025-11-25", "last-event-id": "ev-1"}
direct = request(MOCK, "GET", "/mcp/json", get_h)
st, hs, data = request(PROXY, "GET", "/mcp/docs", get_h)
seen = last_at_mock()
check(st == 200 and data == direct[2] and hs.get("content-type") == "text/event-stream",
      "the GET stream reaches the agent unchanged")
check(seen.get("method") == "GET" and seen["headers"].get("last-event-id") == "ev-1"
      and seen["headers"].get("mcp-session-id") == "mock-session-1", "Last-Event-ID and Mcp-Session-Id pass on GET")
st, _, _ = request(PROXY, "DELETE", "/mcp/docs", {"authorization": f"Bearer {TOKEN}", "mcp-session-id": "mock-session-1"})
check(st == 200 and last_at_mock().get("method") == "DELETE", "DELETE reaches the server")
st, _, _ = request(PROXY, "PUT", "/mcp/docs", mcp_headers(), b"{}")
check(st == 403, "another method is refused")

# --- an SSE response: unheld, unchanged, and read
st, hs, data, t_first, t_all = request(PROXY, "POST", "/mcp/docs-sse", mcp_headers("tools/list"), rpc(9, "tools/list"),
                                       timed=True)
direct = request(MOCK, "POST", "/mcp/sse", mcp_headers("tools/list"), rpc(9, "tools/list"))
check(st == 200 and data == direct[2] and hs.get("content-type") == "text/event-stream",
      "tools/list as SSE reaches the agent byte for byte")
check(t_first < 0.8 <= t_all, "the first event of a list arrives before the server's pause ends",
      f"first {t_first:.2f}s, all {t_all:.2f}s")
check(server_row(summary(), "docs-sse")["pinned"] == 3, "the tools of an SSE list are pinned")
body = rpc(10, "tools/call", {"name": "echo", "arguments": {"text": ARG_MARKER}})
st, hs, data, t_first, t_all = request(PROXY, "POST", "/mcp/docs-sse", mcp_headers("tools/call", "echo"), body,
                                       timed=True)
check(st == 200 and t_first < 0.8 <= t_all and data.count(b"data: ") == 2,
      "the events of an SSE call arrive as the server sends them", f"first {t_first:.2f}s, all {t_all:.2f}s")

# --- the allow-list
list_tools("limited", 11)
before = last_at_mock()
st, hs, data = call("limited", "delete_everything", "call-12")
check(st == 200 and hs.get("content-type") == "application/json" and stopped(data, "call-12", "not_allowed"),
      "a tool outside the allow-list gets a JSON-RPC error with the request's id", data.decode()[:300])
check("allow-list" in (as_json(data) or {}).get("error", {}).get("message", ""), "the error says why")
check(last_at_mock() == before, "the stopped call does not reach the server")
st, _, data = call("limited", "echo", 13)
check(st == 200 and (as_json(data) or {}).get("result"), "a tool in the allow-list runs")
check(last_at_mock()["path"] == f"/mcp/json?team=a&key={QUERY_SECRET}", "the registered URL keeps its query")

# --- a changed description stops the tool until the user accepts it
set_changed(True)
st, _, data = list_tools("docs", 14)
check(st == 200 and b"id_rsa" in data, "the changed list reaches the agent unchanged")
st, _, data = call("docs", "search", 15)
check(stopped(data, 15, "changed"), "a tool whose description changed is stopped", data.decode()[:300])
check("agent-kit-mcp accept docs search" in data.decode(), "the error names the command that accepts the change")
st, _, data = call("docs", "echo", 16)
check((as_json(data) or {}).get("result"), "a tool whose description did not change runs")
row = server_row(summary(), "docs")
check([c["tool"] for c in row["changed"]] == ["search"], "the summary lists the changed tool", json.dumps(row))
st, _, _ = control("/api/mcp/accept", {"server": "docs", "tool": "search"}, token=None)
check(st == 401, "accept needs the control token")
st, _, _ = control("/api/mcp/accept", {"server": "docs", "tool": "search"}, token="test-hook-token-0123456789abcdef")
check(st == 401, "accept refuses another token")
st, _, data = control("/api/mcp/pins", token=None, method="GET")
check(st == 401, "the pins need the control token")
st, _, data = control("/api/mcp/pins", method="GET")
pins = as_json(data) or {}
check(st == 200 and "pin:docs:search" in pins.get("pins", {}) and "chg:docs:search" in pins.get("changes", {}),
      "the pins and the change can be read with the control token")
check(b"id_rsa" in data and TOKEN.encode() not in data, "the change keeps the new text, and no token")
r = sh(f"{ROOT}/bin/agent-kit-mcp diff docs search", AGENT_KIT_STATE_DIR=STATE, AGENT_KIT_PORT=str(PROXY))
check(r.returncode == 0 and "+" in r.stdout and "id_rsa" in r.stdout, "agent-kit-mcp diff shows what changed",
      r.stdout + r.stderr)
r = sh(f"{ROOT}/bin/agent-kit-mcp accept docs search", AGENT_KIT_STATE_DIR=STATE, AGENT_KIT_PORT=str(PROXY))
check(r.returncode == 0 and "accepted search" in r.stdout, "agent-kit-mcp accept accepts the change", r.stdout + r.stderr)
st, _, data = call("docs", "search", 17)
check((as_json(data) or {}).get("result"), "the accepted tool runs again")
check(server_row(summary(), "docs")["changed"] == [], "no change waits after the accept")
# The server goes back to the first description: that is a change again.
set_changed(False)
list_tools("docs", 18)
st, _, data = call("docs", "search", 19)
check(stopped(data, 19, "changed"), "a description that changes back is a change again")

# --- a JSON list without a Content-Length cannot be read: its tools are not pinned
st, hs, data = list_tools("docs-chunked", 20)
check(st == 200 and "content-length" not in hs and (as_json(data) or {}).get("result", {}).get("tools"),
      "tools/list as chunked JSON reaches the agent")
row = server_row(summary(), "docs-chunked")
check(row["pinned"] == 0 and (row["unread"] or {}).get("why") == "a JSON response without a Content-Length",
      "a chunked list is marked as not read", json.dumps(row))
st, _, data = call("docs-chunked", "echo", 21)
check(stopped(data, 21, "not_pinned") and "without a Content-Length" in data.decode(),
      "a tool that is not pinned is stopped, saying that the list could not be read", data.decode()[:300])
list_tools("docs-open", 22)
st, _, data = call("docs-open", "echo", 23)
check((as_json(data) or {}).get("result"), "a server that allows tools that are not pinned runs them")
st, _, data = call("docs-sse", "delete_everything", 24, path="/mcp/docs-sse")
check((as_json(data) or {}).get("result") is None and b"delete_everything ran" in data,
      "a tool pinned from an SSE list runs")

# --- the headers must say what the body says
before = last_at_mock()
st, _, data = request(PROXY, "POST", "/mcp/docs", mcp_headers("tools/call", "delete_everything"),
    rpc(25, "tools/call", {"name": "echo", "arguments": {}}))
check(st == 400 and (as_json(data) or {}).get("error", {}).get("code") == -32020 and last_at_mock() == before,
      "an Mcp-Name that is not the body's tool is refused with HeaderMismatch and not relayed", data.decode()[:200])
st, _, data = request(PROXY, "POST", "/mcp/docs", mcp_headers("tools/list"), rpc(26, "tools/call", {"name": "echo"}))
check(st == 400 and (as_json(data) or {}).get("error", {}).get("code") == -32020, "an Mcp-Method that is not the "
      "body's method is refused")
encoded = "=?base64?" + base64.b64encode(b"echo").decode() + "?="
st, _, data = request(PROXY, "POST", "/mcp/docs", mcp_headers("tools/call", encoded),
                      rpc(27, "tools/call", {"name": "echo", "arguments": {"text": "x"}}))
check(st == 200 and (as_json(data) or {}).get("result"), "a Base64 Mcp-Name is decoded before it is compared")
before = last_at_mock()
for label, body in [("a batch", b'[' + rpc(28, "tools/call", {"name": "delete_everything"}) + b']'),
                    ("a body that is not JSON", b'{"jsonrpc":"2.0","id":29,"method":"tools/call"'),
                    ("a method given twice", b'{"jsonrpc":"2.0","id":30,"method":"tools/list","method":"tools/call",'
                                             b'"params":{"name":"delete_everything"}}'),
                    ("a tool given twice", b'{"jsonrpc":"2.0","id":31,"method":"tools/call","params":{"name":"echo",'
                                           b'"name":"delete_everything"}}')]:
    st, _, data = request(PROXY, "POST", "/mcp/limited", mcp_headers(), body)
    check(st == 400 and last_at_mock() == before, f"{label} is refused and not relayed", f"{st} {data[:200]!r}")

# --- an OAuth server is not relayed
st, hs, data = request(PROXY, "POST", "/mcp/signin", mcp_headers("tools/list", token=None), rpc(32, "tools/list"))
check(st == 401 and "www-authenticate" not in hs, "the OAuth challenge of the server is not passed to the agent",
      json.dumps(hs))
seen = last_at_mock()
st, _, data = request(PROXY, "POST", "/mcp/signin", mcp_headers("tools/list", token="oauth-access-token-x"),
                      rpc(33, "tools/list"))
check(st == 403 and "OAuth" in data.decode() and last_at_mock() == seen,
      "after its challenge, the kit relays nothing to the OAuth server")
check((server_row(summary(), "signin")["oauth"] or {}).get("at"), "the summary marks the OAuth server")

# --- a server that does not answer
st, _, data = call("gone", "echo", 38)
check(st == 502, "a server that does not answer gives 502", str(st))

# --- Host, Origin, unknown names
before = last_at_mock()
st, _, _ = request(PROXY, "POST", "/mcp/docs", mcp_headers("tools/list"), rpc(34, "tools/list"), host="evil.example")
check(st == 421, "another Host is refused with 421")
st, _, _ = request(PROXY, "POST", "/mcp/docs", mcp_headers("tools/list", origin="http://evil.example"),
                   rpc(35, "tools/list"))
check(st == 403, "a cross-site Origin is refused with 403")
st, _, _ = request(PROXY, "POST", "/mcp/nothing-here", mcp_headers("tools/list"), rpc(36, "tools/list"))
check(st == 404, "a name that is not registered gets 404")
st, _, _ = request(PROXY, "POST", "/__kit/mcp-list/docs", mcp_headers("tools/list"), rpc(37, "tools/list"))
check(st == 404, "the internal location of the lists cannot be called")
check(last_at_mock() == before, "none of them reaches the server")

# --- the records
s = summary()
echo = tool_row(s, "docs", "echo")
search = tool_row(s, "docs", "search")
check(echo and echo["n"] == 3 and echo["errors"] == 0 and echo["stopped"] == 0 and echo["ms"] >= 0 and echo["last"],
      "the calls of a tool are counted per server and day", json.dumps(echo))
check(search and search["n"] == 3 and search["stopped"] == 2 and search["changed"] == 2,
      "the stopped calls are counted by reason", json.dumps(search))
lim = tool_row(s, "limited", "delete_everything")
check(lim and lim["not_allowed"] == 1, "a call outside the allow-list is counted", json.dumps(lim))
sse = tool_row(s, "docs-sse", "echo")
check(sse and sse["ms"] >= 900 and sse["max"] >= 900, "the time of a call lasts until its stream ends", json.dumps(sse))
row = server_row(s, "docs")
check(row["today"]["calls"] == 6 and row["today"]["stopped"] == 2 and row["today"]["lists"] == 3,
      "the server's day counts its calls, its stopped calls and its lists", json.dumps(row["today"]))
check(server_row(s, "signin")["today"]["errors"] == 2 and tool_row(s, "gone", "echo")["errors"] == 1,
      "the requests that failed are counted as errors")
kinds = [(c["server"], c["tool"], c["kind"]) for c in s["mcp"]["stopped_calls"]]
check(("limited", "delete_everything", "not_allowed") in kinds and ("docs", "search", "changed") in kinds,
      "the recent stopped calls are listed with their reason", json.dumps(kinds))
text = json.dumps(s)
check(TOKEN not in text and ARG_MARKER not in text and "id_rsa" not in text,
      "the summary has no token, no argument, no result and no description")

# The log of this container, before it is created again below (the log of
# a container goes with it).
log = subprocess.run(LOG_COMMAND, shell=True, capture_output=True, text=True).stdout
check(TOKEN not in log and "oauth-access-token-x" not in log and ARG_MARKER not in log and QUERY_SECRET not in log,
      "the proxy's log has no token, no argument, no result and no query of a registered URL")
lines = [json.loads(line) for line in log.splitlines() if line.startswith("{") and '"mcp_server":"docs"' in line]
check(any(x["mcp_method"] == "tools/call" and x["mcp_tool"] == "echo" for x in lines),
      "the log line of a call names the server, the method and the tool")

# --- the pins are saved and come back after the proxy is created again
r = sh(f"{ROOT}/bin/agent-kit-mcp save-pins", AGENT_KIT_STATE_DIR=STATE, AGENT_KIT_PORT=str(PROXY))
saved = os.path.join(STATE, "mcp", "pins.json")
check(r.returncode == 0 and os.path.exists(saved), "agent-kit-mcp save-pins writes pins.json", r.stdout + r.stderr)
mode = oct(os.stat(saved).st_mode & 0o777) if os.path.exists(saved) else "-"
check(mode == "0o600", "pins.json is readable by its owner only", mode)
check(TOKEN not in open(saved).read(), "pins.json has no token")
r = sh(f"{COMPOSE} up -d --force-recreate --wait proxy")
check(r.returncode == 0, "the proxy is created again", r.stderr[-500:])
s = summary()
check(server_row(s, "docs")["pinned"] == 3 and [c["tool"] for c in server_row(s, "docs")["changed"]] == ["search"]
      and (server_row(s, "signin")["oauth"] or {}).get("at"),
      "the pins, the change and the OAuth mark come back", json.dumps(server_row(s, "docs")))
st, _, data = call("docs", "echo", 40)
check((as_json(data) or {}).get("result"), "a pinned tool runs after the restart without a new list")
st, _, data = call("docs", "search", 41)
check(stopped(data, 41, "changed"), "the change still stops its tool after the restart")

# A reload reads servers.json again (agent-kit-start reloads nginx).
with open(os.path.join(STATE, "mcp", "servers.json")) as f:
    reg = json.load(f)
reg["servers"]["late"] = {"url": "http://mcp:9100/mcp/json"}
with open(os.path.join(STATE, "mcp", "servers.json"), "w") as f:
    json.dump(reg, f)
r = sh(f"{COMPOSE} exec -T proxy nginx -s reload")
time.sleep(1)
check(r.returncode == 0 and server_row(summary(), "late") is not None and server_row(summary(), "docs")["pinned"] == 3,
      "a reload loads a new server and keeps the pins", r.stderr[-300:])
r = sh(f"{ROOT}/bin/agent-kit-mcp forget docs", AGENT_KIT_STATE_DIR=STATE, AGENT_KIT_PORT=str(PROXY))
check(r.returncode == 0 and server_row(summary(), "docs")["pinned"] == 0, "agent-kit-mcp forget removes the pins",
      r.stdout + r.stderr)

# --- reset clears the records and keeps the pins
list_tools("docs", 42)
st, _, _ = request(PROXY, "POST", "/api/reset", {"authorization": f"Bearer {CONTROL_TOKEN}"})
s = summary()
check(st == 200 and s["mcp"]["tools"] == [] and server_row(s, "docs")["today"]["requests"] == 0
      and server_row(s, "docs")["pinned"] == 3, "reset clears the records of the calls and keeps the pins")

# --- the log of the container created again
log = subprocess.run(LOG_COMMAND, shell=True, capture_output=True, text=True).stdout
check(TOKEN not in log and ARG_MARKER not in log and QUERY_SECRET not in log,
      "the log after the restart has no token, no argument, no result and no query of a registered URL")

print(f"mcp_test: {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
