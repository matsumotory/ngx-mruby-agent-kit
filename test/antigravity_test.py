"""Tests of the plugin for Antigravity CLI (test/run.sh starts the proxy and
the mock providers):

- the API key track for the Gemini API: the relay of generateContent and
  streamGenerateContent to the mock of test/mock_upstream.rb, the refusal
  of every request that does not carry a Gemini API key in X-Goog-Api-Key
  alone, and the usage that the proxy reads from the stream;
- the hook endpoint /hooks/antigravity with the input of Antigravity CLI's
  PreToolUse hook, the rules, the record of the calls, and bin/agent-kit-hook
  as the plugin's hooks.json runs it.

    python3 -I test/antigravity_test.py PROXY_PORT MOCK_GEMINI_PORT LOG_COMMAND

The requests follow what Antigravity CLI 1.5.26 sent in API key mode
(POST <base>/v1beta/models/<model>:streamGenerateContent?alt=sse with the
key in X-Goog-Api-Key and Accept-Encoding: gzip; the proposal in ngx_mruby,
section 4.1), and the hook input follows the PreToolUse example of the
CLI's hooks page (read on 2026-12-09). No agent and no provider is
involved.
"""
import hashlib
import http.client
import json
import os
import secrets
import subprocess
import sys
import tempfile

PROXY, MOCK = int(sys.argv[1]), int(sys.argv[2])
LOG_COMMAND = sys.argv[3]
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# test/run.sh names a file in AGENT_KIT_TEST_VALUES, and searches the output
# of the run for each value that a test writes there: no value made for the
# run may be printed, in a check's name or in its message.
VALUES = os.environ.get("AGENT_KIT_TEST_VALUES", "")
if not VALUES:
    sys.exit("antigravity_test: AGENT_KIT_TEST_VALUES is not set; test/run.sh names the file of the run's values")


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
        sys.exit(f"antigravity_test: {name} is not set; test/run.sh makes it for each run")
    KNOWN.append(value)
    return value


# The kit's tokens, which test/run.sh makes for the run.
CONTROL_TOKEN = env_token("AGENT_KIT_CONTROL_TOKEN")
HOOK_TOKEN = env_token("AGENT_KIT_HOOK_TOKEN")

# Credentials of the tests, made for this run from random values. The proxy
# does not check the form of a Gemini API key or of a bearer token, so they
# have no prefix; only the key of another provider carries sk-, the prefix
# by which the proxy refuses it (classify in proxy/providers/gemini.rb). None of the values,
# and none of their random parts, may reach the summary or the log.
PARTS = []


def made(prefix=""):
    part = secrets.token_hex(6)
    PARTS.append(part)
    record(part)
    return prefix + part


GEMINI_KEY = made()
SECOND_KEY = made()
BEARER = made()
OPENAI_KEY = made("sk-")
BASIC = made()
SECRETS = [GEMINI_KEY, SECOND_KEY, BEARER, OPENAI_KEY, BASIC, HOOK_TOKEN, CONTROL_TOKEN] + PARTS
PROMPT_MARKER = "PROMPT-MARKER-b81e"
INPUT_MARKER = "TOOL-INPUT-MARKER-5d0c"
MODEL = "gemini-test-pro"
STREAM = f"/v1beta/models/{MODEL}:streamGenerateContent?alt=sse"
UNARY = f"/v1beta/models/{MODEL}:generateContent"
BODY = json.dumps({"contents": [{"role": "user", "parts": [{"text": f"hello {PROMPT_MARKER}"}]}],
                   "generationConfig": {"temperature": 0}}, separators=(",", ":")).encode()

failures = []


def check(cond, name, detail=""):
    if cond:
        print(f"ok - {hide(name)}")
    else:
        print(f"not ok - {hide(name)} {hide(detail)}")
        failures.append(name)


