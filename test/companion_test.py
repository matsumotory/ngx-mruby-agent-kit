"""Tests of the subscription track: the OTLP receiver, the hook endpoint,
the rules and the thresholds of the day (test/run.sh starts the proxy).

    python3 -I test/companion_test.py PROXY_PORT LOG_COMMAND

The proxy runs with the settings that test/run.sh exports: the control
and hook tokens that it makes for the run, every built-in rule in force, AGENT_KIT_MCP_ALLOW=docs,tracker__read_issue,
a warning at 5000 tokens of the day and a stop at an estimated 0.5 USD, and
the user rules of test/rules/. The events and hook inputs follow the
examples and field lists of Claude Code's documentation (monitoring-usage
and hooks, read on 2026-12-09). No agent and no provider is involved.
"""
import http.client
import json
import os
import subprocess
import sys
import tempfile

PROXY = int(sys.argv[1])
LOG_COMMAND = sys.argv[2]
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# test/run.sh names a file in AGENT_KIT_TEST_VALUES, and searches the output
# of the run for each value that a test writes there: no value made for the
# run may be printed, in a check's name or in its message.
VALUES = os.environ.get("AGENT_KIT_TEST_VALUES", "")
if not VALUES:
    sys.exit("companion_test: AGENT_KIT_TEST_VALUES is not set; test/run.sh names the file of the run's values")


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
        sys.exit(f"companion_test: {name} is not set; test/run.sh makes it for each run")
    KNOWN.append(value)
    return value


HOOK_TOKEN = env_token("AGENT_KIT_HOOK_TOKEN")
CONTROL_TOKEN = env_token("AGENT_KIT_CONTROL_TOKEN")
# A token that differs from the hook token in its last character.
WRONG_TOKEN = HOOK_TOKEN[:-1] + ("1" if HOOK_TOKEN[-1] == "0" else "0")
record(WRONG_TOKEN)

# Values that must never reach the summary or the proxy's log.
EMAIL = "person@example.test"
PROMPT_MARKER = "PROMPT-MARKER-c41d"
INPUT_MARKER = "TOOL-INPUT-MARKER-9e2b"
ACCOUNT = "ACCOUNT-UUID-MARKER-55aa"

failures = []


def check(cond, name, detail=""):
    if cond:
        print(f"ok - {hide(name)}")
    else:
        print(f"not ok - {hide(name)} {hide(detail)}")
        failures.append(name)


