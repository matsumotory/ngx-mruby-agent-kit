"""Tests of the subscription track: the OTLP receiver, the hook endpoints,
the rules, the thresholds of the day and of the plan usage (test/run.sh
starts the proxy).

    python3 -I test/companion_test.py PROXY_PORT LOG_COMMAND

The proxy runs with the settings that test/run.sh exports: the control
and hook tokens that it makes for the run, every built-in rule in force,
AGENT_KIT_MCP_ALLOW=docs,tracker__read_issue,plugin_p_db,claude_ai_Docs_Team,
a warning at 5000 tokens of the day and a stop at an estimated 0.5 USD, a
warning at 70% and a stop at 90% of the plan usage, and the user rules of
test/rules/. The events and
hook inputs of Claude Code follow the examples and field lists of its
documentation (monitoring-usage, hooks and statusline, read on
2026-12-09); those of Codex follow the source of openai/codex at commit
3130843 (codex-rs/otel/src/events/shared.rs, session_telemetry.rs and
tool_result.rs, and the hook schemas in codex-rs/hooks/schema/generated/).
No agent and no provider is involved.
"""
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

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
OUTPUT_MARKER = "TOOL-OUTPUT-MARKER-7c3f"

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
                                                "stop_cost_micros": 500000, "plan_warn_percent": 70,
                                                "plan_stop_percent": 90}, "prompts: the summary gives the thresholds")


# --- Codex: its telemetry, its hooks and its thresholds
def codex_event(name, conversation, **fields):
    """One log record of Codex: the fields of log_event! in
    codex-rs/otel/src/events/shared.rs (user.email and user.account_id
    among them), then the event's own. Display fields are strings."""
    attrs = [attr("event.name", f"codex.{name}"), attr("event.timestamp", "2026-12-09T00:00:00.000Z"),
             attr("conversation.id", conversation), attr("app.version", "0.180.0"), attr("auth_mode", "chatgpt"),
             attr("originator", "codex_cli_rs"), attr("user.account_id", ACCOUNT), attr("user.email", EMAIL),
             attr("terminal.type", "test"), attr("model", "gpt-test"), attr("slug", "gpt-test")]
    attrs += [attr(k.replace("__", "."), v) for k, v in fields.items()]
    return {"timeUnixNano": "1796800000000000000", "attributes": attrs}


def codex_export(*records):
    return json.dumps({"resourceLogs": [{
        "resource": {"attributes": [attr("service.name", "codex_cli_rs")]},
        "scopeLogs": [{"scope": {"name": "codex_otel"}, "logRecords": list(records)}]}]}).encode()


CX = "019b0000-0000-7000-8000-00000000c0de"
status, _, data = post_logs(codex_export(
    codex_event("conversation_starts", CX, provider_name="openai"),
    codex_event("user_prompt", CX, prompt_length="12", prompt=PROMPT_MARKER),
    codex_event("api_request", CX, duration_ms="1500", http__response__status_code=200, attempt=1, endpoint="/responses"),
    codex_event("api_request", CX, duration_ms="300", http__response__status_code=429, attempt=1),
    codex_event("websocket_request", CX, duration_ms="700", success="true", auth__connection_reused=True),
    codex_event("websocket_request", CX, duration_ms="50", success="false", error__message="connection reset"),
    codex_event("sse_event", CX, event__kind="response.created", duration_ms="10"),
    codex_event("sse_event", CX, event__kind="response.completed", input_token_count="3000",
                output_token_count="500", cached_token_count=1000, cache_write_token_count=200,
                reasoning_token_count=120, tool_token_count="3500", ttft_ms=640),
    codex_event("sse_event", CX, event__kind="response.completed", error__message="stream closed"),
    codex_event("tool_result", CX, tool_result_seq=1, tool_name="exec_command", tool_namespace="functions",
                call_id="call_1", duration_ms="90", success="true", output_truncated=False,
                arguments=json.dumps({"cmd": INPUT_MARKER}), output=OUTPUT_MARKER),
    codex_event("tool_result", CX, tool_name="apply_patch", duration_ms="15", success="false",
                arguments=INPUT_MARKER, output=OUTPUT_MARKER),
    codex_event("turn_cost", CX, turn__id="turn-1", usage__estimated_usd="0.0123456", turn__interrupted=False),
    codex_event("turn_cost", CX, turn__id="turn-2", usage__estimated_usd="not-a-number"),
    codex_event("sse_event", "", event__kind="response.completed", input_token_count="7", output_token_count="3",
                cached_token_count=0, cache_write_token_count=0, reasoning_token_count=0)))
check(status == 200, "codex: an export of Codex's logs is answered with 200")
s = summary()["telemetry"]
cx = tel_session({"telemetry": s}, CX)
check(cx is not None and cx["agent"] == "codex", "codex: the conversation is a session of the agent codex", json.dumps(cx))
check(cx is not None and cx["input_tokens"] == 1800 and cx["cache_read_tokens"] == 1000 and cx["cache_write_tokens"] == 200
      and cx["output_tokens"] == 500 and cx["reasoning_tokens"] == 120 and cx["total_tokens"] == 3500
      and cx["responses"] == 1,
      "codex: response.completed counts the uncached input apart from the cached and cache-write tokens",
      json.dumps(cx))
check(cx is not None and cx["requests"] == 4 and cx["api_errors"] == 2,
      "codex: api_request (HTTP) and websocket_request (the Responses WebSocket) count the requests and the "
      "failures (a status that is not 2xx, success false)", json.dumps(cx))
check(cx is not None and cx["api_ms"] == 1800 and cx["api_timed"] == 2,
      "codex: the API time adds the duration of api_request and not that of websocket_request, which is the time "
      "to send the request (WebsocketTelemetry::on_ws_request)", json.dumps(cx))
check(cx is not None and cx["ttft_n"] == 1 and cx["ttft_ms_sum"] == 640 and cx["models"] == {"gpt-test": 1},
      "codex: the first-token time and the model of the completed response", json.dumps(cx))
check(cx is not None and cx["cost_micros"] == 12346 and cx["cost_turns"] == 1,
      "codex: turn_cost adds the estimated cost of a turn, rounded to millionths, and skips a value that is not a number",
      json.dumps(cx))
ctools = {t["name"]: t for t in (cx or {}).get("tools_by_name", [])}
check(ctools.get("exec_command", {}).get("n") == 1 and ctools["exec_command"]["ms"] == 90
      and ctools.get("apply_patch", {}).get("fail") == 1 and cx["prompts"] == 1,
      "codex: tool_result counts the tools, their time and their failures, and user_prompt the prompt",
      json.dumps(ctools))