def request(port, method, path, headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    c.putheader("Host", f"127.0.0.1:{port}")
    pairs = list(headers.items()) if isinstance(headers, dict) else list(headers or [])
    for k, v in pairs:
        c.putheader(k, v)
    if body is not None:
        c.putheader("Content-Length", str(len(body)))
    c.endheaders(body)
    r = c.getresponse()
    data = r.read()
    hs = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    if port == PROXY:
        check(not any(k.startswith("access-control-") for k in hs), f"no CORS header on {method} {path.split('?', 1)[0]}")
    return r.status, hs, data


def gemini_headers(key=GEMINI_KEY, **extra):
    h = {"content-type": "application/json", "accept-encoding": "gzip"}
    if key is not None:
        h["x-goog-api-key"] = key
    h.update({k.replace("_", "-"): v for k, v in extra.items()})
    return h


def as_json(data):
    try:
        return json.loads(data)
    except ValueError:
        return None


def summary():
    status, _, data = request(PROXY, "GET", "/api/summary")
    assert status == 200, status
    return json.loads(data)


def row(rows, sid):
    for r in rows:
        if r["id"] == sid:
            return r
    return None


def reset():
    return request(PROXY, "POST", "/api/reset", {"authorization": f"Bearer {CONTROL_TOKEN}"})


check(reset()[0] == 200, "reset before the tests")

# --- the API key track: the stream passes byte for byte, the request unchanged
hdrs = gemini_headers(x_mock_events="30", x_mock_input="20", x_mock_cache_read="100", x_mock_thoughts="7",
                      x_mock_tool_prompt="3")
direct = request(MOCK, "POST", STREAM, hdrs, BODY)
proxied = request(PROXY, "POST", STREAM, hdrs, BODY)
check(proxied[0] == 200 and proxied[2] == direct[2] and len(direct[2]) > 1000
      and proxied[1].get("content-type", "").startswith("text/event-stream"),
      "streamGenerateContent: the stream through the proxy is byte for byte the mock's",
      f"{proxied[0]} {len(proxied[2])} {len(direct[2])}")
check(proxied[1].get("x-mock-body-sha256") == hashlib.sha256(BODY).hexdigest(),
      "streamGenerateContent: the request body arrives unchanged")
check(proxied[1].get("x-mock-x-goog-api-key") == GEMINI_KEY and proxied[1].get("x-mock-authorization") == "-"
      and proxied[1].get("x-mock-x-api-key") == "-",
      "streamGenerateContent: X-Goog-Api-Key arrives unchanged, and no other credential")
check(proxied[1].get("x-mock-query") == "alt=sse", "streamGenerateContent: the query alt=sse arrives",
      proxied[1].get("x-mock-query"))
check(proxied[1].get("x-mock-accept-encoding") == "-",
      "streamGenerateContent: Accept-Encoding is removed, so that the stream is read uncompressed")
check(proxied[1].get("x-mock-provider") == "gemini", "streamGenerateContent: it reaches the Gemini API's upstream")

s = summary()
g = row(s["sessions"], "gemini-without-session")
# The mock's last event: promptTokenCount 120 (20 + 100 cached), cached 100,
# tool-use prompt 3, candidates 30, thoughts 7, total 160.
check(g is not None and g["provider"] == "gemini" and g["model"] == f"{MODEL}-mock-001" and g["requests"] == 1
      and g["forwarded"] == 1 and g["input_tokens"] == 23 and g["cache_read_tokens"] == 100
      and g["cache_write_tokens"] == 0 and g["output_tokens"] == 37 and g["total_tokens"] == 160,
      "summary: the session of the Gemini API, with the final usage of the stream and its modelVersion",
      json.dumps(g))

st, hs, data = request(PROXY, "POST", UNARY, gemini_headers(), BODY)
body = as_json(data) or {}
check(st == 200 and hs.get("x-mock-x-goog-api-key") == GEMINI_KEY and body.get("modelVersion") == f"{MODEL}-mock-001"
      and body.get("usageMetadata", {}).get("totalTokenCount") == 14,
      "generateContent: the request and the JSON answer pass unchanged", f"{st} {data[:120]!r}")
g = row(summary()["sessions"], "gemini-without-session")
check(g is not None and g["requests"] == 2 and g["forwarded"] == 2 and g["total_tokens"] == 160,
      "generateContent: a response without a stream counts as a request without tokens", json.dumps(g))

# --- a request over the limit of 32 MB, with a key in its query: nginx
# answers 413 before the proxy looks at the query, and the log, read below,
# has no key
c = http.client.HTTPConnection("127.0.0.1", PROXY, timeout=30)
c.putrequest("POST", f"{UNARY}?key={SECOND_KEY}")
c.putheader("Content-Length", str(33 * 1024 * 1024))
c.endheaders()
check(c.getresponse().status == 413, "a request over 32 MB is refused with 413")
c.close()

# --- every request without a Gemini API key alone is refused with 401
refusals = [
    ("no credential", STREAM, gemini_headers(key=None), "none"),
    ("a bearer token in Authorization (a Google sign-in)", STREAM,
     gemini_headers(key=None, authorization=f"Bearer {BEARER}"), "oauth"),
    ("the key only in the query parameter key", f"/v1beta/models/{MODEL}:streamGenerateContent?alt=sse&key={GEMINI_KEY}",
     gemini_headers(key=None), "other"),
    ("the key in the query beside the header", f"{UNARY}?key={GEMINI_KEY}", gemini_headers(), "other"),
    ("the query parameter key, percent-encoded", f"{UNARY}?%6Bey={GEMINI_KEY}", gemini_headers(key=None), "other"),
    ("the key in the query parameter $key beside the header", f"{UNARY}?$key={SECOND_KEY}", gemini_headers(), "other"),
    ("the key only in the query parameter $key", f"{STREAM}&$key={GEMINI_KEY}", gemini_headers(key=None), "other"),
    ("the query parameter $key, percent-encoded", f"{UNARY}?%24key={GEMINI_KEY}", gemini_headers(), "other"),
    ("the query parameter $key, wholly percent-encoded", f"{UNARY}?%24%6B%65%79={GEMINI_KEY}", gemini_headers(), "other"),
    ("a bearer token beside the key", STREAM, gemini_headers(authorization=f"Bearer {BEARER}"), "other"),
    ("an Authorization header that is not a bearer token", STREAM,
     gemini_headers(key=None, authorization=f"Basic {BASIC}"), "other"),
    ("an x-api-key header beside the key", STREAM, gemini_headers(x_api_key=GEMINI_KEY), "other"),
    ("the key header sent twice", STREAM,
     [("content-type", "application/json"), ("x-goog-api-key", GEMINI_KEY), ("x-goog-api-key", GEMINI_KEY)], "other"),
    ("an OpenAI key in the key header", STREAM, gemini_headers(key=OPENAI_KEY), "other"),
    ("the mark of a claude.ai sign-in", STREAM, gemini_headers(anthropic_beta="oauth-2025-04-20"), "oauth"),
    ("the mark of a ChatGPT sign-in", STREAM, gemini_headers(chatgpt_account_id="acct-test"), "oauth"),
]
for name, path, h, kind in refusals:
    st, hs, data = request(PROXY, "POST", path, h, BODY)
    err = (as_json(data) or {}).get("error", {})
    check(st == 401 and err.get("code") == 401 and err.get("status") == "UNAUTHENTICATED" and err.get("message")
          and "x-mock-provider" not in hs, f"401 for {name}", f"{st} {data[:160]!r}")
    check(GEMINI_KEY not in data.decode(errors="replace") and BEARER not in data.decode(errors="replace"),
          f"the refusal of {name} does not repeat the credential")
s = summary()
g = row(s["sessions"], "gemini-without-session")
check(g is not None and g["refused_no_key"] == 1 and g["refused_sign_in"] == 3 and g["refused_other_credential"] == 12
      and g["forwarded"] == 2, "summary: the refusals count by what the requests carried", json.dumps(g))

# --- the provider's errors pass with their status and count as errors
st, hs, data = request(PROXY, "POST", STREAM, gemini_headers(x_mock_status="503"), BODY)
check(st == 503 and (as_json(data) or {}).get("error", {}).get("code") == 503, "an error of the Gemini API passes on")
g = row(summary()["sessions"], "gemini-without-session")
check(g["upstream_errors"] == 1 and g["errors_by_status"] == {"503": 1}, "summary: the error of the provider",
      json.dumps(g))

# --- a budget: 429 in the Gemini API's error format
st, hs, data = request(PROXY, "POST", STREAM, gemini_headers(x_mock_input="2000"), BODY)
st2, hs2, data2 = request(PROXY, "POST", STREAM, gemini_headers(), BODY)
err = (as_json(data2) or {}).get("error", {})
check(st == 200 and st2 == 429 and err.get("status") == "RESOURCE_EXHAUSTED" and hs2.get("retry-after") == "86400"
      and "x-mock-provider" not in hs2, "the session budget answers 429 in the Gemini API's format",
      f"{st} {st2} {data2[:120]!r}")

# --- the paths: another method under /v1beta/ needs the key too, and goes on
check(reset()[0] == 200, "reset after the budget")
st, hs, _ = request(PROXY, "POST", f"/v1beta/models/{MODEL}:countTokens", gemini_headers(key=None), BODY)
check(st == 401 and "x-mock-provider" not in hs, "another method under /v1beta/ is refused without a key")
st, hs, _ = request(PROXY, "POST", f"/v1beta/models/{MODEL}:countTokens", gemini_headers(), BODY)
check(st == 404 and hs.get("x-mock-provider") == "gemini", "another method under /v1beta/ with a key reaches the API")

# --- the hook endpoint of Antigravity CLI
check(reset()[0] == 200, "reset before the hook tests")


def hook(payload, token=HOOK_TOKEN, **extra):
    h = {"content-type": "application/json"}
    if token is not None:
        h["authorization"] = f"Bearer {token}"
    h.update(extra)
    return request(PROXY, "POST", "/hooks/antigravity", h, json.dumps(payload).encode())


def pre_tool(session, tool, args, cwd="/workspace/project"):
    """The PreToolUse input of the CLI's hooks page."""
    payload = {"toolCall": {"id": "toolu_01", "name": tool, "args": args}, "stepIdx": 19,
               "hookEventName": "PreToolUse", "cwd": cwd, "conversationId": session,
               "workspacePaths": [cwd], "transcriptPath": "~/.gemini/antigravity/brain/x/.system_generated/logs/transcript.jsonl",
               "artifactDirectoryPath": "~/.gemini/antigravity/brain/x", "modelName": "gemini-test-flash",
               "lastUserInput": f"please {PROMPT_MARKER}"}
    st, _, data = hook(payload)
    return st, as_json(data)


SID = "ec33ebf9-0cba-4100-8142-c61503f6c587"
st, _, _ = hook({"hookEventName": "PreToolUse"}, token=None)
check(st == 401, "hook: no token is refused with 401")
st, _, _ = hook({"hookEventName": "PreToolUse"}, token=CONTROL_TOKEN)
check(st == 401, "hook: the control token is not the hook token")
st, _, _ = hook({"hookEventName": "PreToolUse"}, origin="http://evil.example")
check(st == 403, "hook: a cross-site Origin is refused with 403")
st, _, _ = request(PROXY, "POST", "/hooks/antigravity",
                   {"authorization": f"Bearer {HOOK_TOKEN}", "content-type": "application/json"}, b"not json")
check(st == 400, "hook: a body that is not JSON is refused with 400")
st, _, data = hook({"conversationId": SID, "hookEventName": "Stop"})
check(st == 200 and as_json(data) == {}, "hook: another event is answered with {}")

cases = [
    ("run_command", {"CommandLine": "git push origin main", "WaitMsBeforeAsync": 5000}, True, "git push to main"),
    ("run_command", {"CommandLine": "git status && git push -f origin HEAD:master"}, True, "git push to master"),
    ("run_command", {"CommandLine": "git push origin feature"}, False, "git push of a topic branch"),
    ("run_command", {"CommandLine": f"npm test {INPUT_MARKER}"}, False, "another command"),
    ("view_file", {"AbsolutePath": f"/etc/{INPUT_MARKER}"}, False, "another tool"),
    ("Bash", {"command": "git push origin main"}, False, "a tool named like Claude Code's, which this CLI does not have"),
    ("mcp__other__x", {}, False, "a name of Claude Code's MCP form: the MCP allow-list applies to Claude Code only"),
    ("write_to_file", {"TargetFile": "/elsewhere/a.rb"}, False, "a write: no-write-outside-project is Claude Code's"),
]
for tool, args, stop, name in cases:
    st, answer = pre_tool(SID, tool, args)
    if stop:
        check(st == 200 and (answer or {}).get("decision") == "deny"
              and "no-push-to-main" in (answer or {}).get("reason", ""), f"rules: {name} is stopped", json.dumps(answer))
    else:
        check(st == 200 and answer == {"decision": "allow"}, f"rules: {name} goes on", json.dumps(answer))
st, answer = pre_tool(SID, "run_command", {"CommandLine": "sleep 120"})
check((answer or {}).get("decision") == "deny", "rules: a rule of the user's directory reads the command",
      json.dumps(answer))
st, answer = pre_tool("other-session", "run_command", {"CommandLine": "ls"}, cwd="/workspace/other")
st, answer = pre_tool("../bad id", "run_command", {"CommandLine": "ls"})

a = summary()["antigravity"]
r = row(a["sessions"], SID)
tools = {t["name"]: t for t in (r or {}).get("tools_by_name", [])}
check(r is not None and r["project"] == "/workspace/project" and r["calls"] == 9 and r["denied"] == 3
      and tools.get("run_command", {}).get("n") == 5 and tools["run_command"].get("denied") == 3
      and tools.get("view_file", {}).get("n") == 1 and r["first"] and r["last"],
      "record: the session's calls and stopped calls, per tool, with its project", json.dumps(r))
check(row(a["sessions"], "antigravity-without-session") is not None and row(a["sessions"], "other-session") is not None,
      "record: an invalid conversationId counts under antigravity-without-session")
check(a["day"]["calls"] == 11 and a["day"]["denied"] == 3, "record: the day's calls and stopped calls",
      json.dumps(a["day"]))
stopped = a["stopped_calls"]
check(len(stopped) == 3 and stopped[0]["tool"] == "run_command" and stopped[0]["session"] == SID
      and stopped[0]["rule"] == "test-no-long-sleep" and stopped[1]["rule"] == "no-push-to-main",
      "record: the stopped calls, newest first, with rule and reason", json.dumps(stopped))
for i in range(20):
    pre_tool(SID, "run_command", {"CommandLine": "git push origin main"})
a = summary()["antigravity"]
check(len(a["stopped_calls"]) == 20 and all(c["rule"] == "no-push-to-main" for c in a["stopped_calls"]),
      "record: at most the 20 newest stopped calls, as for Claude Code", str(len(a["stopped_calls"])))
tel = summary()["telemetry"]
check(row(tel["sessions"], SID) is None and all(c["session"] != SID for c in tel["stopped_calls"]),
      "record: Antigravity CLI's calls are kept apart from what Claude Code reports")

# --- an input that JSON allows and the kit cannot read whole (see
# test/companion_test.py): the rules judge by the fields that it could read
HALF = "\ud83d"
before = summary()["antigravity"]["day"]
st, answer = pre_tool("s-unread", "run_command", {"CommandLine": "git push origin main", "x": HALF})
check(st == 200 and (answer or {}).get("decision") == "deny", "unread input: the rule reads the command beside a field that cannot be read",
      f"{st} {json.dumps(answer)}")
st, answer = pre_tool("s-unread", "run_command", {"CommandLine": "git push origin main"}, cwd=f"/workspace/{HALF}")
check(st == 200 and (answer or {}).get("decision") == "deny", "unread input: the rule reads the command when the working directory cannot be read",
      f"{st} {json.dumps(answer)}")
st, answer = pre_tool("s-unread", "view_file", {"AbsolutePath": HALF})
check(st == 200 and answer == {"decision": "allow"}, "unread input: a call that no rule looks at goes on", f"{st} {json.dumps(answer)}")
st, answer = pre_tool("s-unread", "run_command", {"CommandLine": f"echo {HALF}; git push origin main"})
check(st == 400 and "could not read" in (answer or {}).get("error", ""),
      "unread input: when the kit could not read the command, the answer is an error", f"{st} {json.dumps(answer)}")
st, answer = pre_tool("s-unread", HALF, {"CommandLine": "git push origin main"})
check(st == 400, "unread input: when the kit could not read the tool's name, the answer is an error", f"{st} {json.dumps(answer)}")
day = summary()["antigravity"]["day"]
check(day.get("input_unread", 0) - before.get("input_unread", 0) == 5
      and day.get("input_unjudged", 0) - before.get("input_unjudged", 0) == 2 and day.get("input_unjudged_at")
      and day["calls"] - before["calls"] == 5, "unread input: the day counts these calls", json.dumps(day))

# An input nested more than 100 deep, of which the kit can read nothing.
body = json.dumps({"toolCall": {"id": "t9", "name": "run_command", "args": {"CommandLine": "git push origin main", "x": "@nest@"}},
                   "hookEventName": "PreToolUse", "cwd": "/workspace/project", "conversationId": "s-unread"})
st, _, _ = request(PROXY, "POST", "/hooks/antigravity", {"content-type": "application/json", "authorization": f"Bearer {HOOK_TOKEN}"},
                   body.replace('"@nest@"', "[" * 120 + "]" * 120).encode())
day = summary()["antigravity"]["day"]
check(st == 400 and day.get("input_unread", 0) - before.get("input_unread", 0) == 6
      and day.get("input_unjudged", 0) - before.get("input_unjudged", 0) == 3,
      "unread input: the day counts a call with arrays nested 120 deep, which is answered with an error", f"{st} {json.dumps(day)}")

# --- bin/agent-kit-hook antigravity, as the plugin's hooks.json runs it
HOOK = os.path.join(ROOT, "bin", "agent-kit-hook")
with tempfile.TemporaryDirectory() as state:
    def run_hook(payload):
        env = dict(os.environ)
        env["AGENT_KIT_STATE_DIR"] = state
        p = subprocess.run(["sh", HOOK, "antigravity"], input=json.dumps(payload).encode(), capture_output=True,
                           env=env, timeout=20, cwd=ROOT)
        return p.returncode, p.stdout.decode(), p.stderr.decode()

    push = {"toolCall": {"id": "t1", "name": "run_command", "args": {"CommandLine": "git push origin main"}},
            "hookEventName": "PreToolUse", "cwd": "/workspace/project", "conversationId": "s-cmd"}
    code, out, err = run_hook(push)
    check(code == 0 and as_json(out) == {"decision": "allow"} and err == "",
          "hook command: without hook.curl it lets the call go on", f"{code} {out!r} {err!r}")
    d = os.path.join(state, "antigravity")
    os.makedirs(d)
    with open(os.path.join(d, "hook.curl"), "w") as f:
        f.write(f'url = "http://127.0.0.1:{PROXY}/hooks/antigravity"\nheader = "Authorization: Bearer {HOOK_TOKEN}"\n')
    code, out, err = run_hook(push)
    check(code == 0 and (as_json(out) or {}).get("decision") == "deny", "hook command: prints the deny of the endpoint",
          f"{code} {out!r} {err!r}")
    code, out, _ = run_hook(dict(push, toolCall={"id": "t2", "name": "run_command", "args": {"CommandLine": "ls"}}))
    check(code == 0 and as_json(out) == {"decision": "allow"}, "hook command: prints allow for a call that goes on",
          repr(out))
    with open(os.path.join(d, "hook.curl"), "w") as f:
        f.write('url = "http://127.0.0.1:9/hooks/antigravity"\nheader = "Authorization: Bearer x"\n')
    code, out, err = run_hook(push)
    check(code == 0 and as_json(out) == {"decision": "allow"},
          "hook command: when the proxy does not answer, the call goes on (fail open)", f"{code} {out!r}")
    open(os.path.join(d, "hook-block-on-failure"), "w").close()
    code, out, err = run_hook(push)
    answer = as_json(out) or {}
    check(code == 0 and answer.get("decision") == "deny" and "did not answer" in answer.get("reason", ""),
          "hook command: with hook-block-on-failure, it answers deny with exit status 0", f"{code} {out!r}")

# --- the setup and the hook find the same hook.curl without
# AGENT_KIT_STATE_DIR, as in real use: under XDG_STATE_HOME, or under
# ~/.local/state without it. HOME, CLAUDE_CONFIG_DIR, CODEX_HOME and every
# XDG_* directory point into a temporary directory first (AGENTS.md).
CONNECT = os.path.join(ROOT, "bin", "agent-kit-connect")
for case in ("XDG_STATE_HOME", "HOME"):
    with tempfile.TemporaryDirectory() as tmp:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("XDG_") and k not in ("AGENT_KIT_STATE_DIR", "AGENT_KIT_PORT")}
        env.update(HOME=os.path.join(tmp, "home"), CLAUDE_CONFIG_DIR=os.path.join(tmp, "home", ".claude"),
                   CODEX_HOME=os.path.join(tmp, "home", ".codex"))
        for k in [k for k in os.environ if k.startswith("XDG_")] + ["XDG_CONFIG_HOME", "XDG_DATA_HOME",
                                                                     "XDG_CACHE_HOME", "XDG_STATE_HOME"]:
            env[k] = os.path.join(tmp, "xdg", k)
        if case == "HOME":
            del env["XDG_STATE_HOME"]
            base = os.path.join(env["HOME"], ".local", "state", "ngx-mruby-agent-kit")
        else:
            base = os.path.join(env["XDG_STATE_HOME"], "ngx-mruby-agent-kit")
        outside = [k for k, v in env.items()
                   if (k.startswith("XDG_") or k in ("HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME"))
                   and not v.startswith(tmp + os.sep)]
        if outside:
            sys.exit(f"antigravity_test: {', '.join(outside)} outside the temporary directory; stopping")
        os.makedirs(base)
        with open(os.path.join(base, "kit.env"), "w") as f:
            f.write(f"AGENT_KIT_PORT={PROXY}\nAGENT_KIT_HOOK_TOKEN={HOOK_TOKEN}\n")
        p = subprocess.run(["sh", CONNECT, "antigravity-hooks", "apply", "--yes"], capture_output=True, env=env,
                           timeout=30, cwd=tmp)
        written = os.path.isfile(os.path.join(base, "antigravity", "hook.curl"))
        check(p.returncode == 0 and written, f"default state directory ({case}): the setup writes hook.curl there",
              p.stderr.decode()[-200:])
        payload = {"toolCall": {"id": "d1", "name": "run_command", "args": {"CommandLine": "git push origin main"}},
                   "hookEventName": "PreToolUse", "cwd": "/workspace/project", "conversationId": f"s-default-{case}"}
        p = subprocess.run(["sh", HOOK, "antigravity"], input=json.dumps(payload).encode(), capture_output=True,
                           env=env, timeout=20, cwd=ROOT)
        check(p.returncode == 0 and (as_json(p.stdout.decode()) or {}).get("decision") == "deny",
              f"default state directory ({case}): the hook reads that hook.curl and the endpoint's rule stops the call",
              p.stdout.decode()[-200:])