def request(method, path, headers=None, body=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", PROXY, timeout=30)
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    c.putheader("Host", host or f"127.0.0.1:{PROXY}")
    for k, v in (headers or {}).items():
        c.putheader(k, v)
    if body is not None:
        c.putheader("Content-Length", str(len(body)))
    c.endheaders(body)
    r = c.getresponse()
    data = r.read()
    hs = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    check(not any(k.startswith("access-control-") for k in hs), f"no CORS header on {method} {path.split('?', 1)[0]}")
    return r.status, hs, data


def as_json(data):
    try:
        return json.loads(data)
    except ValueError:
        return None


def summary():
    status, _, data = request("GET", "/api/summary")
    assert status == 200, status
    return json.loads(data)


def tel_session(s, sid):
    for row in s["telemetry"]["sessions"]:
        if row["id"] == sid:
            return row
    return None


def attr(key, value):
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        # The JSON mapping of OTLP writes an int64 as a string.
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    return {"key": key, "value": {"stringValue": value}}


def event(name, session, with_event_name=True, **fields):
    """One log record of Claude Code: the standard attributes, then the
    event's own. user.email and the account ids are among the standard
    attributes when signed in."""
    attrs = [attr("session.id", session), attr("user.email", EMAIL), attr("user.account_uuid", ACCOUNT),
             attr("organization.id", ACCOUNT), attr("event.timestamp", "2026-12-09T00:00:00.000Z")]
    if with_event_name:
        attrs.append(attr("event.name", name))
    attrs += [attr(k.replace("__", "."), v) for k, v in fields.items()]
    return {"timeUnixNano": "1796800000000000000", "body": {"stringValue": f"claude_code.{name}"},
            "attributes": attrs}


def export(*records):
    return json.dumps({"resourceLogs": [{
        "resource": {"attributes": [attr("service.name", "claude-code"), attr("service.version", "2.1.340")]},
        "scopeLogs": [{"scope": {"name": "com.anthropic.claude_code.events"}, "logRecords": list(records)}]}]}).encode()


def post_logs(body, content_type="application/json", host=None, **extra):
    headers = {"content-type": content_type}
    headers.update(extra)
    return request("POST", "/otlp/v1/logs", headers, body, host=host)


def hook(payload, token=HOOK_TOKEN, host=None, **extra):
    headers = {"content-type": "application/json"}
    if token is not None:
        headers["authorization"] = f"Bearer {token}"
    headers.update(extra)
    return request("POST", "/hooks/claude-code", headers, json.dumps(payload).encode(), host=host)


def pre_tool(session, tool, tool_input, cwd="/work/app", **extra):
    payload = {"session_id": session, "transcript_path": "/work/transcripts/t.jsonl", "cwd": cwd,
               "scratchpad_dir": "/tmp/claude-1000/x/scratchpad", "permission_mode": "default",
               "hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input,
               "tool_use_id": "toolu_01TEST"}
    payload.update(extra)
    status, _, data = hook(payload)
    return status, as_json(data)


def prompt(session, cwd="/work/app"):
    status, _, data = hook({"session_id": session, "transcript_path": "/work/transcripts/t.jsonl", "cwd": cwd,
                            "permission_mode": "default", "hook_event_name": "UserPromptSubmit",
                            "prompt": f"please {PROMPT_MARKER}"})
    return status, as_json(data)


def denied(answer):
    out = (answer or {}).get("hookSpecificOutput") or {}
    return out.get("hookEventName") == "PreToolUse" and out.get("permissionDecision") == "deny" \
        and bool(out.get("permissionDecisionReason"))


reset = request("POST", "/api/reset", {"authorization": f"Bearer {CONTROL_TOKEN}"})
check(reset[0] == 200, "reset before the tests")

# --- the OTLP receiver
body = export(
    event("api_request", "s-tel-1", model="claude-test-a", input_tokens=100, output_tokens=200,
          cache_read_tokens=1000, cache_creation_tokens=300, cost_usd_micros=12000, cost_usd=0.012,
          duration_ms=2500, ttft_ms=400, request_id="req_test"),
    # cost_usd only, as an older version sends it; the event name only in the body.
    event("api_request", "s-tel-1", with_event_name=False, model="claude-test-b", input_tokens=10,
          output_tokens=20, cache_read_tokens=0, cache_creation_tokens=0, cost_usd=0.003, duration_ms=500,
          ttft_ms=800),
    event("tool_result", "s-tel-1", tool_name="Bash", success="true", duration_ms=120, tool_input=INPUT_MARKER,
          tool_parameters=json.dumps({"bash_command": INPUT_MARKER})),
    event("tool_result", "s-tel-1", tool_name="Read", success="false", duration_ms=30, error_type="Error:ENOENT"),
    event("tool_decision", "s-tel-1", tool_name="Edit", decision="reject", source="user_reject"),
    event("tool_decision", "s-tel-1", tool_name="Read", decision="accept", source="config"),
    event("user_prompt", "s-tel-1", prompt=PROMPT_MARKER, prompt_text=PROMPT_MARKER, prompt_length=20),
    event("assistant_response", "s-tel-1", response=PROMPT_MARKER),
    event("api_request", "s-tel-2", model="claude-test-a", input_tokens=5, output_tokens=5, cache_read_tokens=0,
          cache_creation_tokens=0, cost_usd_micros=100, duration_ms=100, ttft_ms=50))
status, hs, data = post_logs(body)
check(status == 200 and as_json(data) == {} and hs.get("content-type", "").startswith("application/json"),
      "OTLP: an export of logs is answered with 200 and {}", f"{status} {data!r}")

s = summary()
one = tel_session(s, "s-tel-1")
check(one is not None and one["requests"] == 2 and one["input_tokens"] == 110 and one["output_tokens"] == 220
      and one["cache_read_tokens"] == 1000 and one["cache_write_tokens"] == 300 and one["total_tokens"] == 1630,
      "OTLP: api_request counts the requests and the tokens of the session", json.dumps(one))
check(one is not None and one["cost_micros"] == 15000,
      "OTLP: the estimated cost adds cost_usd_micros and, without it, cost_usd", json.dumps(one and one["cost_micros"]))
check(one is not None and one["api_ms"] == 3000 and one["ttft_ms_sum"] == 1200 and one["ttft_n"] == 2
      and one["ttft_max"] == 800, "OTLP: the API time and the first-token times", json.dumps(one))
check(one is not None and one["models"] == {"claude-test-a": 1, "claude-test-b": 1},
      "OTLP: the models of the session, with their requests", json.dumps(one and one["models"]))
tools = {t["name"]: t for t in (one or {}).get("tools_by_name", [])}
check(tools.get("Bash", {}).get("n") == 1 and tools["Bash"]["ms"] == 120 and tools.get("Read", {}).get("fail") == 1
      and one["tools"] == 2 and one["tool_failures"] == 1,
      "OTLP: tool_result counts the tools, their time and their failures", json.dumps(tools))
check(one is not None and one["rejected"] == 1 and tools.get("Edit", {}).get("rej_user_reject") == 1
      and one["rejected_by"] == {"user_reject": 1}, "OTLP: tool_decision counts the rejected calls by source",
      json.dumps(one and one["rejected_by"]))
check(one is not None and one["prompts"] == 1, "OTLP: user_prompt counts the prompt")
day = s["telemetry"]["day"]
check(day["requests"] == 3 and day["total_tokens"] == 1640 and day["cost_micros"] == 15100 and day["prompts"] == 1,
      "OTLP: the day counts every session", json.dumps(day))

# Metrics and traces are answered and not read; other forms are refused.
status, _, data = request("POST", "/otlp/v1/metrics", {"content-type": "application/json"}, b'{"resourceMetrics":[]}')
check(status == 200 and as_json(data) == {}, "OTLP: metrics are answered with 200 and {}")
status, _, data = request("POST", "/otlp/v1/traces", {"content-type": "application/json"}, b'{"resourceSpans":[]}')
check(status == 200 and as_json(data) == {}, "OTLP: traces are answered with 200 and {}")
status, _, data = post_logs(b"\x0a\x00", "application/x-protobuf")
check(status == 415 and "http/json" in (as_json(data) or {}).get("error", ""),
      "OTLP: protobuf is refused with 415, naming the protocol to set")
status, _, _ = post_logs(body, **{"content-encoding": "gzip"})
check(status == 415, "OTLP: a compressed export is refused with 415")
status, _, _ = post_logs(b'{"resourceLogs": [')
check(status == 400, "OTLP: a body that is not JSON is refused with 400")
status, _, _ = request("GET", "/otlp/v1/logs")
check(status == 403, "OTLP: GET is refused")
status, _, _ = post_logs(body, host="attacker.example")
check(status == 421, "OTLP: another Host is refused with 421")
status, _, _ = post_logs(body, origin="http://attacker.example")
check(status == 403, "OTLP: a cross-site Origin is refused with 403")
refused = summary()["telemetry"]["refused"]
check(refused.get("refused_protobuf", {}).get("count") == 1 and refused.get("refused_compressed", {}).get("count") == 1
      and refused.get("refused_invalid", {}).get("count") == 1, "OTLP: the refused exports are counted by reason",
      json.dumps(refused))
check(tel_session(summary(), "s-tel-1")["requests"] == 2, "OTLP: refused exports count nothing")

# --- the hook endpoint: the token, Host and Origin
st, _, _ = hook({"hook_event_name": "PreToolUse"}, token=None)
check(st == 401, "hook: no token is refused with 401")
st, _, _ = hook({"hook_event_name": "PreToolUse"}, token=WRONG_TOKEN)
check(st == 401, "hook: a wrong token is refused with 401")
st, _, _ = hook({"hook_event_name": "PreToolUse"}, token=CONTROL_TOKEN)
check(st == 401, "hook: the control token is not the hook token")
st, _, _ = hook({"hook_event_name": "PreToolUse"}, host="evil.example")
check(st == 421, "hook: another Host is refused with 421")
st, _, _ = hook({"hook_event_name": "PreToolUse"}, origin="http://evil.example")
check(st == 403, "hook: a cross-site Origin is refused with 403")
st, _, _ = request("POST", "/hooks/claude-code", {"authorization": f"Bearer {HOOK_TOKEN}",
                                                   "content-type": "application/json"}, b"not json")
check(st == 400, "hook: a body that is not JSON is refused with 400")
st, _, data = hook({"session_id": "s-hook", "hook_event_name": "Stop"})
check(st == 200 and as_json(data) == {}, "hook: another event is answered with {}")

# --- the rules
cases = [
    ("Bash", {"command": "git push origin main"}, True, "push to main"),
    ("Bash", {"command": "git status && git push -f origin +HEAD:refs/heads/master"}, True, "push to master by refspec"),
    ("Bash", {"command": "git -C sub push origin feature:main"}, True, "push of another branch to main"),
    ("Bash", {"command": "git push origin feature"}, False, "push of a topic branch"),
    ("Bash", {"command": "git push -u origin claude/main-menu"}, False, "a branch whose name contains main"),
    ("Bash", {"command": "echo git push origin main-notes"}, False, "a word that only starts with main"),
    ("mcp__docs__search", {"q": INPUT_MARKER}, False, "an MCP tool of an allowed server"),
    ("mcp__tracker__read_issue", {"id": 1}, False, "an allowed MCP tool"),
    ("mcp__tracker__delete_issue", {"id": 1}, True, "an MCP tool outside the list"),
    ("mcp__other__x", {}, True, "an MCP server outside the list"),
    ("Write", {"file_path": "/work/app/src/a.rb", "content": INPUT_MARKER}, False, "a write in the project"),
    ("Edit", {"file_path": "/tmp/claude-1000/x/scratchpad/n.md", "old_string": "a", "new_string": "b"}, False,
     "an edit in the scratchpad"),
    ("Write", {"file_path": "/work/app/../other/a.rb", "content": INPUT_MARKER}, True, "a write that leaves the project with .."),
    ("Write", {"file_path": "/work/application/a.rb", "content": "x"}, True, "a sibling directory that starts with the project's name"),
    ("Read", {"file_path": "/etc/hosts"}, False, "a read outside the project"),
    ("Bash", {"command": "sleep 120"}, True, "a rule of the user's directory"),
    ("Bash", {"command": "sleep 5"}, False, "the user's rule lets a short sleep go"),
    ("RaiseTest", {}, False, "a rule that raises lets the call go on"),
]
for tool, tool_input, stop, name in cases:
    st, answer = pre_tool("s-hook", tool, tool_input)
    if stop:
        check(st == 200 and denied(answer), f"rules: {name} is stopped", json.dumps(answer))
    else:
        check(st == 200 and answer == {}, f"rules: {name} goes on", json.dumps(answer))
st, answer = pre_tool("s-hook", "Bash", {"command": "git push origin main"})
reason = ((answer or {}).get("hookSpecificOutput") or {}).get("permissionDecisionReason", "")
check("no-push-to-main" in reason, "rules: the reason names the rule", reason)
check(all(((answer or {}).get("hookSpecificOutput") or {}).get("permissionDecision") != "allow"
          for _, answer in [pre_tool("s-hook", "Bash", {"command": "ls"})]), "rules: a call that goes on is never allowed by the kit")

# Claude Code reports each rejection with its source; the kit's own stop
# comes back as source hook and is counted once, as stopped by a rule.
post_logs(export(
    event("tool_decision", "s-hook", tool_name="Bash", decision="reject", source="hook"),
    event("tool_decision", "s-hook", tool_name="Bash", decision="reject", source="user_reject"),
    event("tool_decision", "s-hook", tool_name="Read", decision="reject", source="config"),
    event("tool_decision", "s-hook", tool_name="Read", decision="reject", source="hook"),
    event("tool_decision", "s-hook", tool_name="Glob", decision="reject", source="user_abort"),
    event("tool_decision", "s-hook", tool_name="Glob", decision="reject", source="something-new")))
s = summary()["telemetry"]
hs_row = tel_session({"telemetry": s}, "s-hook")
by_tool = {t["name"]: t for t in (hs_row or {}).get("tools_by_name", [])}
bash = by_tool.get("Bash", {})
check(bash.get("denied") == 5 and bash.get("rej_hook") == 1 and bash.get("rej_other_hook") == 0
      and bash.get("rej_user_reject") == 1 and "rej" not in bash,
      "decisions: a call that a rule stopped counts once, not again as a rejection by a hook", json.dumps(bash))
read = by_tool.get("Read", {})
check(read.get("rej_config") == 1 and read.get("rej_other_hook") == 1 and read.get("denied") == 0,
      "decisions: a rejection by another hook and by a setting are named apart", json.dumps(read))
glob = by_tool.get("Glob", {})
check(glob.get("rej_user_abort") == 1 and glob.get("rej_other") == 1,
      "decisions: a dismissed prompt and an unknown source are named apart", json.dumps(glob))
check((hs_row or {}).get("rejected_by") == {"hook": 2, "user_reject": 1, "config": 1, "user_abort": 1, "other": 1},
      "decisions: the session counts its rejections by documented source", json.dumps((hs_row or {}).get("rejected_by")))
check(hs_row is not None and hs_row["project"] == "/work/app" and hs_row["denied"] == 9,
      "hooks: the session has its project from cwd and its stopped calls", json.dumps(hs_row))
stopped = s["stopped_calls"]
check(len(stopped) == 9 and stopped[0]["rule"] == "no-push-to-main" and stopped[0]["tool"] == "Bash"
      and stopped[0]["session"] == "s-hook" and {x["rule"] for x in stopped} >= {
          "mcp-allow-list", "no-write-outside-project", "test-no-long-sleep"},
      "hooks: the recent stopped calls, newest first, with rule and reason", json.dumps(stopped[:2]))
rules = {r["name"]: r for r in s["rules"]}
check(rules.get("no-push-to-main", {}).get("in_force") and rules.get("test-no-long-sleep", {}).get("source") == "user"
      and rules["test-no-long-sleep"]["in_force"] and "test-broken" not in rules,
      "rules: the listing names the rules in force and where they come from", json.dumps(s["rules"]))
check(any("20-broken.rb" in e for e in s["rule_load_errors"]), "rules: a file that does not load is reported",
      json.dumps(s["rule_load_errors"]))

# --- the thresholds of the day: a warning at 5000 tokens, a stop at 0.5 USD
st, answer = prompt("s-prompt-1")
check(st == 200 and answer == {}, "prompts: below the thresholds, the prompt goes on", json.dumps(answer))
post_logs(export(event("api_request", "s-tel-3", model="claude-test-a", input_tokens=4000, output_tokens=0,
                       cache_read_tokens=0, cache_creation_tokens=0, cost_usd_micros=1000, duration_ms=1, ttft_ms=1)))
st, answer = prompt("s-prompt-1")
check(st == 200 and "warning threshold" in (answer or {}).get("systemMessage", "") and "decision" not in (answer or {}),
      "prompts: at the warning threshold, the user gets a warning and the prompt goes on", json.dumps(answer))
st, answer = prompt("s-prompt-1")
check(st == 200 and answer == {}, "prompts: the warning is shown once per session and day", json.dumps(answer))
st, answer = prompt("s-prompt-2")
check(st == 200 and "systemMessage" in (answer or {}), "prompts: another session gets the warning too")
post_logs(export(event("api_request", "s-tel-3", model="claude-test-a", input_tokens=1, output_tokens=0,
                       cache_read_tokens=0, cache_creation_tokens=0, cost_usd=0.49, duration_ms=1)))
st, answer = prompt("s-prompt-1")
check(st == 200 and (answer or {}).get("decision") == "block" and "stop threshold" in (answer or {}).get("reason", ""),
      "prompts: at the stop threshold, the prompt is stopped with a reason", json.dumps(answer))
day = summary()["telemetry"]["day"]
check(day["warned"] == 2 and day["prompts_stopped"] == 1, "prompts: the day counts the warnings and the stops",
      json.dumps(day))
check(summary()["telemetry"]["thresholds"] == {"warn_tokens": 5000, "stop_tokens": None, "warn_cost_micros": None,
                                                "stop_cost_micros": 500000}, "prompts: the summary gives the thresholds")

# --- bin/agent-kit-hook, as Claude Code runs it
HOOK = os.path.join(ROOT, "bin", "agent-kit-hook")
with tempfile.TemporaryDirectory() as data_dir:
    def run_hook(payload, data=data_dir):
        env = dict(os.environ)
        if data is None:
            env.pop("CLAUDE_PLUGIN_DATA", None)
        else:
            env["CLAUDE_PLUGIN_DATA"] = data
        p = subprocess.run([HOOK, "claude-code"], input=json.dumps(payload).encode(), capture_output=True, env=env,
                           timeout=20)
        return p.returncode, p.stdout.decode(), p.stderr.decode()

    push = {"session_id": "s-cmd", "cwd": "/work/app", "hook_event_name": "PreToolUse", "tool_name": "Bash",
            "tool_input": {"command": "git push origin main"}}
    code, out, err = run_hook(push)
    check(code == 0 and out == "" and err == "", "hook command: without hook.curl it does nothing")
    with open(os.path.join(data_dir, "hook.curl"), "w") as f:
        f.write(f'url = "http://127.0.0.1:{PROXY}/hooks/claude-code"\nheader = "Authorization: Bearer {HOOK_TOKEN}"\n')
    code, out, err = run_hook(push)
    check(code == 0 and denied(as_json(out)), "hook command: prints the deny of the endpoint", f"{code} {out!r} {err!r}")
    code, out, _ = run_hook(dict(push, tool_input={"command": "ls"}))
    check(code == 0 and as_json(out) == {}, "hook command: prints {} for a call that goes on", repr(out))
    with open(os.path.join(data_dir, "hook.curl"), "w") as f:
        f.write('url = "http://127.0.0.1:9/hooks/claude-code"\nheader = "Authorization: Bearer x"\n')
    code, out, err = run_hook(push)
    check(code == 0 and out == "", "hook command: when the proxy does not answer, the call goes on (fail open)",
          f"{code} {out!r}")
    open(os.path.join(data_dir, "hook-block-on-failure"), "w").close()
    code, out, err = run_hook(push)
    check(code == 2 and "did not answer" in err, "hook command: with hook-block-on-failure, it exits 2 to block",
          f"{code} {err!r}")

# --- the dashboard names the estimate as such
st, _, page = request("GET", "/")
st2, _, script = request("GET", "/dashboard/app.js")
check(st == 200 and b"Reported by Claude Code" in page and b"Est. cost (list price)" in page,
      "dashboard: the section of this track, with the estimated cost named in its headers")
check(st2 == 200 and b"it is not a bill" in script, "dashboard: the note says that the estimated cost is not a bill")
check(b"refused at a prompt or by a setting" not in script and b"refused by another hook" in script
      and b"stopped by a rule of the kit" in script, "dashboard: each rejection is named by its source")

# --- nothing private is kept or shown
s = summary()
text = json.dumps(s)
log = subprocess.run(LOG_COMMAND, shell=True, capture_output=True, timeout=60).stdout.decode(errors="replace")
for marker, what in [(EMAIL, "user.email"), (ACCOUNT, "the account ids"), (PROMPT_MARKER, "the prompt"),
                     (INPUT_MARKER, "the tool input"), (HOOK_TOKEN, "the hook token")]:
    check(marker not in text, f"privacy: the summary has no {what}")
    check(marker not in log, f"privacy: the proxy's log has no {what}")

# --- reset
reset = request("POST", "/api/reset", {"authorization": f"Bearer {CONTROL_TOKEN}"})
s = summary()["telemetry"]
check(reset[0] == 200 and s["sessions"] == [] and s["stopped_calls"] == [] and s["day"]["total_tokens"] == 0,
      "reset: clears the records of the subscription track", json.dumps(s["day"]))
st, answer = prompt("s-prompt-1")
check(answer == {}, "reset: the day's thresholds start again")

print(f"companion_test: {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
