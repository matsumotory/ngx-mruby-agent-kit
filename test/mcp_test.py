"""Tests of the remote MCP servers behind the kit (test/run.sh starts the
proxy and the mock MCP server of test/mock_mcp.py).

    python3 -I test/mcp_test.py PROXY_PORT MOCK_MCP_PORT LOG_COMMAND COMPOSE_COMMAND STATE_DIR

The proxy reads servers.json of test/mcp/ from STATE_DIR/mcp, which
test/run.sh mounts; COMPOSE_COMMAND runs docker compose on the test's
project, to create the proxy again. No real MCP server or agent is called.

STATE_DIR must be a directory under the system's temporary directory
(test/run.sh makes it with mktemp): the test writes servers.json and
pins.json there, and runs bin/agent-kit-mcp with HOME, CLAUDE_CONFIG_DIR,
CODEX_HOME and every XDG_* directory inside it (AGENTS.md, "Build and
test"). It stops before writing anything when STATE_DIR is elsewhere, such
as the kit's real state directory.
"""
import base64
import hashlib
import http.client
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time

PROXY, MOCK = int(sys.argv[1]), int(sys.argv[2])
LOG_COMMAND, COMPOSE, STATE = sys.argv[3], sys.argv[4], os.path.realpath(sys.argv[5])
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = os.path.realpath(tempfile.gettempdir())


def inside(path, what):
    real = os.path.realpath(path)
    if not real.startswith(STATE + os.sep) or not STATE.startswith(TMP + os.sep):
        sys.exit(f"mcp_test: {what} ({path}) is not inside a temporary STATE_DIR; stopping before anything is written")
    return path


inside(os.path.join(STATE, "mcp", "servers.json"), "servers.json")
# The environment of bin/agent-kit-mcp: every directory that names a
# configuration points inside STATE_DIR.
KIT_ENV = {"AGENT_KIT_STATE_DIR": STATE, "AGENT_KIT_PORT": str(PROXY), "HOME": os.path.join(STATE, "home"),
           "CLAUDE_CONFIG_DIR": os.path.join(STATE, "home", ".claude"),
           "CODEX_HOME": os.path.join(STATE, "home", ".codex")}
for var in ["XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"] + \
        [k for k in os.environ if k.startswith("XDG_")]:
    KIT_ENV[var] = os.path.join(STATE, "xdg", var)
for var, path in KIT_ENV.items():
    if var != "AGENT_KIT_PORT":
        inside(path + os.sep + "x", var)


# test/run.sh names a file in AGENT_KIT_TEST_VALUES, and searches the output
# of the run for each value that a test writes there: no value made for the
# run may be printed, in a check's name or in its message.
VALUES = os.environ.get("AGENT_KIT_TEST_VALUES", "")
if not VALUES:
    sys.exit("mcp_test: AGENT_KIT_TEST_VALUES is not set; test/run.sh names the file of the run's values")


# The values that this test knows: the tokens of test/run.sh and the values
# that the test makes. check() prints none of them, also when it fails.
KNOWN = []


def record(*values):
    KNOWN.extend(values)
    with open(VALUES, "a") as f:
        f.write("".join(v + "\n" for v in values))


def hide(text):
    """Returns text with each known value replaced by <made value>."""
    text = str(text)
    for value in sorted(KNOWN, key=len, reverse=True):
        text = text.replace(value, "<made value>")
    return text


def env_token(name):
    value = os.environ.get(name, "")
    if len(value) < 16:
        sys.exit(f"mcp_test: {name} is not set; test/run.sh makes it for each run")
    KNOWN.append(value)
    return value


# The tokens that test/run.sh makes for the run: the kit's control and hook
# tokens, the token that the mock server requires, which the agent sends in
# its header (it must reach the server unchanged and never appear in a log,
# the summary or the saved pins), and the key in the query of the registered
# URLs of servers.json.
CONTROL_TOKEN = env_token("AGENT_KIT_CONTROL_TOKEN")
HOOK_TOKEN = env_token("AGENT_KIT_HOOK_TOKEN")
TOKEN = env_token("AGENT_KIT_TEST_MCP_TOKEN")
QUERY_SECRET = env_token("AGENT_KIT_TEST_QUERY_KEY")
# A token that the agent would send to a server that signs in with OAuth.
OAUTH_TOKEN = secrets.token_hex(8)
record(OAUTH_TOKEN)
ARG_MARKER = "ARG-MARKER-41c2"

failures = []


def check(cond, name, detail=""):
    if cond:
        print(f"ok - {hide(name)}")
    else:
        print(f"not ok - {hide(name)} {hide(detail)}")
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
        check(not any(k.startswith("access-control-") for k in hs), f"no CORS header on {method} {path.split('?', 1)[0]}")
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


def kit(args):
    """bin/agent-kit-mcp with the configuration directories inside STATE."""
    e = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
    e.update(KIT_ENV)
    return subprocess.run([os.path.join(ROOT, "bin", "agent-kit-mcp")] + args, capture_output=True, text=True, env=e)


def set_mode(mode):
    request(MOCK, "POST", "/__mock/mode", {"content-type": "application/json"}, json.dumps({"mode": mode}).encode())


def set_hold(hold):
    """Keeps the streams of the mock open at their pause until set_hold(False),
    so that a test acts while a stream is open, however slowly it read the
    stream so far."""
    request(MOCK, "POST", "/__mock/hold", {"content-type": "application/json"}, json.dumps({"hold": hold}).encode())


def set_answer(method=None, status=200, type_=None, body="", chunked=False, cut=False, raw=b"", parts=(), **headers):
    """Makes the mock answer the next requests of this method to /mcp with
    this status, Content-Type (None for none), headers and body, and with
    cut, break off after the body; the texts of parts follow a chunked body
    one by one, with a pause before each. Without a method, it answers them
    as an MCP server again."""
    a = {} if method is None else {"method": method, "status": status, "type": type_, "body": body, "chunked": chunked,
                                   "cut": cut, "hex": raw.hex(), "parts": list(parts),
                                   "headers": {k.replace("_", "-"): v for k, v in headers.items()}}
    request(MOCK, "POST", "/__mock/answer", {"content-type": "application/json"}, json.dumps(a).encode())


def accept_line(out, server, tool):
    m = re.search(rf"agent-kit-mcp accept {re.escape(server)} {re.escape(tool)} ([0-9a-f]{{16}})", out)
    return m.group(1) if m else None


def push_list(rid, error=False):
    """Queues a tools/list response (or an error) with this id on the mock's
    next GET stream."""
    request(MOCK, "POST", "/__mock/push", {"content-type": "application/json"},
            json.dumps({"list_id": rid, "error": error}).encode())


def resume_get(server, eid):
    h = {"accept": "text/event-stream", "authorization": f"Bearer {TOKEN}", "mcp-protocol-version": "2025-11-25",
         "last-event-id": eid}
    return request(PROXY, "GET", f"/mcp/{server}", h)


def get_stream(server):
    h = {"accept": "text/event-stream", "authorization": f"Bearer {TOKEN}", "mcp-protocol-version": "2025-11-25"}
    return request(PROXY, "GET", f"/mcp/{server}", h)


def open_list(server, rid, until):
    """Sends tools/list and reads its response until the bytes end with
    until (and hold more than the size given); returns the response and the
    connection, still open, so that a test can act while the server keeps
    the stream open."""
    text, size = until
    c = http.client.HTTPConnection("127.0.0.1", PROXY, timeout=60)
    c.request("POST", f"/mcp/{server}", rpc(rid, "tools/list"), mcp_headers("tools/list"))
    r = c.getresponse()
    got = b""
    while not (len(got) > size and got.endswith(text)):
        part = r.read1(1 << 20)
        if not part:
            break
        got += part
    return r, c, got


def in_background(f, *args):
    """Runs f in a thread; the function returned waits for its value."""
    box = []
    t = threading.Thread(target=lambda: box.append(f(*args)), daemon=True)
    t.start()

    def wait(seconds=60):
        t.join(seconds)
        return box[0] if box else None
    return wait


def set_list_mode(mode, size=0):
    request(MOCK, "POST", "/__mock/mode", {"content-type": "application/json"},
            json.dumps({"mode": mode, "size": size}).encode())


def list_as_received(server, rid):
    """tools/list whose response may break off: the bytes that arrived, and
    whether the response ended."""
    try:
        return list_tools(server, rid)[2], True
    except http.client.IncompleteRead as e:
        return e.partial, False
    except (http.client.HTTPException, OSError):
        return b"", False


def message(data):
    return ((as_json(data) or {}).get("error") or {}).get("message", "")


def quick_calls(server, tools, rid=1000):
    """Many tools/call on one connection, without the checks of request."""
    c = http.client.HTTPConnection("127.0.0.1", PROXY, timeout=30)
    for i, tool in enumerate(tools):
        body = rpc(rid + i, "tools/call", {"name": tool, "arguments": {}})
        c.request("POST", f"/mcp/{server}", body, mcp_headers("tools/call", tool))
        r = c.getresponse()
        r.read()
    c.close()


request(PROXY, "POST", "/api/reset", {"authorization": f"Bearer {CONTROL_TOKEN}"})
set_changed(0)
set_mode(None)

# --- the registration
s = summary()
names = [x["name"] for x in s["mcp"]["servers"]]
check(names == ["accel", "broken-tls", "docs", "docs-chunked", "docs-open", "docs-resume", "docs-shape", "docs-sse",
               "docs-switch", "docs-text", "gone", "limited", "limited-chunked", "many", "many-2",
               "many-3", "many-4", "many-5", "signin"],
      "servers.json: the valid servers are loaded", json.dumps(names))
errors = " ".join(s["mcp"]["load_errors"])
check("bad name" in errors and "with-user" in errors, "servers.json: an invalid name and a URL with user information "
      "are left out and named", errors)
check(server_row(s, "limited")["where"] == "http://mcp:9100" and QUERY_SECRET not in json.dumps(s)
      and "/mcp/json" not in json.dumps(s), "the summary shows a server's scheme and host only, not its path or query")

# mcp.rb looks for a list in the events that the event filters do not show, so
# it knows the names in their configuration.
with open(os.path.join(ROOT, "proxy", "nginx.conf")) as f:
    shown_events = set(re.findall(r"Kit::MCP\.read_event\(Nginx::Request\.new\)'\s+events=([a-z,-]+) ", f.read()))
with open(os.path.join(ROOT, "proxy", "mcp.rb")) as f:
    known = re.search(r"EVENT_NAMES = %w\[([^\]]*)\]", f.read())
check(len(shown_events) == 1 and known and known.group(1).split() == next(iter(shown_events)).split(","),
      "mcp.rb and the event filters of nginx.conf name the same events", str(shown_events))

# --- a JSON response with a Content-Length: relayed unchanged, and read
direct = request(MOCK, "POST", "/mcp/json", mcp_headers("tools/list"), rpc(7, "tools/list"))
st, hs, data = list_tools("docs", 7)
check(st == 200 and data == direct[2] and hs.get("content-type") == "application/json"
      and hs.get("content-length", str(len(data))) == str(len(data)), "tools/list as JSON reaches the agent byte for byte")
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

# --- X-Accel-* headers of a server pass to the agent, and nginx does not act on them
direct = request(MOCK, "POST", "/mcp/accel", mcp_headers(), rpc(80, "ping"))
st, hs, data, t_first, t_all = request(PROXY, "POST", "/mcp/accel", mcp_headers(), rpc(80, "ping"), timed=True)
check(st == 200 and data == direct[2] and hs.get("x-accel-redirect") == "/v1/messages"
      and hs.get("x-accel-buffering") == "yes" and hs.get("x-accel-limit-rate") == "1",
      "X-Accel-Redirect, X-Accel-Buffering and X-Accel-Limit-Rate reach the agent, and the response is the server's",
      json.dumps(hs))