check(tel_session({"telemetry": s}, "codex-without-session") is not None,
      "codex: a record without conversation.id counts under codex-without-session")
cday = s["codex_day"]
check(cday["requests"] == 4 and cday["api_errors"] == 2 and cday["total_tokens"] == 3510 and cday["cost_micros"] == 12346 and cday["prompts"] == 1,
      "codex: Codex's day counts apart from Claude Code's", json.dumps(cday))

def codex_hook(payload, token=HOOK_TOKEN):
    headers = {"content-type": "application/json", "authorization": f"Bearer {token}"}
    st, _, data = request("POST", "/hooks/codex", headers, json.dumps(payload).encode())
    return st, as_json(data)

CXBASE = {"session_id": CX, "transcript_path": None, "cwd": "/work/cx", "model": "gpt-test",
          "permission_mode": "default", "turn_id": "turn-3"}
st, answer = codex_hook(dict(CXBASE, hook_event_name="PreToolUse", tool_name="Bash", tool_use_id="call_9",
                             tool_input={"command": "git push origin HEAD:main"}))
check(st == 200 and denied(answer), "codex hook: the rules stop a push to main of Codex's Bash", json.dumps(answer))
st, answer = codex_hook(dict(CXBASE, hook_event_name="PreToolUse", tool_name="Bash", tool_use_id="call_10",
                             tool_input={"command": "ls"}))
check(st == 200 and answer == {}, "codex hook: a call that goes on gets {}", json.dumps(answer))
st, _ = codex_hook(dict(CXBASE, hook_event_name="PreToolUse"), token=WRONG_TOKEN)
check(st == 401, "codex hook: a wrong token is refused with 401")
st, answer = codex_hook(dict(CXBASE, hook_event_name="UserPromptSubmit", prompt=PROMPT_MARKER))
check(st == 200 and answer == {}, "codex hook: Codex's prompt goes on below its own day's thresholds, whatever Claude Code's day is",
      json.dumps(answer))
post_logs(codex_export(codex_event("sse_event", CX, event__kind="response.completed", input_token_count="2000",
                                   output_token_count="1", cached_token_count=0, cache_write_token_count=0,
                                   reasoning_token_count=0, ttft_ms=500)))
st, answer = codex_hook(dict(CXBASE, hook_event_name="UserPromptSubmit", prompt=PROMPT_MARKER))
check(st == 200 and "reported by Codex" in (answer or {}).get("systemMessage", ""),
      "codex hook: at the warning threshold of Codex's day, the warning names Codex", json.dumps(answer))
s = summary()["telemetry"]
cx = tel_session({"telemetry": s}, CX)
check(cx is not None and cx["project"] == "/work/cx" and cx["denied"] == 1 and cx["agent"] == "codex",
      "codex hook: the session has its project and its stopped call", json.dumps(cx))
check(any(c.get("agent") == "codex" and c["session"] == CX for c in s["stopped_calls"]),
      "codex hook: the stopped call names the agent", json.dumps(s["stopped_calls"][:1]))
check(s["codex_day"]["warned"] == 1 and s["codex_day"]["denied"] == 1, "codex hook: Codex's day counts its warning and stop",
      json.dumps(s["codex_day"]))

# --- Codex: one run of `codex exec` over the Responses WebSocket, in the
# order and with the attributes that Codex sent (the startup warm-up, the
# turn's request, and the request of the model list).
def codex_bare_event(name, **fields):
    """A record that Codex logs outside a conversation: the request of the
    model list (codex-rs/model-provider/src/models_endpoint.rs) has the
    event's own attributes only, with no conversation.id and no model."""
    attrs = [attr("event.name", f"codex.{name}")] + [attr(k.replace("__", "."), v) for k, v in fields.items()]
    return {"timeUnixNano": "1796800000000000000", "attributes": attrs}


CX2 = "019b0000-0000-7000-8000-00000000c0d2"
before = summary()["telemetry"]
nosession = tel_session({"telemetry": before}, "codex-without-session")
status, _, _ = post_logs(codex_export(
    codex_event("conversation_starts", CX2, provider_name="OpenAI"),
    *[codex_event("startup_phase", CX2, startup__phase="p", duration_ms=str(ms)) for ms in (54, 1, 58, 128)],
    codex_event("websocket_connect", CX2, duration_ms="508", success="true", endpoint="/responses"),
    codex_event("startup_phase", CX2, startup__phase="p", duration_ms="0"),
    codex_event("websocket_request", CX2, duration_ms="0", success="true", auth__connection_reused=False),
    codex_event("sse_event", CX2, event__kind="response.completed", input_token_count="11182", output_token_count="0",
                cached_token_count=0, cache_write_token_count=0, reasoning_token_count=0, tool_token_count="11182"),
    *[codex_event("startup_phase", CX2, startup__phase="p", duration_ms=str(ms)) for ms in (268, 778, 707)],
    codex_event("user_prompt", CX2, prompt_length="12", prompt=PROMPT_MARKER),
    codex_event("websocket_request", CX2, duration_ms="1", success="true", auth__connection_reused=True),
    codex_event("turn_ttft", CX2, duration_ms="1737"),
    codex_event("sse_event", CX2, event__kind="response.completed", input_token_count="21097", output_token_count="7",
                cached_token_count=0, cache_write_token_count=0, reasoning_token_count=0, tool_token_count="21104",
                ttft_ms=917),
    codex_bare_event("api_request", duration_ms="1995", http__response__status_code=200, success=True, attempt="0",
                     endpoint="/models", auth__header_attached=True, auth__header_name="authorization")))
after = summary()["telemetry"]
cx2 = tel_session({"telemetry": after}, CX2)
check(status == 200 and cx2 is not None and cx2["responses"] == 1 and cx2["total_tokens"] == 21104
      and cx2["input_tokens"] == 21097 and cx2["output_tokens"] == 7,
      "codex run: the tokens are those of the turn's response (21104, as Codex counts them), without the "
      "startup warm-up (generate=false, no ttft_ms, no output)", json.dumps(cx2))
check(cx2 is not None and cx2["requests"] == 1 and cx2["warmups"] == 1 and cx2["warmup_input_tokens"] == 11182,
      "codex run: the warm-up's request and input tokens are counted apart, not as a model request", json.dumps(cx2))
check(cx2 is not None and cx2["api_ms"] == 0 and cx2["api_timed"] == 0 and cx2["ttft_n"] == 1 and cx2["ttft_ms_sum"] == 917,
      "codex run: over the WebSocket, no API time is reported (websocket_request is the time to send); the first "
      "token time is", json.dumps(cx2))