# --- the plugin's hook runs bin/agent-kit-hook from the plugin's root
with open(os.path.join(ROOT, "hooks.json")) as f:
    hooks = json.load(f)
pre = [h for group in hooks.values() for entry in group.get("PreToolUse", []) for h in entry["hooks"]]
check(len(pre) == 1 and pre[0]["command"] == "sh ./bin/agent-kit-hook antigravity" and pre[0]["timeout"] == 5,
      "hooks.json: one PreToolUse command hook, relative to the plugin's root, with a timeout of 5 s", json.dumps(pre))

# --- the dashboard has the sections of this plugin
st, _, page = request(PROXY, "GET", "/")
st2, _, script = request(PROXY, "GET", "/dashboard/app.js")
check(st == 200 and b"Reported by Antigravity CLI" in page, "dashboard: the section of Antigravity CLI's hooks")
check(st2 == 200 and b"gemini:" in script and b"GEMINI_API_KEY" in script,
      "dashboard: what to do about a refused Gemini request")

# --- nothing private is kept or shown
text = json.dumps(summary())
log = subprocess.run(LOG_COMMAND, shell=True, capture_output=True, timeout=60).stdout.decode(errors="replace")
for marker, what in [(PROMPT_MARKER, "the prompt"), (INPUT_MARKER, "the tool input"), ("mock-text", "the response")]:
    check(marker not in text, f"privacy: the summary has no {what}")
    check(marker not in log, f"privacy: the proxy's log has no {what}")
leaked = [x for x in SECRETS if x in log or x in text]
check(not leaked, "privacy: no key or token in the summary or the proxy's log", f"{len(leaked)} found")

check(reset()[0] == 200 and summary()["antigravity"]["sessions"] == [] and summary()["antigravity"]["stopped_calls"] == [],
      "reset: clears the records of Antigravity CLI")

print(f"antigravity_test: {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