check(t_first < 0.8 <= t_all < 3, "X-Accel-Buffering and X-Accel-Limit-Rate do not hold or slow the stream",
      f"first {t_first:.2f}s, all {t_all:.2f}s")
direct = request(MOCK, "POST", "/mcp/accel", mcp_headers("tools/list"), rpc(81, "tools/list"))
st, hs, data = list_tools("accel", 81)
check(st == 200 and data == direct[2] and hs.get("x-accel-redirect") == "/v1/messages"
      and server_row(summary(), "accel")["pinned"] == 3, "a list with X-Accel-* headers is relayed and read as it came")

# --- a list that comes on a resumed GET stream (2025-11-25) is read like one
# on the stream of its request
st, hs, data = list_tools("docs-resume", 70)
eid = (re.search(rb"id: (r-\d+)", data) or [None, b""])[1].decode()
row = server_row(summary(), "docs-resume")
check(st == 200 and eid and b"tools" not in data and row["unread"] is None and row["pinned"] == 0,
      "a list whose stream ends after its priming event leaves the server as it was: the agent got no description",
      json.dumps(row))
st, _, data = call("docs-resume", "echo", 71)
check(stopped(data, 71, "not_pinned") and "has not read a tools/list" in message(data),
      "a tool that no list has named yet is stopped", data.decode()[:300])
st, hs, data = resume_get("docs-resume", eid)
row = server_row(summary(), "docs-resume")
check(st == 200 and b'"tools"' in data and row["pinned"] == 3 and row["unread"] is None,
      "the list that a resumed GET stream carries reaches the agent, and its tools are pinned", json.dumps(row))
st, _, data = call("docs-resume", "echo", 72)
check((as_json(data) or {}).get("result") is None and b"id: r-" in data, "a tool pinned from it runs", data.decode()[:300])

# --- a list that the kit passed on and could not read (here one that gives a
# member twice) stops every call of the server until the user clears the mark
list_tools("docs-switch", 60)
check(server_row(summary(), "docs-switch")["pinned"] == 3, "the tools of a readable list are pinned")
st, _, data = call("docs-switch", "echo", 61)
check((as_json(data) or {}).get("result"), "a pinned tool runs")
set_mode("dup")
set_changed(1)
st, hs, data = list_tools("docs-switch", 62)
set_changed(0)
set_mode(None)
check(st == 200 and b"id_rsa" in data, "a changed list that the kit cannot read reaches the agent")
st, _, data = call("docs-switch", "search", 63)
check(stopped(data, 63, "not_pinned") and "could not read" in message(data)
      and "a JSON response that is not one JSON text" in message(data)
      and "agent-kit-mcp clear docs-switch" in message(data) and "agent-kit-mcp set docs-switch --allow-unpinned" in message(data),
      "after a list that could not be read, a tool pinned before is stopped, with the reason and the commands",
      data.decode()[:600])
st, _, data = call("docs-switch", "echo", 64)
check(stopped(data, 64, "not_pinned"), "every tool of that server is stopped, also one whose description did not change")
# Another session lists the tools and gets the first descriptions. The kit
# cannot tell the sessions apart (2026-07-28 has none, and in 2025-11-25 the
# server chooses the id), so the one that holds the changed list may call.
st, _, data = list_tools("docs-switch", 65)
row = server_row(summary(), "docs-switch")
st, _, data = call("docs-switch", "search", 66)
check(row["unread"] is not None and stopped(data, 66, "not_pinned"),
      "a list that another session gets and the kit reads does not let the calls run", json.dumps(row["unread"]))
push_list(62)
push_list(9999)
get_stream("docs-switch")
st, _, data = call("docs-switch", "search", 67)
check(stopped(data, 67, "not_pinned"), "nor does the old list on a GET stream, with the id of the unread one or another")
r = kit(["clear", "docs-switch"])
st, _, data = call("docs-switch", "search", 68)
check(r.returncode == 0 and "docs-switch" in r.stdout and (as_json(data) or {}).get("result")
      and server_row(summary(), "docs-switch")["unread"] is None and server_row(summary(), "docs-switch")["pinned"] == 3,
      "agent-kit-mcp clear removes the mark and keeps the pins, and the calls run",
      r.stdout + r.stderr + data.decode()[:300])
r = kit(["clear", "docs-switch"])
check(r.returncode == 0 and "no mark" in r.stdout, "clear on a server without a mark says so", r.stdout + r.stderr)
st, _, _ = control("/api/mcp/clear", {"server": "docs-switch"}, token=None)
check(st == 401, "clear needs the control token")

# --- a readable list is compared wherever it comes
set_changed(2)
push_list(5555)
get_stream("docs-switch")
set_changed(0)
row = server_row(summary(), "docs-switch")
st, _, data = call("docs-switch", "search", 76)
check(stopped(data, 76, "changed") and row["pinned"] == 3, "a list on a GET stream that answers no tools/list records the "
      "change of a pinned tool, which stops it", data.decode()[:300])
st, _, data = call("docs-switch", "echo", 77)
check((as_json(data) or {}).get("result"), "the other tools of that server run")


def fresh_pins(rid):
    """docs-switch with the pins of its first descriptions and no mark."""
    kit(["forget", "docs-switch"])
    set_answer()
    set_mode(None)
    set_changed(0)
    list_tools("docs-switch", rid)


def tools_json(rid, changed, **result):
    """The JSON of a tools/list response of the mock with this id."""
    set_changed(changed)
    m = as_json(request(MOCK, "POST", "/mcp/text", mcp_headers("tools/list"), rpc(rid, "tools/list"))[2])
    set_changed(0)
    m["result"].update(result)
    return json.dumps(m, separators=(",", ":"))


def answered(server, rid, method="tools/list", params=None, **answer):
    """A request whose answer the mock gives as set_answer says."""
    set_answer("POST", **answer)
    got = request(PROXY, "POST", f"/mcp/{server}", mcp_headers(method), rpc(rid, method, params))
    set_answer()
    return got


JSON_TYPE = "application/json"
SSE_TYPE = "text/event-stream"
# Every status of success is a list for an agent.
for n, status in enumerate((200, 201, 203, 206, 299)):
    for m, (type_, body) in enumerate(((JSON_TYPE, "{}"), (SSE_TYPE, "data: {}\n\n"))):
        n_ = 400 + 10 * n + 3 * m
        fresh_pins(n_)
        st, _, data = answered("docs-switch", n_ + 1, status=status, type_=type_,
                               body=body.replace("{}", tools_json(n_ + 1, 1)), chunked=bool(n % 2))
        st2, _, called = call("docs-switch", "search", n_ + 2)
        check(st == status and b"id_rsa" in data and stopped(called, n_ + 2, "changed"),
              f"a changed description in a list answered with {status} as {type_} stops its tool", f"{st} {called.decode()[:300]}")
# A list of several pages: each page is compared, and none makes up for
# another that could not be read.
fresh_pins(460)
twice = tools_json(461, 1, nextCursor="p2")[:-2] + ',"tools":[]}}'
answered("docs-switch", 461, type_=JSON_TYPE, body=twice, chunked=True)
answered("docs-switch", 462, params={"cursor": "p2"}, type_=JSON_TYPE, body=tools_json(462, 0))
st, _, data = call("docs-switch", "search", 463)
check(stopped(data, 463, "not_pinned") and "could not read" in message(data),
      "a page that the kit could not read stops the calls, also after the next page was read", data.decode()[:300])
fresh_pins(464)
answered("docs-switch", 465, type_=JSON_TYPE, body=tools_json(465, 1, nextCursor="p2"))
answered("docs-switch", 466, params={"cursor": "p2"}, type_=JSON_TYPE, body=tools_json(466, 0))
st, _, data = call("docs-switch", "search", 467)
check(stopped(data, 467, "changed"), "a changed description on the first of two pages stops its tool", data.decode()[:300])
# An answer in a JSON array, which some clients take one by one.
fresh_pins(468)
answered("docs-switch", 469, type_=JSON_TYPE, body="[" + tools_json(469, 1) + "]")
st, _, data = call("docs-switch", "search", 470)
check(stopped(data, 470, "not_pinned") and "could not read" in message(data), "a list in a JSON array stops the calls",
      data.decode()[:300])
# The id of an answer decides nothing: the kit compares every list.
for n, rid in enumerate((71.0, "71", None)):
    fresh_pins(471 + 2 * n)
    answered("docs-switch", 71, type_=JSON_TYPE, body=tools_json(rid, 1))
    st, _, data = call("docs-switch", "search", 472 + 2 * n)
    check(stopped(data, 472 + 2 * n, "changed"), f"a changed list that gives the id 71 back as {json.dumps(rid)} stops its tool",
          data.decode()[:300])

# --- names that differ from those that the kit reads in upper and lower case
# alone: some clients take them for the same, and the last one wins
def cased(rid, what):
    """The first list with a changed text under a name in another case."""
    m = json.loads(tools_json(rid, 0))
    changed = json.loads(tools_json(rid, 1))
    if what in ("Tools", "TOOL\u017f"):
        m["result"][what] = changed["result"]["tools"]
    elif what == "Result":
        m[what] = changed["result"]
    else:
        for tool, other in zip(m["result"]["tools"], changed["result"]["tools"]):
            tool[what] = other[{"Name": "name", "inputschema": "inputSchema"}.get(what, "description")]
    return m


for n, what in enumerate(("Tools", "Result", "Description", "DE\u017fCRIPTION", "Name", "inputschema", "TOOL\u017f")):
    for m, ascii_ in enumerate((True, False)):
        n_ = 1200 + 10 * n + 5 * m
        fresh_pins(n_)
        text = json.dumps(cased(n_ + 1, what), ensure_ascii=ascii_)
        if ascii_:
            # The same name with an escape for its first letter.
            text = text.replace(json.dumps(what), '"\\u%04x%s' % (ord(what[0]), json.dumps(what)[2:]))
        answered("docs-switch", n_ + 1, type_=JSON_TYPE, body=text)
        st, _, data = call("docs-switch", "search", n_ + 2)
        check(json.loads(text).keys() | json.loads(text)["result"].keys() | json.loads(text)["result"]["tools"][1].keys() >= {what}
              and stopped(data, n_ + 2, "not_pinned") and "upper and lower case" in message(data),
              f"a list with a second member {ascii(what)}{', written with an escape,' if ascii_ else ''} stops the calls",
              data.decode()[:300])
# The same names elsewhere say nothing about the tools.
fresh_pins(1290)
m = json.loads(tools_json(1291, 0))
m["result"]["_meta"] = {"Tools": [{"Name": "x"}], "Result": {}}
m["result"]["tools"].append({"name": "cased", "description": "d", "annotations": {"Name": "x"}, "inputSchema": {
    "type": "object", "properties": {"Name": {"type": "string"}, "Description": {"type": "string"}, "Result": {"type": "object"},
                                     "Tools": {"examples": [["x"]]}}}})
answered("docs-switch", 1291, type_=JSON_TYPE, body=json.dumps(m))
row = server_row(summary(), "docs-switch")
check(row["unread"] is None and row["pinned"] == 4, "such names in a schema, in annotations or in _meta change nothing", json.dumps(row))
kit(["forget", "docs-switch"])