nosession_after = tel_session({"telemetry": after}, "codex-without-session")
check(nosession_after is not None and nosession is not None and nosession_after["requests"] == nosession["requests"]
      and nosession_after["api_ms"] == nosession["api_ms"],
      "codex run: the request of the model list is not a model request of any session", json.dumps(nosession_after))
check(after["codex_day"]["requests"] == before["codex_day"]["requests"] + 1
      and after["codex_day"]["total_tokens"] == before["codex_day"]["total_tokens"] + 21104
      and after["codex_day"]["model_list_requests"] == before["codex_day"].get("model_list_requests", 0) + 1,
      "codex run: Codex's day counts the one model request and its tokens, and the request of the model list apart",
      json.dumps(after["codex_day"]))

# --- Codex: a response without ttft_ms and without output is a warm-up
# only in a session that sent a request over the WebSocket, and a warm-up
# takes its request off the day only when it took it off the session.
def completed(conversation, **more):
    return codex_event("sse_event", conversation, event__kind="response.completed", input_token_count="400",
                       output_token_count="0", cached_token_count=0, cache_write_token_count=0,
                       reasoning_token_count=0, **more)


CX3, CX4, CX5, CX6 = (f"019b0000-0000-7000-8000-00000000c0e{i}" for i in range(4))
before = summary()["telemetry"]
post_logs(codex_export(
    # An HTTP session of a provider whose stream has no output item: a
    # response, not a warm-up.
    codex_event("api_request", CX3, duration_ms="800", http__response__status_code=200, endpoint="/responses"),
    completed(CX3),
    # A session without a request: a response, and no count goes down.
    completed(CX4),
    # A response with a first token and no output token: a response.
    codex_event("websocket_request", CX5, duration_ms="0", success="true"),
    completed(CX5, ttft_ms=300),
    # A warm-up, then a second one whose request was not counted: the
    # second takes nothing off the session or the day.
    codex_event("websocket_request", CX6, duration_ms="0", success="true"),
    completed(CX6),
    completed(CX6)))
after = summary()["telemetry"]
rows = {c: tel_session({"telemetry": after}, c) or {} for c in (CX3, CX4, CX5, CX6)}
check(rows[CX3].get("requests") == 1 and rows[CX3].get("responses") == 1 and rows[CX3].get("warmups") == 0
      and rows[CX3].get("input_tokens") == 400,
      "codex: over HTTP, a response without ttft_ms and without output is a response, not a warm-up", json.dumps(rows[CX3]))
check(rows[CX4].get("requests") == 0 and rows[CX4].get("responses") == 1 and rows[CX4].get("warmups") == 0,
      "codex: in a session that sent no request, such a response is a response", json.dumps(rows[CX4]))
check(rows[CX5].get("requests") == 1 and rows[CX5].get("responses") == 1 and rows[CX5].get("warmups") == 0,
      "codex: a response with a first-token time and no output token is a response", json.dumps(rows[CX5]))
check(rows[CX6].get("requests") == 0 and rows[CX6].get("warmups") == 2 and rows[CX6].get("responses") == 0,
      "codex: two warm-ups after one WebSocket request take one request off the session", json.dumps(rows[CX6]))
check(after["codex_day"]["requests"] == before["codex_day"]["requests"] + 2,
      "codex: the day counts the requests of the HTTP session and of the response with a first token, and loses "
      "only the one request that a warm-up took off its session",
      f'{before["codex_day"]["requests"]} -> {after["codex_day"]["requests"]}')