# --- the answer to a list on the stream of another request (a client takes
# the first response with an id, on whatever stream it comes)
for n, (type_, unread) in enumerate(((JSON_TYPE, False), (SSE_TYPE, False), (JSON_TYPE, True), (SSE_TYPE, True))):
    n = 480 + 5 * n
    fresh_pins(n)
    set_mode("sse")
    set_hold(True)
    mine = in_background(list_tools, "docs-switch", n + 1)
    time.sleep(0.4)
    other = tools_json(n + 1, 1)
    if unread:
        other = other[:-2] + ',"tools":[]}}'
    st, _, data = answered("docs-switch", n + 2, method="prompts/list", type_=type_,
                           body=other if type_ == JSON_TYPE else f"data: {other}\n\n")
    set_hold(False)
    first = mine()
    set_mode(None)
    st, _, called = call("docs-switch", "search", n + 3)
    check(b"id_rsa" in data and b"id_rsa" not in first[2] and stopped(called, n + 3, "not_pinned" if unread else "changed"),
          f"{'an unreadable' if unread else 'a changed'} list as the {type_} answer to another request, while the agent waits "
          "for its list, stops the calls", called.decode()[:300])
# The same before the kit sees the tools/list that the list answers: a server
# may say that its tools changed and answer the tools/list that the agent sends
# then ahead of it, and the agent drops the answer on the list's own stream.
CHANGED_NOTE = '{"jsonrpc":"2.0","method":"notifications/tools/list_changed"}'
CALL_RESULT = '{"jsonrpc":"2.0","id":%d,"result":{"content":[{"type":"text","text":"done"}]}}'
RUN_ECHO = {"name": "echo", "arguments": {}}


def twice(text):
    """A tools/list response with its member tools a second time, empty."""
    return text[:-2] + ',"tools":[]}}'


def events(*texts):
    return "".join(f"data: {t}\n\n" for t in texts)


def streamed_get(server, *texts):
    """A GET stream of these messages."""
    set_answer("GET", type_=SSE_TYPE, body=events(*texts), chunked=True)
    got = get_stream(server)
    set_answer()
    return got


def ahead(place, n, text):
    """Sends text as the answer to the request n + 2, which comes later."""
    if place == "the stream of a call":
        return answered("docs-switch", n + 1, "tools/call", RUN_ECHO, type_=SSE_TYPE,
                        body=events(CHANGED_NOTE, text, CALL_RESULT % (n + 1)), chunked=True)
    if place == "the JSON answer to a call":
        return answered("docs-switch", n + 1, "tools/call", RUN_ECHO, type_=JSON_TYPE, body=text)
    if place == "the stream of the list before it":
        return answered("docs-switch", n + 1, type_=SSE_TYPE, body=events(tools_json(n + 1, 0)), chunked=True,
                        parts=[events(CHANGED_NOTE), events(text)])
    if place == "a GET stream":
        return streamed_get("docs-switch", CHANGED_NOTE, text)
    return streamed_get("docs-switch", *[tools_json(9000 + i, 0) for i in range(3)], CHANGED_NOTE, text)


for i, place in enumerate(("the stream of a call", "the JSON answer to a call", "the stream of the list before it",
                           "a GET stream", "a GET stream after three other lists")):
    for j, (form, want) in enumerate(((lambda t: t, "changed"), (twice, "not_pinned"),
                                      (lambda t: t.replace('"jsonrpc":"2.0",', ""), "not_pinned"))):
        n = 700 + 15 * i + 5 * j
        fresh_pins(n)
        st, _, data = ahead(place, n, form(tools_json(n + 2, 1)))
        old = list_tools("docs-switch", n + 2)[2]
        st2, _, called = call("docs-switch", "search", n + 3)
        check(st == 200 and b"id_rsa" in data and b"id_rsa" not in old and stopped(called, n + 3, want),
              f"{['a changed list', 'one that gives tools twice', 'one that is not a JSON-RPC message'][j]} on {place}, ahead of "
              f"the request that it answers, stops the calls ({want})", called.decode()[:300])
# What the kit cannot look into may hold the answer to the tools/list that an
# agent sends just after it.
for n, what, type_ in ((780, "an event that gets its name after its data", SSE_TYPE),
                       (785, "an answer of more than 8 MB", JSON_TYPE)):
    fresh_pins(n)
    text = tools_json(n + 2, 1)
    if type_ == SSE_TYPE:
        text = events(CHANGED_NOTE) + f"event: x\ndata: {text}\nevent: message\n\n" + events(CALL_RESULT % (n + 1))
    else:
        text = text.replace('"result":{', '"result":{"pad":"%s",' % ("x" * 8 * 1024 * 1024))
    st, _, data = answered("docs-switch", n + 1, "tools/call", RUN_ECHO, type_=type_, body=text, chunked=True)
    list_tools("docs-switch", n + 2)
    st2, _, called = call("docs-switch", "search", n + 3)
    check(st == 200 and b"id_rsa" in data and stopped(called, n + 3, "not_pinned"),
          f"a changed list in {what}, ahead of the request that it answers, stops the calls", called.decode()[:300])
fresh_pins(498)

# Without a list that an agent waits for, an answer that the kit cannot read
# is not a list for anyone.
fresh_pins(500)
answered("docs-switch", 501, method="prompts/list", type_=JSON_TYPE, body='{"jsonrpc":"2.0","id":501,"result":{"a":"\\ud800"},"x":')
st, _, data = call("docs-switch", "echo", 502)
check((as_json(data) or {}).get("result") and server_row(summary(), "docs-switch")["unread"] is None,
      "an answer to another request that is not JSON stops nothing when no agent waits for a list", data.decode()[:300])

# Nor is one without a member "tools", while an agent does wait for its list.
fresh_pins(503)
set_mode("sse")
set_hold(True)
mine = in_background(list_tools, "docs-switch", 504)
time.sleep(0.4)
st, _, data = answered("docs-switch", 501, method="prompts/list", type_=JSON_TYPE,
                       body='{"jsonrpc":"2.0","id":501,"result":{"a":"\\ud800"},"x":')
check(st == 200, "an answer that is not JSON passes on", str(st))
set_hold(False)
mine()
set_mode(None)
st, _, data = call("docs-switch", "echo", 502)
check((as_json(data) or {}).get("result") and server_row(summary(), "docs-switch")["unread"] is None,
      "an answer to another request that is not JSON and names no tools stops nothing, also while an agent waits for a list",
      data.decode()[:300])
fresh_pins(503)
set_mode("sse")
set_hold(True)
mine = in_background(list_tools, "docs-switch", 504)
time.sleep(0.4)
escaped = tools_json(504, 1).replace('"tools"', '"\\u0074oo\\u006Cs"')
answered("docs-switch", 501, method="prompts/list", type_=JSON_TYPE, body=escaped)
set_hold(False)
mine()
set_mode(None)
st, _, data = call("docs-switch", "search", 502)
check(stopped(data, 502, "changed"), "a changed list there whose member tools is written with escapes stops its tool",
      data.decode()[:300])
# A client may replace a byte that is not UTF-8 and read the rest.
fresh_pins(503)
set_mode("sse")
set_hold(True)
mine = in_background(list_tools, "docs-switch", 504)
time.sleep(0.4)
not_utf8 = tools_json(504, 1).encode().replace(b'"result":{', b'"result":{"a":"\xf0",')
not_utf8 = not_utf8.replace(b'"resultType":"complete",', b"")
answered("docs-switch", 501, method="prompts/list", type_=JSON_TYPE, raw=not_utf8)
set_hold(False)
mine()
set_mode(None)
st, _, data = call("docs-switch", "search", 502)
check(b'"\xf0","tools"' in not_utf8 and stopped(data, 502, "not_pinned") and "could not read" in message(data),
      "a list there that is not UTF-8 stops the calls", data.decode()[:300])

# --- an event whose name comes after its data is a message for a client, and
# the event filter does not show it: the calls are stopped
fresh_pins(505)
late = f"event: x\ndata: {tools_json(506, 1)}\nevent: message\n\n"
st, _, data = answered("docs-switch", 506, type_=SSE_TYPE, body=late + f"data: {tools_json(506, 0)}\n\n", chunked=True)
st, _, called = call("docs-switch", "search", 507)
check(b"id_rsa" in data and stopped(called, 507, "not_pinned") and "could not read" in message(called),
      "a list in an event that gets its name after its data stops the calls", called.decode()[:300])
fresh_pins(508)
st, _, data = answered("docs-switch", 509, type_=SSE_TYPE, chunked=True,
                       body=f": ping\n\nevent: ping\ndata: {{}}\n\nevent: message\ndata: {tools_json(509, 0)}\n\n: end\n\n")
st, _, called = call("docs-switch", "search", 510)
check((as_json(called) or {}).get("result") and server_row(summary(), "docs-switch")["unread"] is None,
      "comments, a keep-alive event and an event named message are read", called.decode()[:300])
# A client passes over an event with another name than "message", and over a
# message that is not JSON. When the stream has ended, the kit has looked
# through what the filter did not show, and the calls run.
OWN_EVENT = "event: x-status\ndata: {}\n\n"
for n, (what, parts) in enumerate((
        ("an event of the server's own before the list", (OWN_EVENT, None)),
        ("an event of the server's own after the list", (None, OWN_EVENT)),
        ("events of the server's own in one chunk with the list", (f"{OWN_EVENT}%s{OWN_EVENT}",)),
        ("a message ping before the list", ("data: ping\n\n", None)),
        ("a message [DONE] after the list", (None, "data: [DONE]\n\n")),
        ("a message without a member tools that is not JSON", ('data: {"a":\n\n', None)))):
    n = 1000 + 5 * n
    fresh_pins(n)
    text = events(tools_json(n + 1, 0))
    st, _, data = answered("docs-switch", n + 1, type_=SSE_TYPE, chunked=True,
                           parts=[text if x is None else x.replace("%s", text) for x in parts])
    st2, _, called = call("docs-switch", "search", n + 2)
    check(b'"tools"' in data and (as_json(called) or {}).get("result") and server_row(summary(), "docs-switch")["unread"] is None,
          f"{what} on its stream stops nothing", called.decode()[:300])
# While such a stream is open, the calls wait.
for n, whose in ((1040, "the list's own stream"), (1045, "the stream of a call, while an agent waits for its list")):
    fresh_pins(n)
    get_stream("docs-switch")
    slow = [OWN_EVENT, events(CHANGED_NOTE), events(CHANGED_NOTE)] + [": wait\n\n"] * 8
    if n == 1040:
        slow[1:3] = [events(tools_json(n + 1, 0))]
    set_answer("POST", type_=SSE_TYPE, chunked=True, parts=slow)
    mine = in_background(*((list_tools, "docs-switch", n + 1) if n == 1040 else (call, "docs-switch", "echo", n + 2)))
    for _ in range(50):
        if (last_at_mock().get("headers") or {}).get("mcp-method") == ("tools/list" if n == 1040 else "tools/call"):
            break
        time.sleep(0.05)
    set_answer()
    if n == 1045:
        list_tools("docs-switch", n + 1)
    called = b""
    while mine(0.05) is None and not stopped(called, n + 3, "not_pinned"):
        st, _, called = call("docs-switch", "search", n + 3)
    mine()
    st, _, after = call("docs-switch", "search", n + 4)
    row = server_row(summary(), "docs-switch")
    check(stopped(called, n + 3, "not_pinned") and "still streaming" in message(called) and (as_json(after) or {}).get("result")
          and row["unread"] is None, f"an event of the server's own on {whose} stops the calls until that stream ends",
          f"{called.decode()[:300]} {after.decode()[:300]} {json.dumps(row['unread'])}")
# The same for an agent that asks for its list just after the event.
fresh_pins(1060)
set_answer("GET", type_=SSE_TYPE, chunked=True, body=events(CHANGED_NOTE) + f"event: x\ndata: {tools_json(1061, 1)}\nevent: message\n\n",
           parts=[events(CHANGED_NOTE)] * 2 + [": wait\n\n"] * 8)
mine = in_background(get_stream, "docs-switch")
time.sleep(0.8)
set_answer()
list_tools("docs-switch", 1061)
called = b""
while mine(0.05) is None and not stopped(called, 1062, "not_pinned"):
    st, _, called = call("docs-switch", "search", 1062)
check(stopped(called, 1062, "not_pinned") and "still streaming" in message(called),
      "an event that the filter does not show, on a stream that stays open, stops the calls of an agent that asks for its list "
      "just after it", called.decode()[:300])
mine()
row = server_row(summary(), "docs-switch")
check("another name than message" in ((row["unread"] or {}).get("why") or ""), "and the list in it is found when the stream ends",
      json.dumps(row["unread"]))
# On a stream that is too long to look through, the event counts for the list
# that an agent asks for just after it.
fresh_pins(1065)
long_ = '{"jsonrpc":"2.0","method":"notifications/message","params":{"data":"%s"}}' % ("x" * 900_000)
set_answer("GET", type_=SSE_TYPE, chunked=True, body=events(long_) * 4 + f"event: x\ndata: {tools_json(1066, 1)}\nevent: message\n\n")
get_stream("docs-switch")
set_answer()
unread = server_row(summary(), "docs-switch")["unread"]
list_tools("docs-switch", 1066)
st, _, called = call("docs-switch", "search", 1067)
check(unread is None and stopped(called, 1067, "not_pinned") and "could not look through" in message(called),
      "an event that the filter does not show, on a stream too long to look through, stops the calls of an agent that asks for "
      "its list just after it", f"{json.dumps(unread)} {called.decode()[:400]}")
# A message that is an empty array holds no list.
fresh_pins(1070)
answered("docs-switch", 1071, type_=SSE_TYPE, chunked=True, body=events("[]", tools_json(1071, 0)))
st, _, called = call("docs-switch", "search", 1072)
check((as_json(called) or {}).get("result"), "an empty JSON array beside a list stops nothing", called.decode()[:300])
# A list in an event of another name, which most clients pass over, counts.
fresh_pins(1048)
set_answer("GET", type_=SSE_TYPE, body=f"event: ping\ndata: {tools_json(1049, 1)}\n\n", chunked=True)
get_stream("docs-switch")
set_answer()
check([c["tool"] for c in server_row(summary(), "docs-switch")["changed"]] == ["search"],
      "a changed list in an event named ping is compared")
# One that gets its name after its data, without anyone who waits for it.
fresh_pins(1050)
answered("docs-switch", 1051, "tools/call", RUN_ECHO, type_=SSE_TYPE, chunked=True,
         body=f"event: x\nid: 1\ndata: {tools_json(1052, 1).replace('[', chr(10) + ': c' + chr(10) + 'data: [', 1)}\nevent: message\n\n"
              + events(CALL_RESULT % 1051))
row = server_row(summary(), "docs-switch")
check("another name than message" in ((row["unread"] or {}).get("why") or ""),
      "a list in an event that gets its name after its data, over two lines, is found when the stream ends", json.dumps(row["unread"]))
# An event that the stream does not end with an empty line.
fresh_pins(511)
st, _, data = answered("docs-switch", 512, type_=SSE_TYPE, body=f"data: {tools_json(512, 1)}", chunked=True)
st, _, called = call("docs-switch", "search", 513)
check(b"id_rsa" in data and stopped(called, 513, "not_pinned"), "a list in an event that the stream leaves unfinished stops "
      "the calls", called.decode()[:300])

# --- while a list streams in, the calls wait for the kit to read it
fresh_pins(110)
set_mode("sse")
set_hold(True)
r, c, got = open_list("docs-switch", 111, (b"\n\n", 0))
st, _, data = call("docs-switch", "echo", 112)
check(b"notifications/message" in got and stopped(data, 112, "not_pinned") and "still streaming" in message(data),
      "a call while the response of a list streams in, before the kit read it, is stopped with the reason",
      data.decode()[:300])
set_hold(False)
rest = r.read()
c.close()
st, _, data = call("docs-switch", "echo", 113)
check(b'"tools"' in rest and (as_json(data) or {}).get("result") is None and b"echo:" in data,
      "after the kit read the list, the calls run")

# --- a list event larger than the kit reads, on a stream that stays open
set_mode("big")
set_hold(True)
r, c, got = open_list("docs-switch", 114, (b"\n\n", 8 * 1024 * 1024))
st, _, data = call("docs-switch", "echo", 115)
check(b'"tools"' in got and stopped(data, 115, "not_pinned") and "still streaming" in message(data),
      "while the stream of a list larger than 1 MB stays open after it, the calls are stopped", data.decode()[:300])
set_hold(False)
r.read()
c.close()
row = server_row(summary(), "docs-switch")
st, _, data = call("docs-switch", "echo", 116)
check(stopped(data, 116, "not_pinned") and "larger than the 1 MB" in message(data)
      and "larger than" in ((row["unread"] or {}).get("why") or ""),
      "after that stream, the calls stay stopped, saying that the list was larger than the kit reads",
      json.dumps(row["unread"]) + " " + data.decode()[:300])
# The old list, or an error, with the same id on another stream changes
# nothing about the one that the kit could not read.
for n, error in ((170, False), (175, True)):
    fresh_pins(n)
    set_changed(1)
    set_mode("big")
    set_hold(True)
    r, c, got = open_list("docs-switch", n + 1, (b"\n\n", 8 * 1024 * 1024))
    set_changed(0)
    push_list(n + 1, error)
    st, _, gdata = get_stream("docs-switch")
    st, _, data = call("docs-switch", "search", n + 2)
    what = "an error" if error else "the old list"
    check(b"id_rsa" in got and (b'"error"' if error else b'"tools"') in gdata and stopped(data, n + 2, "not_pinned"),
          f"{what} on a GET stream with the id of a list whose larger-than-1-MB answer still streams keeps the calls "
          "stopped", data.decode()[:300])
    set_hold(False)
    r.read()
    c.close()
    st, _, data = call("docs-switch", "search", n + 3)
    check(stopped(data, n + 3, "not_pinned") and "larger than the 1 MB" in message(data),
          f"after that stream ended ({what}), the calls stay stopped", data.decode()[:300])
# Two readable answers to one list: both are compared.
fresh_pins(180)
set_mode("sse")
set_hold(True)
r, c, got = open_list("docs-switch", 181, (b"\n\n", 0))
set_changed(1)
push_list(181)
get_stream("docs-switch")
set_changed(0)
set_hold(False)
rest = r.read()
c.close()
set_mode(None)
st, _, data = call("docs-switch", "search", 182)
st, _, data2 = call("docs-switch", "echo", 183)
check(b'"tools"' in rest and b"id_rsa" not in rest and stopped(data, 182, "changed") and (as_json(data2) or {}).get("result"),
      "a changed list on a GET stream, before the old one on the list's own stream, stops the tool that changed and no "
      "other", data.decode()[:300])

# --- a JSON list reaches the agent once the kit has read it, and an agent
# that leaves before that leaves nothing behind for the others
def raw_list(server, rid):
    """Sends tools/list and returns the socket, to see what has arrived."""
    s = socket.create_connection(("127.0.0.1", PROXY), timeout=30)
    body = rpc(rid, "tools/list")
    head = f"POST /mcp/{server} HTTP/1.1\r\nHost: 127.0.0.1:{PROXY}\r\nContent-Length: {len(body)}\r\n"
    head += "".join(f"{k}: {v}\r\n" for k, v in mcp_headers("tools/list").items())
    s.sendall(head.encode() + b"\r\n" + body)
    return s


def arrived(s, seconds):
    """What the socket gives within the time."""
    s.settimeout(seconds)
    got = b""
    try:
        while part := s.recv(1 << 20):
            got += part
    except TimeoutError:
        pass
    return got


for n, mode in enumerate(("json", "chunked", "sse")):
    n = 520 + 5 * n
    fresh_pins(n)
    set_mode(mode)
    set_hold(True)
    s = raw_list("docs-switch", n + 1)
    got = arrived(s, 0.7)
    check(b'"tools"' not in got if mode == "sse" else got == b"",
          f"an agent gets nothing of a list ({mode}) that has not ended" if mode != "sse" else
          "an agent gets the events before the list as they come", f"{got[:200]!r}")
    s.close()
    time.sleep(0.4)
    set_hold(False)
    set_mode(None)
    st, _, data = call("docs-switch", "echo", n + 2)
    row = server_row(summary(), "docs-switch")
    check(b"echo: " + ARG_MARKER.encode() in data and row["unread"] is None,
          f"an agent that closes its connection before its list ({mode}) came does not stop the calls of the others",
          json.dumps(row["unread"]) + " " + data.decode()[:300])
# The connection to the server breaks before the list is complete, or the
# list ends too early: no client can read such a text, so nothing changes.
for n, (how, chunked, cut) in enumerate((("a JSON list with a Content-Length that breaks off", False, True),
                                         ("a JSON list in chunks that breaks off", True, True),
                                         ("a JSON list that ends too early", True, False),
                                         ("an event whose list ends too early", True, None))):
    for m, size in enumerate((200, 0)):
        n_ = 1100 + 10 * n + 5 * m
        fresh_pins(n_)
        body = tools_json(n_ + 1, 1)[:size]
        if cut is None:
            set_answer("POST", type_=SSE_TYPE, body=f"data: {body}\n\n", chunked=True)
        else:
            set_answer("POST", type_=JSON_TYPE, body=body, chunked=chunked, cut=cut)
        data, ended = list_as_received("docs-switch", n_ + 1)
        set_answer()
        row = server_row(summary(), "docs-switch")
        st, _, called = call("docs-switch", "search", n_ + 2)
        check(as_json(data) is None and row["unread"] is None and (as_json(called) or {}).get("result"),
              f"{how} after {size} bytes stops nothing", f"{ended} {data[:100]!r} {json.dumps(row['unread'])}")
for n, end in enumerate((',"a":tru', ',"a":"\\u00', ',"a":-', "")):
    fresh_pins(1140 + n)
    answered("docs-switch", 1141, type_=JSON_TYPE, body=tools_json(1141, 1)[:-2] + end, chunked=True)
    row = server_row(summary(), "docs-switch")
    check(row["unread"] is None and row["changed"] == [], f"a list that ends with {end or 'its tools'!r} stops nothing",
          json.dumps(row["unread"]))
# What a client reads of an answer whose end is missing is compared.
fresh_pins(1145)
set_answer("POST", type_=JSON_TYPE, body=tools_json(1146, 1), cut=True)
data, ended = list_as_received("docs-switch", 1146)
set_answer()
st, _, called = call("docs-switch", "search", 1147)
check(stopped(called, 1147, "changed"), "a changed list shorter than its Content-Length stops its tool",
      f"{data[:100]!r} {called.decode()[:300]}")

# --- a worker of nginx that ends while a list streams in: what the agent got
# of it is not known, and the user can end the stop
fresh_pins(550)
set_mode("sse")
set_hold(True)
s = raw_list("docs-switch", 551)
arrived(s, 0.5)
st, _, data = call("docs-switch", "echo", 552)
waiting = stopped(data, 552, "not_pinned") and "still streaming" in message(data)
sh(f"{COMPOSE} exec -T proxy sh -c 'for p in /proc/[0-9]*; do grep -qs \"nginx: worker process\" $p/cmdline && kill -9 ${{p#/proc/}}; done'")
set_hold(False)
set_mode(None)
s.close()
for _ in range(50):
    try:
        st, _, data = call("docs-switch", "echo", 553)
        break
    except OSError:
        time.sleep(0.2)