HOOK = os.path.join(ROOT, "bin", "agent-kit-hook")
with tempfile.TemporaryDirectory() as state:
    def run_codex_hook(payload):
        env = dict(os.environ)
        env["AGENT_KIT_STATE_DIR"] = state
        env["CLAUDE_PLUGIN_DATA"] = os.path.join(state, "not-this-one")
        p = subprocess.run([HOOK, "codex"], input=json.dumps(payload).encode(), capture_output=True, env=env, timeout=20)
        return p.returncode, p.stdout.decode(), p.stderr.decode()

    push = dict(CXBASE, hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": "git push origin main"})
    code, out, _ = run_codex_hook(push)
    check(code == 0 and out == "", "codex hook command: without the state directory's hook.curl it does nothing")
    os.makedirs(os.path.join(state, "codex"))
    with open(os.path.join(state, "codex", "hook.curl"), "w") as f:
        f.write(f'url = "http://127.0.0.1:{PROXY}/hooks/codex"\nheader = "Authorization: Bearer {HOOK_TOKEN}"\n')
    code, out, err = run_codex_hook(push)
    check(code == 0 and denied(as_json(out)), "codex hook command: prints the deny of /hooks/codex", f"{code} {out!r} {err!r}")
    # Codex's day is over its warning threshold here, and a session sees the
    # warning once.
    code, out, err = run_codex_hook(dict(CXBASE, session_id="019b0000-0000-7000-8000-00000000c0f0",
                                         hook_event_name="UserPromptSubmit", prompt=PROMPT_MARKER))
    check(code == 0 and "reported by Codex" in (as_json(out) or {}).get("systemMessage", ""),
          "codex hook command: prints the warning of a threshold", f"{code} {out!r} {err!r}")
    with open(os.path.join(state, "codex", "hook.curl"), "w") as f:
        f.write('url = "http://127.0.0.1:9/hooks/codex"\nheader = "Authorization: Bearer x"\n')
    open(os.path.join(state, "codex", "hook-block-on-failure"), "w").close()
    code, out, err = run_codex_hook(push)
    check(code == 2 and "did not answer" in err, "codex hook command: with hook-block-on-failure, it exits 2 with the reason",
          f"{code} {err!r}")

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
    # Every form of answer that the endpoint gives passes the command: a
    # deny whose reason JSON escapes, a stop of a prompt and a warning.
    code, out, _ = run_hook(dict(push, tool_input={"command": "reason-test"}))
    reason = ((as_json(out) or {}).get("hookSpecificOutput") or {}).get("permissionDecisionReason", "")
    check(code == 0 and reason == 'a "quoted" word, a \\ backslash, a / slash,\na line break, a tab\t, \x1b, \x7f and 日本語',
          "hook command: prints a reason with characters that JSON escapes", repr(out))
    code, out, _ = run_hook({"session_id": "s-prompt-1", "cwd": "/work/app", "hook_event_name": "UserPromptSubmit",
                             "prompt": PROMPT_MARKER})
    check(code == 0 and (as_json(out) or {}).get("decision") == "block" and "stop threshold" in as_json(out)["reason"],
          "hook command: prints the stop of a prompt", repr(out))
    with open(os.path.join(data_dir, "hook.curl"), "w") as f:
        f.write('url = "http://127.0.0.1:9/hooks/claude-code"\nheader = "Authorization: Bearer x"\n')
    code, out, err = run_hook(push)
    check(code == 0 and out == "", "hook command: when the proxy does not answer, the call goes on (fail open)",
          f"{code} {out!r}")
    open(os.path.join(data_dir, "hook-block-on-failure"), "w").close()
    code, out, err = run_hook(push)
    check(code == 2 and "did not answer" in err, "hook command: with hook-block-on-failure, it exits 2 to block",
          f"{code} {err!r}")

# --- the rule no-push-to-main: the forms in which a shell command names main
# as the branch to write, and commands that name it for something else.
push_forms = [
    ("Bash", "git push \\\n  origin main", True, "a line that goes on after a backslash"),
    ("Bash", "git push origin \\\n  main", True, "the branch on the next line"),
    ("Bash", "(git push origin main)", True, "a subshell"),
    ("Bash", "(cd sub && git push origin main)", True, "the end of a subshell"),
    ("Bash", "{ git push origin main; }", True, "a group"),
    ("Bash", "echo $(git push origin main)", True, "a command substitution"),
    ("Bash", "echo `git push origin main`", True, "a command substitution with backquotes"),
    ("Bash", "/usr/bin/git push origin main", True, "git by its path"),
    ("Bash", "'/opt/my tools/git' push origin main", True, "git by a path in quotes"),
    ("Bash", "\\git push origin main", True, "git without an alias"),
    ("Bash", "git push origin HEAD:heads/main", True, "heads/main"),
    ("Bash", "git push origin 'HEAD':\"main\"", True, "quotes inside the refspec"),
    ("Bash", "git push origin main&", True, "a command in the background"),
    ("Bash", "git push origin main & wait", True, "a command in the background, before another"),
    ("Bash", "git push origin main 2>&1 | tail -1", True, "a redirection after the branch"),
    ("Bash", "git push 2>&1 origin main", True, "a redirection before the branch"),
    ("Bash", "git push origin main>push.log", True, "a redirection without a space"),
    ("Bash", "git push origin main &>push.log", True, "a redirection of both outputs"),
    ("Bash", "git push -o ci.skip origin main", True, "an option with a value"),
    ("Bash", "bash -c 'git push origin main'", True, "a command for another shell"),
    ("Bash", "ssh host \"bash -c 'git push origin main'\"", True, "a command for a shell in another"),
    ("Bash", "if true; then git push origin main; fi", True, "a condition"),
    ("Bash", "true;\n" * 140000 + "git push origin main", True, "the end of a long command"),
    ("PowerShell", "git push origin main", True, "PowerShell"),
    ("PowerShell", "git.exe push origin main", True, "git.exe"),
    ("PowerShell", "& 'C:\\Program Files\\Git\\cmd\\git.exe' push origin main", True, "git.exe by its path"),
    ("PowerShell", "git push `\n  origin main", True, "a line that goes on after a backquote"),
    ("PowerShell", "if ($ok) {git push origin main}", True, "a block"),
    ("Monitor", "git push origin main", True, "a command that Monitor runs"),
    # A substitution, a quoted value or brackets may stand among the words of
    # the push: they are a part of it, whatever characters they hold.
    ("Bash", "git push origin $(git rev-parse HEAD):main", True, "a substitution as the source of the refspec"),
    ("Bash", "git push origin \"$(git rev-parse HEAD):refs/heads/main\"", True, "a substitution in a quoted refspec"),
    ("Bash", "git push origin `git rev-parse HEAD`:main", True, "a substitution with backquotes as the source"),
    ("Bash", "git push origin $(git branch --show-current):main", True, "a substitution that ends with an option"),
    ("Bash", "git push origin \"$(git branch --show-current)\":main", True, "the same in quotes"),
    ("Bash", "git push origin $(git -C $(pwd) rev-parse HEAD):main", True, "a substitution in another"),
    ("Bash", "git -C \"$(git rev-parse --show-toplevel)\" push origin main", True, "a substitution before the push"),
    ("Bash", "git push \"$(git remote)\" main", True, "a substitution as the remote"),
    ("Bash", "git push \"$(git remote | head -1)\" main", True, "a substitution of two commands as the remote"),
    ("Bash", "git push --force-with-lease=\"main:$(git rev-parse origin/main)\" origin main", True, "a substitution in an option"),
    ("Bash", "git push origin topic $(true) main", True, "a substitution between two branches"),
    ("Bash", "(cd sub; git push origin $(git rev-parse HEAD):main)", True, "a substitution in a subshell"),
    ("Bash", "bash -c 'cd sub; git push origin $(git rev-parse HEAD):main'", True, "a substitution in a command for another shell"),
    ("Bash", "git push origin <(true) main", True, "a process substitution"),
    ("Bash", "git -C \"/work/My Project (copy)\" push origin main", True, "a directory with brackets in its name"),
    ("Bash", "git -C '/work/a(b' push origin main", True, "a directory with one bracket in its name"),
    ("Bash", "git -c user.name=\"A Bot (ci)\" push origin main", True, "a setting with brackets"),
    ("Bash", "git push \"https://example.test/a.git?x=1&y=2\" main", True, "a URL with & in quotes"),
    ("Bash", "git push -o \"note=a;b\" origin main", True, "an option with a semicolon in quotes"),
    ("Bash", "git push \"https://example.test/a.git?x=1&y=2\" $(git rev-parse HEAD):main", True, "a URL in quotes and a substitution"),
    ("PowerShell", "git push origin \"$(git rev-parse HEAD):main\"", True, "a substitution in a refspec of PowerShell"),
    ("PowerShell", "git -C $(Get-Location) push origin main", True, "a substitution of PowerShell before the push"),
    ("PowerShell", "git -C (Get-Location).Path push origin main", True, "an expression of PowerShell before the push"),
    ("PowerShell", "git push `\n  origin $(git rev-parse HEAD):main", True, "a substitution on a line that goes on after a backquote"),
    ("Bash", "git push origin $(git rev-parse main):topic", False, "main in the substitution of a source"),
    ("Bash", "git push origin $(git merge-base main HEAD):refs/heads/topic", False, "main among the words of a substitution"),
    ("Bash", "git push -u origin \"$(git branch --show-current)\" && git checkout main", False, "main after a push with a substitution"),
    ("Bash", "bash -c 'git push origin topic; git checkout main'", False, "main in a later command for another shell"),
    ("Bash", "# don't wait\ngit push origin topic\n# it's behind main", False, "main in a comment on another line"),
    # What a command writes into a file may be long.
    ("Bash", "cat > a.txt <<'X'\n" + "f(x) && push(y);\n" * 30000 + "X\ngit push origin topic", False,
     "a push of a topic branch after a long file"),
    ("Bash", "cat > a.txt <<'X'\n" + "f(x) && push(y);\n" * 30000 + "X\ngit push origin main", True, "a push after a long file"),
    ("Bash", "git push origin topic # " + "''" * 20000 + " main", True, "a line with more quotes than the rule reads"),
    ("Bash", "git push origin topic; git log main", False, "main in a later command"),
    ("Bash", "git push origin topic & git log main", False, "main in a command after one in the background"),
    ("Bash", "(git push origin topic) && git checkout main", False, "main after a subshell"),
    ("Bash", "git push origin topic \\\n  && git checkout main", False, "main after a line that goes on"),
    ("Bash", "git push origin topic > main", False, "main as the file of a redirection"),
    ("Bash", "git push origin topic >main 2>&1", False, "main as the file of a redirection without a space"),
    ("Bash", "git push origin main2>push.log", False, "a branch whose name starts with main, before a redirection"),
    ("Bash", "git push origin 'HEAD@{1}:topic'", False, "a refspec with braces"),
    ("Bash", "git pull origin main", False, "git pull"),
    # README.md names these among what the rule does not see.
    ("Bash", "git push", False, "git push without a branch"),
    ("Bash", "B=main; git push origin $B", False, "a branch in a variable"),
    ("Bash", "git push --all origin", False, "every branch"),
    ("Bash", "git push origin {main,topic}", False, "a list of branches in braces"),
]
for tool, command, stop, name in push_forms:
    st, answer = pre_tool("s-push", tool, {"command": command})
    check(st == 200 and (denied(answer) if stop else answer == {}),
          f"no-push-to-main: {name} {'is stopped' if stop else 'goes on'}", f"{st} {json.dumps(answer)}")
for command, stop, name in (("git push `\n  origin main", True, "a line that goes on after a backquote, in the Bash of Codex on Windows"),
                            ("x=`git remote`\ngit push origin main", True, "a push after a line that ends with a backquote"),
                            ("x=`git remote`\ngit push origin topic", False, "a push of a topic branch after such a line")):
    st, answer = codex_hook({"session_id": "s-push-codex", "cwd": "/work/cx", "hook_event_name": "PreToolUse",
                             "tool_name": "Bash", "tool_use_id": "call_12", "tool_input": {"command": command}})
    check(st == 200 and (denied(answer) if stop else answer == {}),
          f"no-push-to-main: {name} {'is stopped' if stop else 'goes on'}", f"{st} {json.dumps(answer)}")
st, answer = pre_tool("s-push", "Monitor", {"url": "wss://example.test/", "description": "watch"})
check(st == 200 and answer == {}, "no-push-to-main: a Monitor call without a command goes on", json.dumps(answer))

# --- the rule mcp-allow-list, with docs, tracker__read_issue, plugin_p_db
# and claude_ai_Docs_Team in the list.
# Claude Code 2.1.274 and later name the server of a tool in mcp_server.
mcp_cases = [
    ("mcp__docs__search", {"name": "docs", "source": "user"}, False, "a tool of the server docs"),
    ("mcp__docs__get__page", {"name": "docs", "source": "user"}, False, "a tool of the server docs whose name has __"),
    ("mcp__docs__extra__run", {"name": "docs__extra", "source": "project"}, True, "a tool of another server whose name starts with docs__"),
    ("mcp__docs__run", {"name": "other", "source": "project"}, True, "a tool whose server has another name than its prefix"),
    ("mcp__tracker__read_issue", {"name": "tracker", "source": "user"}, False, "a tool in the list"),
    ("mcp__tracker__read_issue__all", {"name": "tracker", "source": "user"}, True, "a tool whose name starts with one in the list"),
    # The server db of the plugin p: its name in the tool's name has "_" for
    # each other character (Claude Code's MCP page).
    ("mcp__plugin_p_db__query", {"name": "plugin:p:db", "source": "plugin"}, False, "a tool of a plugin's server"),
    # A name with several other characters together: the pages of Claude Code
    # say "_" for each. The list has one "_", and allows the server whether
    # its tools have one or several there.
    ("mcp__claude_ai_Docs_Team__search", {"name": "claude.ai Docs (Team)", "source": "claudeai"}, False,
     "a tool of a connector whose name has a space and a bracket"),
    ("mcp__claude_ai_Docs__Team___search", {"name": "claude.ai Docs (Team)", "source": "claudeai"}, False,
     "the same tool with _ for each of them"),
    ("mcp__claude_ai_Docs_Team_B__search", {"name": "claude.ai Docs (Team B)", "source": "claudeai"}, True,
     "a tool of a connector whose name goes on"),
    ("mcp__claude_ai_Docs__Team__search", {"name": "claude_ai_Docs", "source": "project"}, True,
     "a tool whose name completes the name of another server"),
    # An older version, and Codex, send no mcp_server: the name alone does
    # not say where the server's name ends.
    ("mcp__docs__search", None, False, "without the server's name, a tool of docs"),
    ("mcp__docs__extra__run", None, True, "without the server's name, a tool name that may be of another server"),
]
for tool, server, stop, name in mcp_cases:
    st, answer = pre_tool("s-mcp", tool, {"q": 1}, **({"mcp_server": server} if server else {}))
    check(st == 200 and (denied(answer) if stop else answer == {}),
          f"mcp-allow-list: {name} {'is stopped' if stop else 'goes on'}", f"{st} {json.dumps(answer)}")
for tool, stop in (("mcp__docs__search", False), ("mcp__other__x", True)):
    st, answer = codex_hook({"session_id": "s-mcp-codex", "cwd": "/work/cx", "hook_event_name": "PreToolUse", "tool_name": tool,
                             "tool_use_id": "call_11", "tool_input": {}})
    check(st == 200 and (denied(answer) if stop else answer == {}),
          f"mcp-allow-list: Codex's {tool} {'is stopped' if stop else 'goes on'}", f"{st} {json.dumps(answer)}")
st, answer = pre_tool("s-mcp", "mcp__docs__extra__run", {"q": 1})
reason = ((answer or {}).get("hookSpecificOutput") or {}).get("permissionDecisionReason", "")
check("docs__extra__run" in reason and "AGENT_KIT_MCP_ALLOW" in reason, "mcp-allow-list: the reason names the entry for the list", reason)

# --- the rule no-write-outside-project: paths of Windows, and paths that it
# cannot place
SCRATCH = "C:\\Temp\\claude\\scratchpad"
write_cases = [
    ("C:\\work\\app\\src\\a.rb", "C:\\work\\app", False, "a file of the project on Windows"),
    ("c:\\Work\\App\\src\\a.rb", "C:\\work\\app", False, "the same file with other upper and lower case"),
    ("C:/work/app/src/a.rb", "C:\\work\\app", False, "the same file with slashes"),
    ("C:\\work\\app\\src\\a.rb", "/c/work/app", False, "the same file with the working directory as Git Bash writes it"),
    (SCRATCH + "\\n.md", "C:\\work\\app", False, "a file of the scratchpad on Windows"),
    ("C:\\Windows\\a.ini", "C:\\work\\app", True, "a file outside the project on Windows"),
    ("C:\\work\\app\\..\\other\\a.rb", "C:\\work\\app", True, "a path that leaves the project with .. on Windows"),
    ("C:\\work\\application\\a.rb", "C:\\work\\app", True, "a directory whose name starts with the project's on Windows"),
    ("D:\\work\\app\\a.rb", "C:\\work\\app", True, "the same path on another drive"),
    ("\\\\server\\share\\a.rb", "C:\\work\\app", True, "a file of a network share"),
    ("\\\\server\\share\\app\\a.rb", "\\\\server\\share\\app", False, "a file of a project on a network share"),
    ("C:a.rb", "C:\\work\\app", True, "a path without a directory after the drive"),
    ("src/a.rb", "/work/app", False, "a path from the working directory"),
    ("src/../../a.rb", "/work/app", True, "a path from the working directory that leaves the project"),
    ("~/a.rb", "/work/app", True, "a path from the home directory"),
    ("", "/work/app", True, "no path"),
    ("/etc\\..\\work/app/a.rb", "/work/app", True, "a directory outside the project whose name has a backslash"),
    ("/work/app/a\\b.rb", "/work/app", False, "a file of the project whose name has a backslash"),
]
for path, cwd, stop, name in write_cases:
    st, answer = pre_tool("s-write", "Write", {"file_path": path, "content": "x"}, cwd=cwd, scratchpad_dir=SCRATCH)
    check(st == 200 and (denied(answer) if stop else answer == {}),
          f"no-write-outside-project: {name} {'is stopped' if stop else 'goes on'}", f"{st} {json.dumps(answer)}")

# --- an input that JSON allows and a Ruby value cannot hold in one place: a
# surrogate escape without its pair, a name twice in one object, a string of
# more than 7 MB. The rules judge by the fields that the kit could read.
HALF, OTHER_HALF = "\ud83d", "\udc00"
TWICE = "@twice@"


def unread_input(tool, tool_input, agent="claude-code", **fields):
    """Posts a call whose input may hold HALF, OTHER_HALF or TWICE (an
    object with one name twice)."""
    payload = {"session_id": "s-unread", "cwd": "/work/app", "hook_event_name": "PreToolUse", "tool_name": tool,
               "tool_input": tool_input, "tool_use_id": "toolu_01TEST"}
    payload.update(fields)
    body = json.dumps(payload).replace(json.dumps(TWICE), '{"a": 1, "a": 2}').encode()
    st, _, data = request("POST", f"/hooks/{agent}", {"content-type": "application/json",
                                                      "authorization": f"Bearer {HOOK_TOKEN}"}, body)
    return st, as_json(data)


PUSH = "git push origin main"
before = summary()["telemetry"]
unread_cases = [
    ("Bash", {"command": PUSH, "description": f"push {HALF}"}, {}, "the first half of a pair in the description"),
    ("Bash", {"command": PUSH, "description": f"{OTHER_HALF} push"}, {}, "the second half of a pair in the description"),
    ("Bash", {"command": PUSH, "x": TWICE}, {}, "a name twice in an object of another field"),
    ("Bash", {"command": PUSH}, {"cwd": f"/work/{HALF}"}, "half a pair in the working directory"),
    ("Bash", {"command": PUSH}, {"session_id": HALF}, "half a pair in the session id"),
    ("Bash", {"command": PUSH}, {"scratchpad_dir": HALF}, "half a pair in the scratchpad directory"),
    ("mcp__other__run", {"q": HALF}, {}, "half a pair in the arguments of an MCP tool outside the list"),
    ("mcp__other__run", {"q": 1}, {"mcp_server": {"name": HALF}}, "half a pair in the name of the MCP server"),
    ("Write", {"file_path": "/elsewhere/a", "content": f"a {HALF}"}, {}, "half a pair in the content of a file outside the project"),
    ("NotebookEdit", {"notebook_path": "/elsewhere/a.ipynb", "new_source": HALF}, {}, "half a pair in a notebook outside the project"),
    ("Write", {"file_path": "/elsewhere/a", "content": "a" * (8 << 20)}, {}, "8 MB of content of a file outside the project"),
]
for tool, tool_input, fields, name in unread_cases:
    st, answer = unread_input(tool, tool_input, **fields)
    check(st == 200 and denied(answer), f"unread input: {name}, and the rule stops the call", f"{st} {json.dumps(answer)[:200]}")
st, answer = unread_input("Bash", {"command": PUSH, "description": HALF}, agent="codex")
check(st == 200 and denied(answer), "unread input: Codex's calls are judged in the same way", f"{st} {json.dumps(answer)}")
for tool, tool_input, name in [
        ("Bash", {"command": "ls", "description": HALF}, "a command that no rule stops"),
        ("mcp__docs__search", {"q": HALF}, "an allowed MCP tool"),
        ("Write", {"file_path": "/work/app/a", "content": HALF}, "a write in the project"),
        ("InputTest", {"note": "go"}, "a call whose whole input the rules read")]:
    st, answer = unread_input(tool, tool_input, session_id=HALF if tool == "Write" else "s-unread")
    check(st == 200 and answer == {}, f"unread input: {name} goes on", f"{st} {json.dumps(answer)}")
# A rule that needs what the kit could not read cannot judge the call: the
# endpoint answers with an error, and the hook command does what the user
# chose for the case that the kit does not answer.
for tool, tool_input, fields, name in [
        ("Bash", {"command": f"echo {HALF}; {PUSH}"}, {}, "the command"),
        ("InputTest", {"note": "stop", "x": HALF}, {}, "a field that a rule of the user looks for in the input"),
        ("CwdTest", {}, {"cwd": HALF}, "the working directory that a rule of the user looks at"),
        ("mcp__docs__search", {}, {"mcp_server": {"name": HALF}}, "the name of the MCP server"),
        ("Bash", {"command": PUSH}, {"tool_name": HALF}, "the name of the tool")]:
    st, answer = unread_input(tool, tool_input, **fields)
    check(st == 400 and "could not read" in (answer or {}).get("error", ""),
          f"unread input: when the kit could not read {name}, the answer is an error", f"{st} {json.dumps(answer)}")
st, answer = unread_input("InputTest", {"note": "stop"})
check(st == 200 and denied(answer), "unread input: the same rule stops a call that the kit could read", json.dumps(answer))
after = summary()["telemetry"]
check(after["day"].get("input_unread", 0) - before["day"].get("input_unread", 0) == 18
      and after["codex_day"].get("input_unread") == 1,
      "unread input: the day counts the calls whose input the kit could not read in full", json.dumps(after["day"]))
check(after["day"].get("input_unjudged", 0) - before["day"].get("input_unjudged", 0) == 5 and after["day"].get("input_unjudged_at")
      and after["codex_day"].get("input_unjudged") == 0,
      "unread input: the day counts the calls that a rule could not judge", json.dumps(after["day"]))
with tempfile.TemporaryDirectory() as data_dir:
    with open(os.path.join(data_dir, "hook.curl"), "w") as f:
        f.write(f'url = "http://127.0.0.1:{PROXY}/hooks/claude-code"\nheader = "Authorization: Bearer {HOOK_TOKEN}"\n')

    def run_unread(command):
        p = subprocess.run([HOOK, "claude-code"], capture_output=True, timeout=20,
                           env=dict(os.environ, CLAUDE_PLUGIN_DATA=data_dir),
                           input=json.dumps({"session_id": "s-unread", "cwd": "/work/app", "hook_event_name": "PreToolUse",
                                             "tool_name": "Bash", "tool_input": command}).encode())
        return p.returncode, p.stdout.decode(), p.stderr.decode()

    code, out, _ = run_unread({"command": HALF})
    check(code == 0 and out == "", "unread input: the hook command lets a call that no rule could judge go on by default",
          f"{code} {out!r}")
    open(os.path.join(data_dir, "hook-block-on-failure"), "w").close()
    code, out, err = run_unread({"command": HALF})
    check(code == 2 and "answered the hook with an error" in err,
          "unread input: and stops it when set to block, saying that the kit did answer", f"{code} {out!r} {err!r}")
    code, out, _ = run_unread({"command": "ls", "description": HALF})
    check(code == 0 and as_json(out) == {}, "unread input: a call that the rules could judge goes on, also when set to block",
          f"{code} {out!r}")

# An input of which the kit can read nothing: its arrays are nested more than
# 100 deep, or it is larger than the 32 MB that nginx.conf allows. No rule
# judges the call, so the answer is an error, and the day counts it.
def deep_input(agent, depth):
    nest = "[" * depth + "]" * depth
    body = json.dumps({"session_id": "s-unread", "cwd": "/work/app", "hook_event_name": "PreToolUse",
                       "tool_name": "mcp__other__run", "tool_input": {"q": "@nest@"}}).replace('"@nest@"', nest)
    st, _, data = request("POST", f"/hooks/{agent}", {"content-type": "application/json",
                                                      "authorization": f"Bearer {HOOK_TOKEN}"}, body.encode())
    return st, as_json(data)


def large_input(agent, token):
    """The status for the header of a request with a body of 33 MB."""
    c = http.client.HTTPConnection("127.0.0.1", PROXY, timeout=30)
    c.putrequest("POST", f"/hooks/{agent}", skip_host=True, skip_accept_encoding=True)
    c.putheader("Host", f"127.0.0.1:{PROXY}")
    c.putheader("Content-Type", "application/json")
    c.putheader("Authorization", f"Bearer {token}")
    c.putheader("Content-Length", str(33 << 20))
    c.endheaders()
    status = c.getresponse().status
    c.close()
    return status


def unread_counts():
    t = summary()["telemetry"]
    return [t[day].get(f, 0) for day in ("day", "codex_day") for f in ("input_unread", "input_unjudged")]


def added(before):
    return [a - b for a, b in zip(unread_counts(), before)]


counts = unread_counts()
st, answer = deep_input("claude-code", 90)
check(st == 200 and denied(answer) and added(counts) == [0, 0, 0, 0],
      "unread input: a rule reads a call with arrays nested 90 deep", f"{st} {json.dumps(answer)} {added(counts)}")
st, answer = deep_input("claude-code", 120)
check(st == 400 and added(counts) == [1, 1, 0, 0],
      "unread input: a call with arrays nested 120 deep is answered with an error, and the day counts it", f"{st} {added(counts)}")
st, answer = deep_input("codex", 120)
check(st == 400 and added(counts) == [1, 1, 1, 1], "unread input: Codex's day counts such a call of Codex", f"{st} {added(counts)}")
st = large_input("claude-code", HOOK_TOKEN)
check(st == 413 and added(counts) == [2, 2, 1, 1], "unread input: a call with an input of 33 MB is refused, and the day counts it",
      f"{st} {added(counts)}")
st = large_input("claude-code", WRONG_TOKEN)
check(added(counts) == [2, 2, 1, 1], "unread input: the day counts no request without the hook token", f"{st} {added(counts)}")

# --- the dashboard names the estimate as such
st, _, page = request("GET", "/")
st2, _, script = request("GET", "/dashboard/app.js")
check(st == 200 and b"Reported by the agents" in page and b"Est. cost (not a bill)" in page
      and b"Plan usage of Claude Code" in page and b"Stop automatic reload" in page,
      "dashboard: the section of this track, with the estimated cost named in its headers, the plan usage and the "
      "control that stops the automatic reload")
check(st2 == 200 and b"is not a bill" in script and b"list price" in script and b"usage.estimated_usd" in script,
      "dashboard: the note says that the estimated cost is not a bill, and where each agent's comes from")
check(b"refused at a prompt or by a setting" not in script and b"refused by another hook" in script
      and b"stopped by a rule of the kit" in script, "dashboard: each rejection is named by its source")

# --- nothing private is kept or shown
s = summary()
text = json.dumps(s)
log = subprocess.run(LOG_COMMAND, shell=True, capture_output=True, timeout=60).stdout.decode(errors="replace")
for marker, what in [(EMAIL, "user.email"), (ACCOUNT, "the account ids"), (PROMPT_MARKER, "the prompt"),
                     (INPUT_MARKER, "the tool input and arguments"), (OUTPUT_MARKER, "the tool output"),
                     (HOOK_TOKEN, "the hook token")]:
    check(marker not in text, f"privacy: the summary has no {what}")
    check(marker not in log, f"privacy: the proxy's log has no {what}")

# --- reset
reset = request("POST", "/api/reset", {"authorization": f"Bearer {CONTROL_TOKEN}"})
s = summary()["telemetry"]
check(reset[0] == 200 and s["sessions"] == [] and s["stopped_calls"] == [] and s["day"]["total_tokens"] == 0,
      "reset: clears the records of the subscription track", json.dumps(s["day"]))
st, answer = prompt("s-prompt-1")
check(answer == {}, "reset: the day's thresholds start again")

# --- the plan usage of Claude Code: a warning at 70%, a stop at 90%
def plan_post(limits, token=HOOK_TOKEN, session="s-plan"):
    headers = {"content-type": "application/json", "authorization": f"Bearer {token}"}
    st, _, data = request("POST", "/hooks/claude-code/plan-usage", headers,
                          json.dumps({"session_id": session, "rate_limits": limits}).encode())
    return st, as_json(data)

now = int(time.time())
st, _ = plan_post({"five_hour": {"used_percentage": 50, "resets_at": now + 3600}}, token=WRONG_TOKEN)
check(st == 401, "plan usage: a wrong token is refused with 401")
st, answer = plan_post({"five_hour": {"used_percentage": 23.5, "resets_at": now + 3600},
                        "seven_day": {"used_percentage": 41, "resets_at": now + 5 * 86400}})
check(st == 200 and answer == {"kept": 2}, "plan usage: both windows are kept", json.dumps(answer))
pu = {w["window"]: w for w in summary()["telemetry"]["plan_usage"]}
check(pu.get("five_hour", {}).get("used_percentage") == 23.5 and pu["five_hour"]["resets_at"] == now + 3600
      and pu.get("seven_day", {}).get("used_percentage") == 41, "plan usage: the summary gives each window", json.dumps(pu))
st, answer = prompt("s-plan-1")
check(answer == {}, "plan usage: below the thresholds, the prompt goes on", json.dumps(answer))
plan_post({"seven_day": {"used_percentage": 75, "resets_at": now + 5 * 86400}})
st, answer = prompt("s-plan-1")
check("seven-day window of your plan is 75% used" in (answer or {}).get("systemMessage", "") and "decision" not in (answer or {}),
      "plan usage: at the warning threshold, the warning names the window", json.dumps(answer))
st, answer = prompt("s-plan-1")
check(answer == {}, "plan usage: the warning is shown once per session and window", json.dumps(answer))
plan_post({"five_hour": {"used_percentage": 92.25, "resets_at": now + 1800}})
st, answer = prompt("s-plan-1")
check((answer or {}).get("decision") == "block" and "five-hour window of your plan is 92.25% used" in answer.get("reason", ""),
      "plan usage: at the stop threshold, the prompt is stopped with the window and its reset time", json.dumps(answer))
plan_post({"five_hour": {"used_percentage": 99, "resets_at": now - 60}})
pu = {w["window"]: w for w in summary()["telemetry"]["plan_usage"]}
check("five_hour" not in pu, "plan usage: a window whose reset time has passed is not shown or compared", json.dumps(pu))
st, answer = prompt("s-plan-2")
check("decision" not in (answer or {}), "plan usage: after the reset of the five-hour window, the prompt is not stopped",
      json.dumps(answer))
st, _, _ = request("POST", "/hooks/claude-code/plan-usage", {"content-type": "application/json",
                                                             "authorization": f"Bearer {HOOK_TOKEN}"}, b"[]")
check(st == 400, "plan usage: a body without rate_limits is refused with 400")
s = summary()["telemetry"]
# s-plan-1 got the warning of the seven-day window, and s-plan-2 too, at
# its first prompt after the five-hour window reset.
check(s["day"]["plan_warned"] == 2 and s["day"]["plan_stopped"] == 1 and s["thresholds"]["plan_warn_percent"] == 70
      and s["thresholds"]["plan_stop_percent"] == 90, "plan usage: the day counts the warnings and stops, and the summary gives the thresholds",
      json.dumps(s["day"]))

# The status line command of the option, as Claude Code runs it.
with tempfile.TemporaryDirectory() as data_dir:
    wrapper = os.path.join(data_dir, "statusline")
    shutil.copy(os.path.join(ROOT, "bin", "agent-kit-statusline"), wrapper)
    with open(os.path.join(data_dir, "hook.curl"), "w") as f:
        f.write(f'url = "http://127.0.0.1:{PROXY}/hooks/claude-code"\nheader = "Authorization: Bearer {HOOK_TOKEN}"\n')
    line_input = {"session_id": "s-line", "cwd": "/work/app", "transcript_path": "/work/t.jsonl",
                  "model": {"id": "claude-test", "display_name": PROMPT_MARKER},
                  "rate_limits": {"five_hour": {"used_percentage": 12, "resets_at": now + 7200},
                                  "seven_day": {"used_percentage": 34.5, "resets_at": now + 86400}}}
    started = time.time()
    p = subprocess.run([wrapper, "printf 'line of %s' \"$(cat | wc -c | tr -d ' ')\""],
                       input=json.dumps(line_input).encode(), capture_output=True, timeout=20)
    took = time.time() - started
    check(p.returncode == 0 and p.stdout.decode().startswith("line of "),
          "status line: prints the output of the command that it wraps, which gets the same input", repr(p.stdout))
    pu = {}
    for _ in range(50):
        pu = {w["window"]: w for w in summary()["telemetry"]["plan_usage"]}
        if pu.get("seven_day", {}).get("used_percentage") == 34.5:
            break
        time.sleep(0.1)
    check(pu.get("five_hour", {}).get("used_percentage") == 12 and pu.get("seven_day", {}).get("used_percentage") == 34.5,
          "status line: posts the plan usage to the kit", json.dumps(pu))
    p = subprocess.run([wrapper, "echo plain"], input=json.dumps({"session_id": "s-line"}).encode(),
                       capture_output=True, timeout=20)
    check(p.stdout == b"plain\n", "status line: without rate_limits, the output is the wrapped command's", repr(p.stdout))
    with open(os.path.join(data_dir, "hook.curl"), "w") as f:
        f.write('url = "http://10.255.255.1:9/hooks/claude-code"\nheader = "Authorization: Bearer x"\n')
    started = time.time()
    p = subprocess.run([wrapper, "echo quick"], input=json.dumps(line_input).encode(), capture_output=True, timeout=20)
    check(p.stdout == b"quick\n" and time.time() - started < 1.5,
          "status line: a kit that does not answer does not delay the output", f"{time.time() - started:.2f}s")
log = subprocess.run(LOG_COMMAND, shell=True, capture_output=True, timeout=60).stdout.decode(errors="replace")
text = json.dumps(summary())
check(PROMPT_MARKER not in text and PROMPT_MARKER not in log, "status line: nothing of its input but the plan usage reaches the kit")

print(f"companion_test: {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