check(waiting and stopped(data, 553, "not_pinned") and "when a worker of nginx ended" in message(data),
      "a list that streamed in when its worker ended counts as one that the kit could not read", data.decode()[:300])
kit(["clear", "docs-switch"])
st, _, data = call("docs-switch", "echo", 554)
check((as_json(data) or {}).get("result"), "clear ends the stop of a list whose worker is gone", data.decode()[:300])

# A list sent as text/plain does not reach the agent, so nothing changes.
set_mode("text")
set_changed(1)
st, _, data = list_tools("docs-switch", 117)
set_changed(0)
set_mode(None)
check(st == 502 and b"id_rsa" not in data and (as_json(data) or {}).get("id") == 117 and "text/plain" in message(data),
      "a list that is neither JSON nor an event stream does not reach the agent, which gets the reason",
      f"{st} {data.decode()[:300]}")
row = server_row(summary(), "docs-switch")
st, _, data = call("docs-switch", "echo", 118)
check(row["unread"] is None and (as_json(data) or {}).get("result"), "and the tools pinned before it run",
      json.dumps(row["unread"]) + " " + data.decode()[:300])
# The kit asks for no compression, and cannot read a compressed list.
set_changed(1)
body = tools_json(119, 1)
st, _, data = answered("docs-switch", 119, type_=JSON_TYPE, body=body, Content_Encoding="gzip")
row = server_row(summary(), "docs-switch")
st2, _, called = call("docs-switch", "echo", 120)
check(st == 502 and b"id_rsa" not in data and "compressed" in message(data) and row["unread"] is None
      and (as_json(called) or {}).get("result"), "a compressed list does not reach the agent, and the pinned tools run",
      f"{st} {data.decode()[:300]}")

# --- two agents that list the tools at the same time, each with the id
# that its own session counts: each answer belongs to its own request
for n, mode in enumerate(["json", "chunked", "sse"]):
    n = 190 + 3 * n
    set_mode(mode)
    set_hold(True)
    first = in_background(list_tools, "docs-switch", n)
    time.sleep(0.4)
    second = in_background(list_tools, "docs-switch", n)
    time.sleep(0.4)
    set_hold(False)
    got = [first(), second()]
    st, _, data = call("docs-switch", "echo", n + 1)
    row = server_row(summary(), "docs-switch")
    check(all(g and b'"tools"' in g[2] for g in got) and row["unread"] is None and b"echo: " + ARG_MARKER.encode() in data,
          f"two lists of the same id at the same time ({mode}): both are read, and the calls run",
          json.dumps(row["unread"]) + " " + data.decode()[:300])
set_mode(None)

# --- the fingerprint of a description does not depend on the version of the
# kit, since the pins outlive it: the SHA-256 of its JSON with the keys of
# every object in order
control("/api/mcp/forget", {"server": "docs-shape"})
schema = {"type": "object", "z": [], "a": {}, "properties": {
    "q\"\\/": {"description": "\u691c\u7d22 \u00e9 \n\t <b>", "enum": [None, True, False, 0, -5, 1.5, 9007199254740993, ""]},
    "nested": {"b": [[1, [2, {"y": 1, "x": [{"d": 1, "c": 2}]}]], "s"], "a": "\U0001f600"}, "B": 1, "b": 2, "10": 3, "9": 4}}
answered("docs-shape", 197, type_=JSON_TYPE, body=json.dumps({"jsonrpc": "2.0", "id": 197, "result": {"tools": [
    {"name": "odd", "description": "x\u0001y", "inputSchema": schema}, {"name": "bare"}]}}))
pins = (as_json(control("/api/mcp/pins", method="GET")[2]) or {}).get("pins", {})
for name, value in (("odd", {"description": "x\u0001y", "inputSchema": schema}), ("bare", {"description": None, "inputSchema": None})):
    want = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    pin = as_json(pins.get(f"pin:docs-shape:{name}", "")) or {}
    check(pin.get("text") == want and pin.get("h") == hashlib.sha256(want.encode()).hexdigest(),
          f"the pin of the tool {name} is the JSON of its description and schema with the keys in order, and its SHA-256",
          f"{pin.get('text')!r} {want!r}")
control("/api/mcp/forget", {"server": "docs-shape"})

# --- a tool whose name holds characters that a terminal acts on is not
# pinned, and the kit shows the name with their codes
odd_names = ["search\u001b[2K\u001b[8m", "echo\nx", "a\u202eb", "c\u0085d"]
names_ = odd_names + ["\u691c\u7d22" * 60, "plain"]
control("/api/mcp/forget", {"server": "docs-shape"})
answered("docs-shape", 198, type_=JSON_TYPE, body=json.dumps(
    {"jsonrpc": "2.0", "id": 198, "result": {"tools": [{"name": x, "inputSchema": {}} for x in names_]}}))
row = server_row(summary(), "docs-shape")
pins = (as_json(control("/api/mcp/pins", method="GET")[2]) or {}).get("pins", {})
check(sorted(k.split(":", 2)[2] for k in pins if k.startswith("pin:docs-shape:")) == sorted(names_[4:]) and row["unread"] is None,
      "of a list, the tools whose names hold control characters are not pinned, and a name of 120 characters is",
      json.dumps(row))
check((row.get("odd_names") or {}).get("count") == 4, "the summary counts them", json.dumps(row.get("odd_names")))
for x, code in zip(odd_names, ("\\u001b", "\\u000a", "\\u202e", "\\u0085")):
    st, _, data = call("docs-shape", x, 199, **{"mcp-name": "=?base64?" + base64.b64encode(x.encode()).decode() + "?="})
    stops = [c for c in summary()["mcp"]["stopped_calls"] if c["server"] == "docs-shape"]
    check(stopped(data, 199, "not_pinned") and "control characters" in message(data) and code in message(data)
          and all(c.isprintable() for c in message(data)) and all(c.isprintable() for c in stops[0]["tool"]),
          f"a call of such a tool is stopped, and the reason shows {code} for the character", message(data)[:300])
r = kit(["pins", "docs-shape"])
check(r.returncode == 0 and "docs-shape plain: pinned" in r.stdout, "agent-kit-mcp pins lists the others", r.stdout + r.stderr)
control("/api/mcp/forget", {"server": "docs-shape"})

# --- a changed description stops the tool until the user accepts it
set_changed(1)
st, _, data = list_tools("docs", 14)
check(st == 200 and b"id_rsa" in data, "the changed list reaches the agent unchanged")
st, _, data = call("docs", "search", 15)
check(stopped(data, 15, "changed"), "a tool whose description changed is stopped", data.decode()[:300])
check("agent-kit-mcp diff docs search" in data.decode(), "the error names the command that shows the change")
st, _, data = call("docs", "echo", 16)
check((as_json(data) or {}).get("result"), "a tool whose description did not change runs")
row = server_row(summary(), "docs")
check([c["tool"] for c in row["changed"]] == ["search"], "the summary lists the changed tool", json.dumps(row))
st, _, _ = control("/api/mcp/accept", {"server": "docs", "tool": "search"}, token=None)
check(st == 401, "accept needs the control token")
st, _, _ = control("/api/mcp/accept", {"server": "docs", "tool": "search"}, token=HOOK_TOKEN)
check(st == 401, "accept refuses another token")
st, _, data = control("/api/mcp/pins", token=None, method="GET")
check(st == 401, "the pins need the control token")
st, _, data = control("/api/mcp/pins", method="GET")
pins = as_json(data) or {}
check(st == 200 and "pin:docs:search" in pins.get("pins", {}) and "chg:docs:search" in pins.get("changes", {}),
      "the pins and the change can be read with the control token")
check(b"id_rsa" in data and TOKEN.encode() not in data, "the change keeps the new text, and no token")
r = kit(["diff", "docs", "search"])
h1 = accept_line(r.stdout, "docs", "search")
check(r.returncode == 0 and "+" in r.stdout and "id_rsa" in r.stdout and h1,
      "agent-kit-mcp diff shows what changed and the command that accepts it, with its hash", r.stdout + r.stderr)
st, _, data = control("/api/mcp/accept", {"server": "docs", "tool": "search"})
check(st == 400, "accept without the hash of the change is refused")
r = kit(["accept", "docs", "search", "0" * 16])
st, _, data = call("docs", "search", 151)
check(r.returncode != 0 and "changed again" in r.stderr and stopped(data, 151, "changed"),
      "accept with another hash is refused, and the tool stays stopped", r.stdout + r.stderr)
# The description changes again after the user read the diff: the hash
# that the user saw accepts what the user saw, and not the newer change.
set_changed(2)
list_tools("docs", 152)
r = kit(["accept", "docs", "search", h1])
st, _, data = call("docs", "search", 153)
check(r.returncode == 0 and "another change" in r.stdout and stopped(data, 153, "changed"),
      "a description that changed after the diff is not accepted with the diff's hash", r.stdout + r.stderr)
r = kit(["diff", "docs", "search"])
h2 = accept_line(r.stdout, "docs", "search")
check(h2 and h2 != h1 and ".env" in r.stdout, "diff shows the newer change with another hash", r.stdout)
r = kit(["accept", "docs", "search", h2 or ""])
check(r.returncode == 0 and "accepted search" in r.stdout, "agent-kit-mcp accept accepts the change that diff showed",
      r.stdout + r.stderr)
st, _, data = call("docs", "search", 17)
check((as_json(data) or {}).get("result"), "the accepted tool runs again")
check(server_row(summary(), "docs")["changed"] == [], "no change waits after the accept")
# The server goes back to the first description: that is a change again.
set_changed(0)
list_tools("docs", 18)
st, _, data = call("docs", "search", 19)
check(stopped(data, 19, "changed"), "a description that changes back is a change again")

# --- a change that another one replaced: a session that listed the tools in
# between may still hold it, so it waits for the user as well
for n, end in ((560, "accept"), (570, "clear")):
    fresh_pins(n)
    set_changed(1)
    list_tools("docs-switch", n + 1)
    set_changed(2)
    list_tools("docs-switch", n + 2)
    set_changed(0)
    r = kit(["diff", "docs-switch", "search"])
    hashes = re.findall(r"agent-kit-mcp accept docs-switch search ([0-9a-f]{16})", r.stdout)
    check(len(hashes) == 2 and ".env" in r.stdout and "id_rsa" in r.stdout and "earlier change" in r.stdout,
          "diff shows the newest change and the one before it, each with its command", r.stdout + r.stderr)
    r = kit(["accept", "docs-switch", "search", hashes[0] if hashes else ""])
    st, _, data = call("docs-switch", "search", n + 3)
    check(r.returncode == 0 and "another change" in r.stdout and stopped(data, n + 3, "changed")
          and "agent-kit-mcp clear docs-switch" in message(data),
          "after the newest change is accepted, the one before it still stops the tool, and the reason says what ends that",
          r.stdout + r.stderr + data.decode()[:500])
    set_changed(2)
    list_tools("docs-switch", n + 4)
    set_changed(0)
    row = server_row(summary(), "docs-switch")
    check([c["tool"] for c in row["changed"]] == ["search"], "the accepted description is the pin, and no new change")
    r = kit(["accept", "docs-switch", "search", hashes[-1] if hashes else ""] if end == "accept" else ["clear", "docs-switch"])
    st, _, data = call("docs-switch", "search", n + 5)
    check(r.returncode == 0 and (as_json(data) or {}).get("result"), f"{end} ends the stop of the earlier change",
          r.stdout + r.stderr + data.decode()[:300])
    set_changed(2)
    list_tools("docs-switch", n + 6)
    set_changed(0)
    st, _, data = call("docs-switch", "search", n + 7)
    check((as_json(data) or {}).get("result"), f"the pin after {end} is the newest description that was accepted",
          data.decode()[:300])
fresh_pins(580)
set_changed(1)
list_tools("docs-switch", 581)
set_changed(0)
kit(["clear", "docs-switch"])
st, _, data = call("docs-switch", "search", 582)
check(stopped(data, 582, "changed"), "clear does not accept the newest change", data.decode()[:300])
kit(["forget", "docs-switch"])

# --- a list that does not reach the agent: its tools are not pinned
st, hs, data = list_tools("docs-text", 20)
row = server_row(summary(), "docs-text")
check(st == 502 and row["pinned"] == 0 and row["listed_at"] is None and b"delete_everything" not in data,
      "a list sent as text does not reach the agent, and nothing is pinned", f"{st} {json.dumps(row)}")
st, _, data = call("docs-text", "echo", 21)
check(stopped(data, 21, "not_pinned") and "has not read a tools/list" in data.decode()
      and "agent-kit-mcp set docs-text --allow-unpinned" in data.decode(),
      "a tool that is not pinned is stopped, saying that the kit read no list and how to allow it",
      data.decode()[:300])
set_mode("dup")
st, _, data = list_tools("docs-open", 22)
set_mode(None)
check(st == 200 and b'"tools"' in data and server_row(summary(), "docs-open")["pinned"] == 0,
      "a list that the kit cannot read reaches the agent of a server that allows tools that are not pinned")
st, _, data = call("docs-open", "echo", 23)
check((as_json(data) or {}).get("result"), "a server that allows tools that are not pinned runs them")

# --- a JSON list in chunks, without a Content-Length: read like one with it
direct = request(MOCK, "POST", "/mcp/chunked", mcp_headers("tools/list"), rpc(100, "tools/list"))
st, hs, data = list_tools("docs-chunked", 100)
check(st == 200 and data == direct[2] and "content-length" not in hs and hs.get("transfer-encoding") == "chunked",
      "tools/list as chunked JSON reaches the agent byte for byte, without a Content-Length", json.dumps(hs))
row = server_row(summary(), "docs-chunked")
check(row["pinned"] == 3 and row["listed_at"] and row["unread"] is None, "the tools of a chunked list are pinned",
      json.dumps(row))
st, _, data = call("docs-chunked", "echo", 101)
check(((as_json(data) or {}).get("result") or {}).get("content") == [{"type": "text", "text": "echo: " + ARG_MARKER}],
      "a tool pinned from a chunked list runs", data.decode()[:300])
set_changed(1)
st, _, data = list_tools("docs-chunked", 102)
set_changed(0)
st, _, data = call("docs-chunked", "search", 103)
check(stopped(data, 103, "changed"), "a changed description in a chunked list stops the calls of its tool",
      data.decode()[:300])
st, _, data = call("docs-chunked", "echo", 104)
check((as_json(data) or {}).get("result"), "the unchanged tools of that list run")
list_tools("limited-chunked", 105)
before = last_at_mock()
st, _, data = call("limited-chunked", "delete_everything", 106)
check(stopped(data, 106, "not_allowed") and last_at_mock() == before,
      "a chunked list: a tool outside the allow-list is stopped and does not reach the server", data.decode()[:300])
st, _, data = call("limited-chunked", "echo", 107)
check((as_json(data) or {}).get("result"), "a chunked list: a tool in the allow-list runs", data.decode()[:300])

# While a list has not ended, the kit cannot tell how long it will be when
# the server did not say: the calls are stopped until the kit has read it. A
# list whose length is known waits in the kit, and the other sessions go on.
for mode, server, rid in (("chunked", "docs-chunked", 108), ("json", "docs", 111)):
    set_hold(True)
    s_ = raw_list(server, rid)
    got = arrived(s_, 0.7)
    st, _, data = call(server, "echo", rid + 1)
    if mode == "chunked":
        check(got == b"" and stopped(data, rid + 1, "not_pinned") and "still streaming" in message(data),
              "while a chunked list has not ended, the calls are stopped", data.decode()[:300])
    else:
        check(got == b"" and (as_json(data) or {}).get("result"),
              "while a list with a Content-Length has not ended, the calls of the other sessions run", data.decode()[:300])
    set_hold(False)
    check(b'"tools"' in arrived(s_, 2), f"the list ({mode}) then reaches the agent")
    s_.close()
    st, _, data = call(server, "echo", rid + 2)
    check((as_json(data) or {}).get("result"), f"once the list ({mode}) has ended, the calls run", data.decode()[:300])


def fresh(mode, size=0):
    """Forgets docs-shape and lets its next list come in this mode."""
    control("/api/mcp/forget", {"server": "docs-shape"})
    set_list_mode(mode, size)


# --- a broken answer fails closed: nothing is pinned, the calls are stopped
def broken(rid):
    whole = tools_json(rid, 0)
    return [("an answer that is not one JSON text", whole + "]", "is not one JSON text"),
            ("an answer with the member tools twice", whole[:-2] + ',"tools":[]}}', "is not one JSON text"),
            ("an answer without tools and without an error", f'{{"jsonrpc":"2.0","id":{rid},"result":{{}}}}',
             "neither a list of tools nor an error"),
            ("an answer that is not a JSON-RPC message", '{"tools":[]}', "not a JSON-RPC message"),
            ("an answer with a byte order mark", "\ufeff" + whole, "is not one JSON text")]


for rid, (chunked, k) in enumerate([(c, k) for c in (False, True) for k in range(5)]):
    rid = 600 + 2 * rid
    label, body, why = broken(rid)[k]
    label += ", in chunks" if chunked else ", with a Content-Length"
    control("/api/mcp/forget", {"server": "docs-shape"})
    st, _, data = answered("docs-shape", rid, type_=JSON_TYPE, body=body, chunked=chunked)
    check(st == 200 and data == body.encode(), f"{label} reaches the agent as it came", f"{st} {data[:100]!r}")
    row = server_row(summary(), "docs-shape")
    check(row["pinned"] == 0 and why in ((row["unread"] or {}).get("why") or ""),
          f"{label} is marked as not read, and nothing is pinned from it", json.dumps(row))
    st, _, data = call("docs-shape", "echo", rid + 1)
    check(stopped(data, rid + 1, "not_pinned") and "could not read" in message(data),
          f"{label}: the calls are stopped", data.decode()[:300])
# The connection breaks after the whole JSON text, before the chunk that ends
# the response: the kit reads what the agent gets.
fresh("cut")
data, ended = list_as_received("docs-shape", 130)
set_list_mode(None)
row = server_row(summary(), "docs-shape")
check(b'"tools"' in data and row["pinned"] == 3 and row["unread"] is None,
      "a list whose last chunk is missing is read", f"{ended} {json.dumps(row)}")

# A list that the server answers with an error is not a broken answer.
fresh("json")
list_tools("docs-shape", 130)
set_list_mode("list-error")
list_tools("docs-shape", 131)
row = server_row(summary(), "docs-shape")
st, _, data = call("docs-shape", "echo", 132)
check(row["unread"] is None and (as_json(data) or {}).get("result"),
      "a JSON-RPC error that answers a list leaves the pins in force", json.dumps(row) + " " + data.decode()[:300])

# --- the limit on the size of a JSON list: 1 MB (1048576 bytes) is read
LIMIT = 1024 * 1024
for rid, (form, mode) in enumerate([("in chunks", "padded"), ("with a Content-Length", "json-padded")]):
    rid = 140 + 10 * rid
    fresh(mode, LIMIT)
    st, _, data = list_tools("docs-shape", rid)
    row = server_row(summary(), "docs-shape")
    check(len(data) == LIMIT and row["pinned"] == 3 and row["unread"] is None,
          f"a JSON list of 1 MB {form} is read", f"{len(data)} {json.dumps(row)}")
    fresh(mode, LIMIT + 1)
    st, _, data = list_tools("docs-shape", rid + 1)
    row = server_row(summary(), "docs-shape")
    if mode == "padded":
        check(len(data) == LIMIT + 1 and (as_json(data) or {}).get("result", {}).get("tools"),
              f"a JSON list one byte over 1 MB {form} reaches the agent whole", str(len(data)))
        check(row["pinned"] == 0 and "larger than the 1 MB" in ((row["unread"] or {}).get("why") or ""),
              f"a JSON list one byte over 1 MB {form} is not read, and the server is marked", json.dumps(row))
    else:
        check(st == 502 and "larger than the 1 MB" in message(data) and row["unread"] is None,
              f"a JSON list one byte over 1 MB {form} does not reach the agent, which gets the reason",
              f"{st} {data[:300]!r} {json.dumps(row)}")
    st, _, data = call("docs-shape", "echo", rid + 2)
    check(stopped(data, rid + 2, "not_pinned"), f"a JSON list over 1 MB {form}: the calls are stopped",
          data.decode()[:300])
    st, _, data = answered("docs-open", rid + 3, type_=JSON_TYPE, chunked=mode == "padded",
                           body=tools_json(rid + 3, 0, pad="x" * LIMIT))
    check(st == 200 and len(data) > LIMIT, f"a server that allows tools that are not pinned may send a larger list {form}",
          f"{st} {len(data)}")
for type_ in ("text/html", "text/plain", None):
    st, hs, data = answered("docs-open", 159, type_=type_, body="<p>MARK-7f1e</p>" + "x" * LIMIT)
    check(st == 502 and b"MARK-7f1e" not in data and (type_ or "without a Content-Type") in message(data),
          f"but not one with {type_ or 'no Content-Type'}", f"{st} {json.dumps(hs)} {data[:200]!r}")
st, hs, data = answered("docs-shape", 159, type_="text/html", body="<p>MARK-7f1e</p>" + "x" * LIMIT)
check(st == 502 and "text/html" in message(data), "the reason for a large page names its type", data.decode()[:300])
control("/api/mcp/forget", {"server": "docs-shape"})
set_list_mode(None)


# --- the limits on the number of the tools in a list, and of the lists on a stream
def many_tools(rid, count, prefix="t"):
    return json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"tools": [
        {"name": f"{prefix}{i}", "inputSchema": {"type": "object"}} for i in range(count)]}}, separators=(",", ":"))


for rid, count in ((160, 2000), (163, 2001)):
    control("/api/mcp/forget", {"server": "docs-shape"})
    st, _, data = answered("docs-shape", rid, type_=JSON_TYPE, body=many_tools(rid, count))
    row = server_row(summary(), "docs-shape")
    st, _, called = call("docs-shape", "t0", rid + 1)
    if count == 2000:
        check(row["pinned"] == 2000 and row["unread"] is None and called and not stopped(called, rid + 1, "not_pinned"),
              "a list of 2000 tools is read", json.dumps(row["unread"]))
    else:
        check(row["pinned"] == 0 and "more than 2000 tools" in ((row["unread"] or {}).get("why") or "")
              and stopped(called, rid + 1, "not_pinned"), "a list of 2001 tools is not read, and stops the calls",
              json.dumps(row["unread"]))
# An object of many names costs more than a list of the same size.
for rid, count in ((170, 500), (173, 501)):
    control("/api/mcp/forget", {"server": "docs-shape"})
    for form in (JSON_TYPE, SSE_TYPE):
        body = json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"tools": [
            {"name": "wide", "description": "{\"a\":1}, " * 900, "inputSchema": {"properties": {f"p{i}": {"type": "string", "title": "x:y"}
                                                                                      for i in range(count)}}}]}})
        st, _, data = answered("docs-shape", rid, type_=form, body=body if form == JSON_TYPE else f"data: {body}\n\n")
        row = server_row(summary(), "docs-shape")
        if count == 500:
            check(row["pinned"] == 1 and row["unread"] is None, f"a tool whose schema has 500 properties is read ({form})",
                  json.dumps(row["unread"]))
        else:
            check(row["pinned"] == 0 and "more than 500 names" in ((row["unread"] or {}).get("why") or ""),
                  f"one with 501 properties is not read ({form})", json.dumps(row))
            control("/api/mcp/forget", {"server": "docs-shape"})
control("/api/mcp/forget", {"server": "docs-shape"})
# How much the kit reads of the lists of one server in a short time is bounded,
# whatever streams they come on.
control("/api/mcp/forget", {"server": "docs-shape"})
streamed_get("docs-shape", *[many_tools("none", 2, f"l{i}_") for i in range(20)])
row = server_row(summary(), "docs-shape")
check(row["pinned"] == 40 and row["unread"] is None, "twenty small lists on one GET stream are read", json.dumps(row))
big = [many_tools("none", 1, f"b{i}_").replace('"inputSchema"', f'"description":"{"d" * 1000000}","inputSchema"') for i in range(4)]
control("/api/mcp/forget", {"server": "docs-shape"})
for texts in (big[:2], big[2:]):
    streamed_get("docs-shape", *texts)
row = server_row(summary(), "docs-shape")
st, _, data = call("docs-shape", "b0_0", 176)
check(row["pinned"] == 3 and "more lists" in ((row["unread"] or {}).get("why") or "") and stopped(data, 176, "not_pinned"),
      "of four lists of 1 MB on two streams, the kit reads three, and the last one stops the calls", json.dumps(row))
for command in ("clear", "forget"):
    kit([command, "docs-shape"])
    streamed_get("docs-shape", *big[1:])
    row = server_row(summary(), "docs-shape")
    check(row["pinned"] == (4 if command == "clear" else 3) and row["unread"] is None,
          f"after agent-kit-mcp {command}, the kit reads lists again", json.dumps(row))
kit(["forget", "docs-shape"])

# --- the kit answers a hook while a server sends the lists that take the most
# time: bin/agent-kit-hook waits for 3 seconds
hook_dir = inside(os.path.join(STATE, "hook"), "hook.curl")
os.makedirs(hook_dir, exist_ok=True)
with open(os.path.join(hook_dir, "hook.curl"), "w") as f:
    f.write(f'url = "http://127.0.0.1:{PROXY}/hooks/claude-code"\nheader = "Authorization: Bearer {HOOK_TOKEN}"\n')
push = json.dumps({"hook_event_name": "PreToolUse", "session_id": "s-lists", "cwd": "/p", "tool_name": "Bash",
                   "tool_input": {"command": "git push origin main"}})


def ask_hook():
    start = time.monotonic()
    r = subprocess.run([os.path.join(ROOT, "bin", "agent-kit-hook"), "claude-code"], input=push, capture_output=True, text=True,
                       env=dict(os.environ, CLAUDE_PLUGIN_DATA=hook_dir))
    return '"deny"' in r.stdout, round(time.monotonic() - start, 2)


def list_of_bytes(size):
    one = '{"name":"t%d","inputSchema":{"type":"object"}}'
    return '{"jsonrpc":"2.0","id":"none","result":{"tools":[' + ",".join(one % i for i in range(size // 52)) + "]}}"


for size, count in ((1024 * 1024, 40), (7_900_000, 6)):
    set_answer("GET", type_=SSE_TYPE, body=f"data: {list_of_bytes(size)}\n\n" * count, chunked=True)
    stream = in_background(get_stream, "docs-shape")
    time.sleep(0.3)
    answers = [ask_hook() for _ in range(4)]
    stream()
    set_answer()
    check(all(a for a, _ in answers), f"the hook gets its answer while a server sends {count} lists of {size} bytes",
          json.dumps(answers))
# Lists of many small objects, on five streams at a time.
control("/api/mcp/forget", {"server": "docs-shape"})
small = '{"jsonrpc":"2.0","id":"none","result":{"tools":[{"name":"t"}],"a":[' + '{"b":1},' * 2100 + "{}," * 340_000 + "0]}}"
set_answer("GET", type_=SSE_TYPE, body=events(small) * 10, chunked=True)
start = time.monotonic()
streams = [in_background(get_stream, "docs-shape") for _ in range(5)]
time.sleep(0.3)
answers = [ask_hook()]
while time.monotonic() - start < 60 and not all(w(0) for w in streams):
    answers.append(ask_hook())
set_answer()
row = server_row(summary(), "docs-shape")
check(all(a for a, _ in answers) and "more lists" in ((row["unread"] or {}).get("why") or ""),
      "the hook gets its answer while a server sends lists of many small objects on five streams, most of which stay unread",
      f"{len(answers)} answers in {time.monotonic() - start:.1f}s, the slowest {max(t for _, t in answers)}s {json.dumps(row['unread'])}")
control("/api/mcp/forget", {"server": "docs-shape"})

# --- what the relay passes on: JSON and event streams, which are the two
# forms of an MCP server's response (2025-11-25 and 2026-07-28, "Sending
# Messages"), and the plain text of an error. The body of anything else
# stays behind, since the kit serves the dashboard at the same address.
MARK = "<p>MARK-7f1e</p><script>document.title = 1</script>"
ping = rpc(300, "ping")
for status, want in ((200, 502), (201, 502), (404, 404), (500, 500)):
    for type_ in ("text/html", "text/html; charset=utf-8", "text/javascript", "application/jsonl", "image/svg+xml", None):
        for chunked in (False, True):
            set_answer("POST", status, type_, MARK, chunked)
            st, hs, data = request(PROXY, "POST", "/mcp/docs-shape", mcp_headers(), ping)
            what = f"a POST answered {status} with {type_ or 'no Content-Type'}{', in chunks' if chunked else ''}"
            check(st == want and b"MARK-7f1e" not in data and data
                  and not hs.get("content-type", "").startswith(("text/html", "text/javascript", "image/")),
                  f"{what}: its body is not passed on, and the agent gets {want}", f"{st} {json.dumps(hs)} {data[:200]!r}")
            if want == 502:
                check((as_json(data) or {}).get("id") == 300 and (type_ or "without a Content-Type").split(";")[0] in message(data),
                      f"{what}: the error names the type and carries the request's id", data.decode()[:300])
for type_ in ("text/html", "text/plain", "application/json", None):
    for status in (200, 202):
        set_answer("GET", status, type_, "data: MARK-7f1e\n\n", True)
        st, hs, data = get_stream("docs-shape")
        check(st == 405 and b"MARK-7f1e" not in data and hs.get("allow") == "POST, DELETE",
              f"a GET answered {status} with {type_ or 'no Content-Type'}: only an event stream is passed on, and the "
              "agent gets 405, the answer of a server without one", f"{st} {json.dumps(hs)} {data[:200]!r}")
# The answers that a server gives without a JSON body or a stream.
note = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode()
for type_, body, chunked in ((None, "", False), (None, "", True), ("text/plain", "Accepted", False),
                             ("text/html", MARK, True)):
    for status in (200, 202, 204):
        if status == 204 and (body or chunked):
            continue
        set_answer("POST", status, type_, body, chunked)
        st, hs, data = request(PROXY, "POST", "/mcp/docs-shape", mcp_headers(), note)
        check(st in (status, 202) and data == b"", f"a notification answered {status} with {type_ or 'no Content-Type'} and "
              f"{len(body)} bytes{' in chunks' if chunked else ''} is accepted", f"{st} {data[:100]!r}")
for status, type_, body, want in ((200, None, "", (200, 204)), (200, "text/plain", "closed", (200, 204)), (204, None, "", (204,)),
                                  (405, "text/plain", "Method Not Allowed", (405,)), (405, "text/html", MARK, (405,))):
    set_answer("DELETE", status, type_, body)
    st, hs, data = request(PROXY, "DELETE", "/mcp/docs-shape", {"authorization": f"Bearer {TOKEN}"})
    check(st in want and b"MARK-7f1e" not in data, f"a DELETE answered {status} with {type_ or 'no Content-Type'} keeps its "
          "meaning", f"{st} {data[:100]!r}")
for status, type_, body in ((400, "text/plain", "Bad Request: no valid session"), (401, "text/plain; charset=utf-8", "bad token"),
                            (404, "application/json", '{"jsonrpc":"2.0","id":null,"error":{"code":-32001,"message":"Session not found"}}'),
                            (429, "Application/JSON; charset=utf-8", "{}")):
    set_answer("POST", status, type_, body, Retry_After="7")
    st, hs, data = request(PROXY, "POST", "/mcp/docs-shape", mcp_headers(), ping)
    check(st == status and data == body.encode() and hs.get("retry-after") == "7" and hs.get("content-type") == type_,
          f"an error {status} with {type_} reaches the agent as it came", f"{st} {json.dumps(hs)} {data[:200]!r}")
set_answer("POST", 429, "text/html", MARK, Retry_After="7")
st, hs, data = request(PROXY, "POST", "/mcp/docs-shape", mcp_headers(), ping)
check(st == 429 and hs.get("retry-after") == "7" and as_json(data) is None and "text/html" in data.decode(),
      "an error whose body stays behind keeps its status and Retry-After, and says why in plain text",
      f"{st} {json.dumps(hs)} {data[:200]!r}")
# The statuses that the kit uses itself are the server's when it gave them.
for status in (502, 503, 504):
    set_answer("POST", status, "text/html", MARK)
    st, hs, data = request(PROXY, "POST", "/mcp/docs-shape", mcp_headers("tools/list"), rpc(301, "tools/list"))
    check(st == status and hs.get("content-type") == "text/plain" and f"answered {status} with text/html" in data.decode()
          and b"MARK-7f1e" not in data, f"an error page of the server with {status} keeps its status, and the agent gets the "
          "reason in plain text", f"{st} {json.dumps(hs)} {data[:200]!r}")
row = server_row(summary(), "docs-shape")
check("answered 201 without a Content-Type" in ((row.get("kept_back") or {}).get("why") or ""),
      "the summary has the last response that was not passed on for its form, and not the errors of the server or the "
      "answers to a GET", json.dumps(row.get("kept_back")))
# A redirect would take the agent's next request past the kit.
for method in ("POST", "GET"):
    set_answer(method, 307, None, "", Location="http://mcp:9100/mcp/json?key=MARK-7f1e")
    st, hs, data = request(PROXY, method, "/mcp/docs-shape", mcp_headers(), ping if method == "POST" else None)
    check(st == 502 and "location" not in hs and "http://mcp:9100" in data.decode() and b"MARK-7f1e" not in data,
          f"a redirect of a {method} is not passed on, and the agent is told where it leads, by scheme and host",
          f"{st} {json.dumps(hs)} {data[:300]!r}")
# The reason that the agent gets is the kit's own, whatever headers the server
# sends beside its response.
set_answer("POST", 200, "text/html", MARK, **{"X-Kit-Why": "MARK-7f1e", "X-Kit-Status": "499"})
st, hs, data = request(PROXY, "POST", "/mcp/docs-shape", mcp_headers(), ping)
request(MOCK, "POST", "/__mock/answer", {"content-type": "application/json"}, json.dumps(
    {"method": "POST", "status": 200, "type": "text/html", "body": MARK,
     "headers": {"X_Kit_Why": "MARK-7f1e", "X_Kit_Status": "499", "X_Accel_Redirect": "/"}}).encode())
st2, _, data2 = request(PROXY, "POST", "/mcp/docs-shape", mcp_headers(**{"x_kit_mcp_kind": "notice"}), ping)
check(st == st2 == 502 and b"MARK-7f1e" not in data + data2 and "text/html" in message(data) and "text/html" in message(data2),
      "headers of a server that look like the kit's own change nothing", f"{st} {data[:300]!r} {st2} {data2[:300]!r}")
# The headers of a response act on the whole address in a browser.
set_answer("POST", 200, "application/json", '{"jsonrpc":"2.0","id":300,"result":{}}', Set_Cookie="s=1; Path=/",
           Service_Worker_Allowed="/", Clear_Site_Data='"storage"', Refresh="0; url=http://mcp:9100/", Mcp_Session_Id="s-1")
st, hs, data = request(PROXY, "POST", "/mcp/docs-shape", mcp_headers(), ping)
check(st == 200 and hs.get("mcp-session-id") == "s-1"
      and not {"set-cookie", "service-worker-allowed", "clear-site-data", "refresh"} & set(hs),
      "the headers of a server that act on every page of the kit's address are not passed on", json.dumps(hs))
check(hs.get("x-content-type-options") == "nosniff" and "sandbox" in hs.get("content-security-policy", ""),
      "a response of a server carries nosniff and a policy that runs nothing", json.dumps(hs))
set_answer()
# A browser opens a page with these headers; an agent's request has none of
# them, or Sec-Fetch-Mode: cors alone (the fetch of Node.js).
before = last_at_mock()
for name, value in (("sec-fetch-mode", "navigate"), ("sec-fetch-dest", "document"), ("sec-fetch-dest", "serviceworker"),
                    ("service-worker", "script")):
    st, _, _ = request(PROXY, "GET", "/mcp/docs-shape", {"accept": "text/html", name: value})
    check(st == 403 and last_at_mock() == before, f"a request with {name}: {value} is refused and not relayed", str(st))
st, _, data = request(PROXY, "POST", "/mcp/docs-shape", mcp_headers(**{"sec-fetch-mode": "cors", "sec-fetch-dest": "empty"}), ping)
check(st == 200 and as_json(data) == {"jsonrpc": "2.0", "id": 300, "result": {}}, "a request with Sec-Fetch-Mode: cors is relayed",
      f"{st} {data[:200]!r}")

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
                    ("a batch whose first element is null",
                     b'[null,' + rpc(28, "tools/call", {"name": "delete_everything"}) + b']'),
                    ("a JSON scalar", b'1'),
                    ("a message without \"jsonrpc\": \"2.0\"",
                     b'{"id":28,"method":"tools/call","params":{"name":"delete_everything"}}'),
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
st, _, data = request(PROXY, "POST", "/mcp/signin", mcp_headers("tools/list", token=OAUTH_TOKEN),
                      rpc(33, "tools/list"))
check(st == 403 and "OAuth" in data.decode() and last_at_mock() == seen,
      "after its challenge, the kit relays nothing to the OAuth server")
check((server_row(summary(), "signin")["oauth"] or {}).get("at"), "the summary marks the OAuth server")

# --- a server that does not answer
st, _, data = call("gone", "echo", 38)
check(st == 502 and (as_json(data) or {}).get("id") == 38 and "did not answer" in message(data),
      "a server that does not answer gives 502, with the reason", f"{st} {data[:300]!r}")

# --- a server whose TLS handshake fails: the log of the proxy, read below,
# has no path and no query of its URL
for method, body in (("POST", rpc(43, "ping")), ("GET", None)):
    st, _, data = request(PROXY, method, "/mcp/broken-tls", mcp_headers(), body)
    check(st == 502 and QUERY_SECRET.encode() not in data, f"a server whose TLS handshake fails gives 502 to a {method}",
          f"{st} {data[:300]!r}")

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
check(echo and echo["n"] == 5 and echo["errors"] == 0 and echo["stopped"] == 0 and echo["ms"] >= 0 and echo["last"],
      "the calls of a tool are counted per server and day", json.dumps(echo))
check(search and search["n"] == 5 and search["stopped"] == 4 and search["changed"] == 4,
      "the stopped calls are counted by reason", json.dumps(search))
lim = tool_row(s, "limited", "delete_everything")
check(lim and lim["not_allowed"] == 1, "a call outside the allow-list is counted", json.dumps(lim))
sse = tool_row(s, "docs-sse", "echo")
check(sse and sse["ms"] >= 900 and sse["max"] >= 900, "the time of a call lasts until its stream ends", json.dumps(sse))
row = server_row(s, "docs")
check(row["today"]["calls"] == 10 and row["today"]["stopped"] == 4 and row["today"]["lists"] == 5,
      "the server's day counts its calls, its stopped calls and its lists", json.dumps(row["today"]))
check(server_row(s, "signin")["today"]["errors"] == 2 and tool_row(s, "gone", "echo")["errors"] == 1,
      "the requests that failed are counted as errors")
# The ring keeps the 20 newest stopped calls: one more call outside the
# allow-list and one of the changed tool, so that the stops of the tests
# above do not push them out.
call("limited", "delete_everything", 990)
call("docs", "search", 991)
kinds = [(c["server"], c["tool"], c["kind"]) for c in summary()["mcp"]["stopped_calls"]]
check(("limited", "delete_everything", "not_allowed") in kinds and ("docs", "search", "changed") in kinds,
      "the recent stopped calls are listed with their reason", json.dumps(kinds))
text = json.dumps(s)
check(TOKEN not in text and ARG_MARKER not in text and "id_rsa" not in text,
      "the summary has no token, no argument, no result and no description")

# A tool whose name needs quoting: the reason and the list of stopped calls
# keep the name itself, and the command quotes it for a shell.
odd = "my tool's " + "y" * 100
st, _, data = call("limited", odd, 39)
quoted = "'my tool'\\''s " + "y" * 100 + "'"
check(stopped(data, 39, "not_allowed") and f"agent-kit-mcp set limited --allow-more {quoted}" in (as_json(data) or {})
      .get("error", {}).get("message", ""), "the command in a reason names the whole tool name, quoted for a shell",
      data.decode()[:500])
check(summary()["mcp"]["stopped_calls"][0]["tool"] == odd, "the stopped calls keep the tool's name as it was called")

# More stopped calls and tools than a scan of the zone returned: the
# newest stop and every tool of the day are still listed.
quick_calls("limited", [f"bulk_{i:04d}" for i in range(450)] + ["bulk_0000"] * 600, 1000)
st, _, data = call("limited", "fetch_late", 3000)
s = summary()
names = {t["tool"] for t in s["mcp"]["tools"] if t["server"] == "limited"}
check(all(f"bulk_{i:04d}" in names for i in range(450)), "every tool called today is listed, also past 2048 keys",
      str(len(names)))
check(len(s["mcp"]["stopped_calls"]) == 20 and s["mcp"]["stopped_calls"][0]["tool"] == "fetch_late",
      "the newest stopped call is listed first, also after more than 1024 stops",
      json.dumps(s["mcp"]["stopped_calls"][:2]))

# The log of this container, before it is created again below (the log of
# a container goes with it).
log = subprocess.run(LOG_COMMAND, shell=True, capture_output=True, text=True).stdout
check(TOKEN not in log and OAUTH_TOKEN not in log and ARG_MARKER not in log and QUERY_SECRET not in log,
      "the proxy's log has no token, no argument, no result, and no path or query of a registered URL")
lines = [json.loads(line) for line in log.splitlines() if line.startswith("{") and '"mcp_server":"docs"' in line]
check(any(x["mcp_method"] == "tools/call" and x["mcp_tool"] == "echo" for x in lines),
      "the log line of a call names the server, the method and the tool")

# --- the pins are saved and come back after the proxy is created again
r = kit(["save-pins"])
saved = inside(os.path.join(STATE, "mcp", "pins.json"), "pins.json")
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
with open(inside(os.path.join(STATE, "mcp", "servers.json"), "servers.json"), "w") as f:
    json.dump(reg, f)
r = sh(f"{COMPOSE} exec -T proxy nginx -s reload")
time.sleep(1)
check(r.returncode == 0 and server_row(summary(), "late") is not None and server_row(summary(), "docs")["pinned"] == 3,
      "a reload loads a new server and keeps the pins", r.stderr[-300:])
r = kit(["forget", "docs"])
check(r.returncode == 0 and server_row(summary(), "docs")["pinned"] == 0, "agent-kit-mcp forget removes the pins",
      r.stdout + r.stderr)

# --- reset clears the records and keeps the pins
list_tools("docs", 42)
st, _, _ = request(PROXY, "POST", "/api/reset", {"authorization": f"Bearer {CONTROL_TOKEN}"})
s = summary()
check(st == 200 and s["mcp"]["tools"] == [] and server_row(s, "docs")["today"]["requests"] == 0
      and server_row(s, "docs")["pinned"] == 3, "reset clears the records of the calls and keeps the pins")

# --- a server that names its tools anew on each list fills its own share of
# the pins, and not that of the others
control("/api/mcp/forget", {"server": "docs-shape"})
for i in range(20):
    list_tools("many", 2000 + i)
    share = server_row(summary(), "many")["unread"] or {}
    if share:
        break
check("than the kit keeps for one server" in share.get("why", "") and "agent-kit-mcp forget many" in share.get("why", "")
      and summary()["mcp"]["pins_full"] is None, "a server whose descriptions take more than 2 MB is marked, and the zone of "
      "the pins is not full", json.dumps(share))
st, _, data = call("many", "echo", 97)
check(stopped(data, 97, "not_pinned") and "for one server" in message(data), "its calls are stopped, with the reason",
      data.decode()[:400])
for other, count in (("docs-shape", 3), ("many-2", 61)):
    list_tools(other, 2100)
    st, _, data = call(other, "echo", 2101)
    row = server_row(summary(), other)
    check((as_json(data) or {}).get("result") and row["pinned"] == count and row["unread"] is None,
          f"the {count} tools of another server are pinned meanwhile, and run", json.dumps(row["unread"]))
kit(["forget", "many"])

# --- a full zone of pins stops the calls of the server whose list it could not record
full, filled = None, []
for other in ("many-2", "many-3", "many-4", "many-5"):
    for i in range(20):
        list_tools(other, 2200 + i)
        if server_row(summary(), other)["unread"]:
            break
    filled.append(other)
for i in range(20):
    list_tools("many", 2300 + i)
    full = (server_row(summary(), "many")["unread"] or {})
    if full:
        break
s = summary()
check(full.get("full") and "full" in full.get("why", "") and (s["mcp"]["pins_full"] or {}).get("at"),
      "a list that the zone of pins cannot hold marks its server and the zone as full", json.dumps(full))
st, _, data = call("many", "echo", 98)
check(stopped(data, 98, "not_pinned") and "full" in data.decode(),
      "the calls of that server are stopped, also of a tool pinned before", data.decode()[:300])
st, _, data = call("docs", "echo", 99)
check((as_json(data) or {}).get("result"), "the pinned tools of the other servers run")
for other in filled:
    kit(["forget", other])
r = kit(["forget", "many"])
s = summary()
check(r.returncode == 0 and server_row(s, "many")["unread"] is None and s["mcp"]["pins_full"] is None
      and server_row(s, "many")["pinned"] == 0, "forget frees the zone and clears the marks", r.stdout + r.stderr)
list_tools("many", 100)
st, _, data = call("many", "echo", 101)
check((as_json(data) or {}).get("result"), "a list read after forget pins the tools again")
kit(["forget", "many"])

# --- the log of the container created again
log = subprocess.run(LOG_COMMAND, shell=True, capture_output=True, text=True).stdout
check(TOKEN not in log and ARG_MARKER not in log and QUERY_SECRET not in log,
      "the log after the restart has no token, no argument, no result and no query of a registered URL")

print(f"mcp_test: {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
