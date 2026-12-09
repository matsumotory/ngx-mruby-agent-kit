"""Tests of the proxy against the mock providers (test/run.sh starts both).

    python3 -I test/proxy_test.py PROXY_PORT MOCK_ANTHROPIC_PORT MOCK_OPENAI_PORT LOG_COMMAND

LOG_COMMAND is a shell command that prints the proxy's log (docker compose
logs of the proxy service). The proxy runs with a session budget of 1000
tokens, a day budget of 100000 tokens and a control token, which test/run.sh
makes for the run and passes in the environment (AGENT_KIT_CONTROL_TOKEN).
No real provider is called.
"""
import hashlib
import http.client
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time

PROXY, MOCK_A, MOCK_O = (int(x) for x in sys.argv[1:4])
LOG_COMMAND = sys.argv[4]
# test/run.sh names a file in AGENT_KIT_TEST_VALUES, and searches the output
# of the run for each value that a test writes there: no value made for the
# run may be printed, in a check's name or in its message.
VALUES = os.environ.get("AGENT_KIT_TEST_VALUES", "")
if not VALUES:
    sys.exit("proxy_test: AGENT_KIT_TEST_VALUES is not set; test/run.sh names the file of the run's values")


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


CONTROL_TOKEN = os.environ.get("AGENT_KIT_CONTROL_TOKEN", "")
if len(CONTROL_TOKEN) < 16:
    sys.exit("proxy_test: AGENT_KIT_CONTROL_TOKEN is not set; test/run.sh makes it for each run")
KNOWN.append(CONTROL_TOKEN)
# A token that differs from the control token in its last character.
WRONG_TOKEN = CONTROL_TOKEN[:-1] + ("1" if CONTROL_TOKEN[-1] == "0" else "0")
record(WRONG_TOKEN)

# Credentials of the tests, made for this run from random values. A value
# carries a prefix only where classify in proxy/providers/*.rb decides its
# kind by that prefix, or where a case is about that form of key: sk-ant-usr-,
# the form of the keys that the Console issues now, which the proxy must
# accept as it accepts any sk-ant- key. None of the values, and none of
# their random parts, may appear in the proxy's log.
PARTS = []


def made(prefix=""):
    part = secrets.token_hex(6)
    PARTS.append(part)
    record(part)
    return prefix + part


ANTHROPIC_KEY = made("sk-ant-")
ANTHROPIC_USR_KEY = made("sk-ant-usr-")
# A second credential, which differs from ANTHROPIC_KEY.
OTHER_CREDENTIAL = made()
OPENAI_KEY = made("sk-")
OAUTH_TOKEN = made("sk-ant-oat")
SESSION_KEY = made("sk-ant-sid")
SESSION_TOKEN = made("sk-ant-si-")
ADMIN_KEY = made("sk-ant-admin")
# Three dot-separated parts, the first starting with eyJ: the form of a
# ChatGPT sign-in token that the proxy recognizes.
CHATGPT_JWT = f"{made('eyJ')}.{made()}.{made()}"
SECRETS = [ANTHROPIC_KEY, ANTHROPIC_USR_KEY, OTHER_CREDENTIAL, OPENAI_KEY, OAUTH_TOKEN, SESSION_KEY,
           SESSION_TOKEN, ADMIN_KEY, CHATGPT_JWT, CONTROL_TOKEN] + PARTS

# A word of the prompt and the text of the mock's answers, which must never
# reach the proxy's log.
PROMPT_MARKER = "PROMPT-MARKER-7f3a"
RESPONSE_MARKER = "mock-text"
MESSAGES_BODY = json.dumps({"model": "claude-test", "max_tokens": 10, "stream": True,
                            "messages": [{"role": "user", "content": f"hello é {PROMPT_MARKER}"}],
                            "system": [{"type": "text", "text": "x", "cache_control": {"type": "ephemeral"}}]},
                           separators=(",", ":")).encode()
RESPONSES_BODY = json.dumps({"model": "gpt-test", "stream": True, "input": f"hello {PROMPT_MARKER}",
                             "store": False}).encode()

failures = []
cors_seen = []


def check(cond, name, detail=""):
    if cond:
        print(f"ok - {hide(name)}")
    else:
        print(f"not ok - {hide(name)} {hide(detail)}")
        failures.append(name)


def request(port, method, path, headers=None, body=None, host=None):
    """Returns (status, headers dict with lower-case names, body bytes)."""
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    pairs = [("Host", host or f"127.0.0.1:{port}")]
    pairs += list(headers.items()) if isinstance(headers, dict) else list(headers or [])
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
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
        cors_seen.extend(k for k in hs if k.startswith("access-control-"))
    return r.status, hs, data


def anthropic_headers(session=None, key=ANTHROPIC_KEY, **extra):
    h = {"content-type": "application/json", "anthropic-version": "2023-06-01", "x-api-key": key}
    if session:
        h["x-claude-code-session-id"] = session
    h.update(extra)
    return h


def openai_headers(session=None, key=OPENAI_KEY, **extra):
    h = {"content-type": "application/json", "authorization": f"Bearer {key}"}
    if session:
        h["session-id"] = session
    h.update(extra)
    return h


def as_json(data):
    try:
        return json.loads(data)
    except ValueError:
        return {}


def summary():
    status, _, data = request(PROXY, "GET", "/api/summary")
    assert status == 200, status
    return json.loads(data)


def session_row(s, sid):
    for row in s["sessions"]:
        if row["id"] == sid:
            return row
    return None


def reset():
    return request(PROXY, "POST", "/api/reset", {"authorization": f"Bearer {CONTROL_TOKEN}"})


# --- the stream passes byte for byte, and the request arrives unchanged
reset()
for name, path, port, hdrs, body in [
        ("Messages API", "/v1/messages?beta=true", MOCK_A,
         anthropic_headers("s-bytes", **{"x-mock-events": "40", "anthropic-beta": "prompt-caching-2024-07-31",
                                         "x-custom_header": "kept"}), MESSAGES_BODY),
        ("Responses API", "/v1/responses", MOCK_O, openai_headers("s-bytes-o", **{"x-mock-events": "40"}),
         RESPONSES_BODY)]:
    direct = request(port, "POST", path, hdrs, body)
    proxied = request(PROXY, "POST", path, hdrs, body)
    check(proxied[0] == 200 and proxied[2] == direct[2] and len(direct[2]) > 1000,
          f"{name}: the stream through the proxy is byte for byte the mock's", f"{proxied[0]} {len(proxied[2])}")
    check(proxied[1].get("x-mock-body-sha256") == hashlib.sha256(body).hexdigest(),
          f"{name}: the request body arrives unchanged")
    if port == MOCK_A:
        check(proxied[1].get("x-mock-x-api-key") == ANTHROPIC_KEY and proxied[1].get("x-mock-authorization") == "-",
              f"{name}: the x-api-key header arrives unchanged, and no other credential")
        check(proxied[1].get("x-mock-session-id") == "s-bytes", f"{name}: the session header arrives unchanged")
    else:
        check(proxied[1].get("x-mock-authorization") == f"Bearer {OPENAI_KEY}",
              f"{name}: the Authorization header arrives unchanged")
        check(proxied[1].get("x-mock-session-id") == "s-bytes-o", f"{name}: the session header arrives unchanged")
    check(proxied[1].get("x-mock-accept-encoding") == "-",
          f"{name}: Accept-Encoding is cleared, so that the stream is read uncompressed")

# --- the stream is not buffered: the first event arrives before the last is sent
s = socket.create_connection(("127.0.0.1", PROXY))
hdr = anthropic_headers("s-timing", **{"x-mock-events": "3", "x-mock-delay-ms": "700"})
req = (f"POST /v1/messages HTTP/1.1\r\nHost: 127.0.0.1:{PROXY}\r\nConnection: close\r\n"
       + "".join(f"{k}: {v}\r\n" for k, v in hdr.items())
       + f"Content-Length: {len(MESSAGES_BODY)}\r\n\r\n").encode() + MESSAGES_BODY
start = time.monotonic()
s.sendall(req)
buf = b""
first = None
while True:
    chunk = s.recv(65536)
    if not chunk:
        break
    buf += chunk
    if first is None and b"event: message_start" in buf:
        first = time.monotonic() - start
total = time.monotonic() - start
s.close()
check(first is not None and first < 0.5 and total >= 2.0,
      "the first event reaches the client before the stream ends", f"first={first} total={total:.2f}")

# --- requests without an API key are refused, and never reach the provider
refusals = [
    ("no credential, Messages API", "/v1/messages", {"content-type": "application/json"}, "none"),
    ("OAuth capability in anthropic-beta", "/v1/messages",
     {"authorization": f"Bearer {OAUTH_TOKEN}", "anthropic-beta": "oauth-2025-04-20,prompt-caching-2024-07-31",
      "x-claude-code-session-id": "s-oauth"}, "oauth"),
    ("OAuth token without the beta value", "/v1/messages", {"authorization": f"Bearer {OAUTH_TOKEN}"}, "oauth"),
    ("OAuth token in x-api-key", "/v1/messages", {"x-api-key": OAUTH_TOKEN}, "oauth"),
    ("a claude.ai session key", "/v1/messages", {"x-api-key": SESSION_KEY}, "oauth"),
    ("a session access token", "/v1/messages", {"authorization": f"Bearer {SESSION_TOKEN}"}, "oauth"),
    ("a Console Admin API key", "/v1/messages", {"x-api-key": ADMIN_KEY}, "other"),
    ("an API key with the OAuth capability", "/v1/messages",
     {"x-api-key": ANTHROPIC_KEY, "anthropic-beta": "oauth-2025-04-20"}, "oauth"),
    ("two different credentials", "/v1/messages",
     {"x-api-key": ANTHROPIC_KEY, "authorization": f"Bearer {OTHER_CREDENTIAL}"}, "other"),
    ("an OpenAI key on the Messages API", "/v1/messages", {"x-api-key": OPENAI_KEY}, "other"),
    ("no credential, Responses API", "/v1/responses", {"content-type": "application/json"}, "none"),
    ("ChatGPT sign-in token", "/v1/responses",
     {"authorization": f"Bearer {CHATGPT_JWT}", "chatgpt-account-id": "acct-test", "session-id": "s-chatgpt"}, "oauth"),
    ("a JWT without chatgpt-account-id", "/v1/responses", {"authorization": f"Bearer {CHATGPT_JWT}"}, "oauth"),
    ("an Anthropic key on the Responses API", "/v1/responses", {"authorization": f"Bearer {ANTHROPIC_KEY}"}, "other"),
    ("the OAuth capability in a second anthropic-beta header", "/v1/messages",
     [("x-api-key", ANTHROPIC_KEY), ("anthropic-beta", "prompt-caching-2024-07-31"), ("anthropic-beta", "oauth-2025-04-20")],
     "oauth"),
    ("x-api-key sent twice", "/v1/messages", [("x-api-key", ANTHROPIC_KEY), ("x-api-key", ANTHROPIC_KEY)], "other"),
    ("chatgpt-account-id on the Messages API", "/v1/messages",
     {"x-api-key": ANTHROPIC_KEY, "chatgpt-account-id": "acct-test"}, "oauth"),
    ("the OAuth capability on the Responses API", "/v1/responses",
     {"authorization": f"Bearer {OPENAI_KEY}", "anthropic-beta": "oauth-2025-04-20"}, "oauth"),
    ("an x-api-key beside an OpenAI key", "/v1/responses",
     {"authorization": f"Bearer {OPENAI_KEY}", "x-api-key": ANTHROPIC_KEY}, "other"),
]
refusal_texts = {}
for name, path, hdrs, kind in refusals:
    status, hs, data = request(PROXY, "POST", path, hdrs, MESSAGES_BODY if "messages" in path else RESPONSES_BODY)
    body = as_json(data)
    err = body.get("error", {})
    fmt_ok = (body.get("type") == "error" and err.get("type") == "authentication_error") if "messages" in path \
        else (err.get("code") == "invalid_api_key")
    check(status == 401 and fmt_ok and "x-mock-provider" not in hs, f"401 for {name}", f"{status} {data[:120]!r}")
    refusal_texts[name] = err.get("message", "")
check("ChatGPT" in refusal_texts["chatgpt-account-id on the Messages API"]
      and "claude.ai" not in refusal_texts["chatgpt-account-id on the Messages API"],
      "the refusal of a ChatGPT sign-in on the Messages API names the ChatGPT sign-in")
check("claude.ai" in refusal_texts["the OAuth capability on the Responses API"]
      and "ChatGPT" not in refusal_texts["the OAuth capability on the Responses API"],
      "the refusal of a claude.ai sign-in on the Responses API names the claude.ai sign-in")

# --- Authorization sent twice: nginx itself answers 400 before any handler
# runs ("client sent duplicate header line"), so it never reaches a provider
for path, key in [("/v1/messages", ANTHROPIC_KEY), ("/v1/responses", OPENAI_KEY)]:
    status, hs, _ = request(PROXY, "POST", path, [("authorization", f"Bearer {key}"), ("authorization", f"Bearer {key}")],
                            MESSAGES_BODY if "messages" in path else RESPONSES_BODY)
    check(status == 400 and "x-mock-provider" not in hs, f"Authorization sent twice on {path} is refused", str(status))

# --- the other forms of an Anthropic API key pass
for form, key, where in [("sk-ant-usr-", ANTHROPIC_USR_KEY, "x-api-key"), ("sk-ant-usr-", ANTHROPIC_USR_KEY, "authorization"),
                         ("sk-ant-", ANTHROPIC_KEY, "x-api-key")]:
    h = {"x-api-key": key} if where == "x-api-key" else {"authorization": f"Bearer {key}"}
    status, hs, _ = request(PROXY, "POST", "/v1/messages", h, MESSAGES_BODY)
    got = hs.get("x-mock-x-api-key") if where == "x-api-key" else hs.get("x-mock-authorization")
    want = key if where == "x-api-key" else f"Bearer {key}"
    check(status == 200 and got == want, f"an Anthropic key {form}... in {where} is forwarded unchanged", str(status))
status, hs, _ = request(PROXY, "POST", "/v1/messages", {"authorization": f"Bearer {ANTHROPIC_KEY}"}, MESSAGES_BODY)
check(status == 200 and hs.get("x-mock-authorization") == f"Bearer {ANTHROPIC_KEY}" and hs.get("x-mock-x-api-key") == "-",
      "an Anthropic key in Authorization: Bearer only is forwarded unchanged", str(status))
status, hs, _ = request(PROXY, "POST", "/v1/messages",
                        {"authorization": f"Bearer {ANTHROPIC_KEY}", "x-api-key": ANTHROPIC_KEY}, MESSAGES_BODY)
check(status == 200 and hs.get("x-mock-authorization") == f"Bearer {ANTHROPIC_KEY}"
      and hs.get("x-mock-x-api-key") == ANTHROPIC_KEY, "the same Anthropic key in both headers is forwarded unchanged")
before = (session_row(summary(), "anthropic-without-session") or {}).get("forwarded", 0)
status, _, _ = request(PROXY, "POST", "/v1/messages",
                       [("x-api-key", ANTHROPIC_KEY), ("x-claude-code-session-id", "dup-1"),
                        ("x-claude-code-session-id", "dup-2")], MESSAGES_BODY)
check(status == 200, "a session header sent twice does not fail the request", str(status))
dup = session_row(summary(), "anthropic-without-session")
check(dup is not None and dup["forwarded"] == before + 1 and session_row(summary(), "dup-1") is None
      and session_row(summary(), "dup-2") is None,
      "a request with the session header sent twice counts under anthropic-without-session", json.dumps(dup))

# --- HEAD /api/hello goes on without any credential
status, hs, _ = request(PROXY, "HEAD", "/api/hello",
                        {"authorization": f"Bearer {OAUTH_TOKEN}", "anthropic-beta": "oauth-2025-04-20"})
check(status == 200 and hs.get("x-mock-authorization") == "-" and hs.get("x-mock-x-api-key") == "-",
      "HEAD /api/hello reaches the provider with no credential", f"{status} {hs.get('x-mock-authorization')}")

# --- count_tokens and the list of models pass through to the right provider
status, hs, data = request(PROXY, "POST", "/v1/messages/count_tokens?beta=true", anthropic_headers("s-count"),
                           MESSAGES_BODY)
check(status == 200 and as_json(data).get("input_tokens") == 11 and hs.get("x-mock-provider") == "anthropic",
      "POST /v1/messages/count_tokens passes through")
status, hs, _ = request(PROXY, "GET", "/v1/models", anthropic_headers())
check(status == 200 and hs.get("x-mock-provider") == "anthropic", "GET /v1/models with an Anthropic key")
status, hs, _ = request(PROXY, "GET", "/v1/models", openai_headers())
check(status == 200 and hs.get("x-mock-provider") == "openai", "GET /v1/models with an OpenAI key")
status, _, _ = request(PROXY, "GET", "/v1/models", {"authorization": f"Bearer {CHATGPT_JWT}"})
check(status == 401, "GET /v1/models with a ChatGPT sign-in token is refused")

# --- a request to upgrade to WebSocket is refused
status, _, _ = request(PROXY, "GET", "/v1/responses",
                       openai_headers(**{"upgrade": "websocket", "connection": "Upgrade"}))
check(status == 400, "an upgrade to WebSocket gets 400")

# --- usage per session in /api/summary
reset()
request(PROXY, "POST", "/v1/messages?beta=true",
        anthropic_headers("sess-one", **{"x-mock-input": "30", "x-mock-cache-read": "200", "x-mock-cache-write": "40",
                                         "x-mock-events": "5"}), MESSAGES_BODY)
request(PROXY, "POST", "/v1/messages?beta=true",
        anthropic_headers("sess-one", **{"x-mock-input": "10", "x-mock-events": "2"}), MESSAGES_BODY)
request(PROXY, "POST", "/v1/responses",
        openai_headers("sess-two", **{"x-mock-input": "7", "x-mock-cache-read": "50", "x-mock-events": "4"}),
        RESPONSES_BODY)
request(PROXY, "POST", "/v1/messages", {"x-claude-code-session-id": "sess-one"}, MESSAGES_BODY)
s = summary()
one, two = session_row(s, "sess-one"), session_row(s, "sess-two")
check(one is not None and one["requests"] == 3 and one["forwarded"] == 2 and one.get("refused_no_key") == 1
      and one.get("refused_sign_in") == 0 and one.get("refused_other_credential") == 0
      and one["refused_budget"] == 0 and one["input_tokens"] == 40 and one["total_tokens"] == 287
      and one["output_tokens"] == 7 and one["cache_read_tokens"] == 200 and one["cache_write_tokens"] == 40
      and one["model"] == "claude-test" and one["provider"] == "anthropic",
      "summary: the session of the Messages API", json.dumps(one))
check(two is not None and two["requests"] == 1 and two["input_tokens"] == 7 and two["output_tokens"] == 4
      and two["cache_read_tokens"] == 50 and two["cache_write_tokens"] == 0 and two["model"] == "gpt-test"
      and two["provider"] == "openai",
      "summary: the session of the Responses API", json.dumps(two))
check(s["day"]["requests"] == 4 and s["day"]["forwarded"] == 3 and s["day"].get("refused_no_key") == 1
      and s["day"]["input_tokens"] == 47 and s["day"]["total_tokens"] == 348,
      "summary: the day counts every request as the sessions do", json.dumps(s["day"]))
request(PROXY, "POST", "/v1/responses", openai_headers("sess-two", **{"x-mock-status": "529"}), RESPONSES_BODY)
two = session_row(summary(), "sess-two")
check(two["upstream_errors"] == 1 and two["errors_by_status"] == {"529": 1} and two["error_status"] == 529 and two["error_at"] and two["forwarded"] == 2
      and two["requests"] == 2, "summary: an error of the provider, with its status and time", json.dumps(two))
check(len(json.dumps(s)) < 200_000 and len(s["sessions"]) <= 50, "summary is bounded")

# --- requests refused for their credential count by what they carried: the
# user does something different about a sign-in, a missing key and another
# credential, so the summary keeps them apart
reset()
for hdrs, path in [
        ({"authorization": f"Bearer {OAUTH_TOKEN}", "anthropic-beta": "oauth-2025-04-20",
          "x-claude-code-session-id": "sess-refused"}, "/v1/messages"),
        ({"x-api-key": OAUTH_TOKEN, "x-claude-code-session-id": "sess-refused"}, "/v1/messages"),
        ({"x-claude-code-session-id": "sess-refused"}, "/v1/messages"),
        ({"x-api-key": ADMIN_KEY, "x-claude-code-session-id": "sess-refused"}, "/v1/messages"),
        ({"authorization": f"Bearer {CHATGPT_JWT}", "chatgpt-account-id": "acct-test", "session-id": "sess-refused-o"},
         "/v1/responses")]:
    request(PROXY, "POST", path, hdrs, MESSAGES_BODY if "messages" in path else RESPONSES_BODY)
s = summary()
refused, refused_o = session_row(s, "sess-refused"), session_row(s, "sess-refused-o")
check(refused is not None and refused["requests"] == 4 and refused.get("refused_sign_in") == 2
      and refused.get("refused_no_key") == 1 and refused.get("refused_other_credential") == 1 and refused["forwarded"] == 0
      and "refused_credential" not in refused,
      "summary: a session's credential refusals count by sign-in, no key and another credential", json.dumps(refused))
check(refused_o is not None and refused_o.get("refused_sign_in") == 1 and refused_o.get("refused_no_key") == 0,
      "summary: a ChatGPT sign-in counts as a sign-in", json.dumps(refused_o))
check(s["day"]["requests"] == 5 and s["day"].get("refused_sign_in") == 3 and s["day"].get("refused_no_key") == 1
      and s["day"].get("refused_other_credential") == 1,
      "summary: the day counts the credential refusals by reason", json.dumps(s["day"]))

# --- budgets: 429 with retry-after
reset()
h = anthropic_headers("sess-budget", **{"x-mock-input": "1200"})
first = request(PROXY, "POST", "/v1/messages", h, MESSAGES_BODY)
second = request(PROXY, "POST", "/v1/messages", h, MESSAGES_BODY)
err = as_json(second[2]).get("error", {})
check(first[0] == 200 and second[0] == 429 and second[1].get("retry-after") == "86400"
      and err.get("type") == "rate_limit_error" and "x-mock-provider" not in second[1],
      "the session budget answers 429 with retry-after", f"{first[0]} {second[0]} {second[1].get('retry-after')}")
other = request(PROXY, "POST", "/v1/messages", anthropic_headers("sess-other"), MESSAGES_BODY)
check(other[0] == 200, "another session still passes")
stopped = session_row(summary(), "sess-budget")
check(stopped["stopped_by"] == "session" and stopped["stopped_at"] and stopped["refused_budget"] == 1
      and stopped["budget_used"] >= 1000 and stopped["forwarded"] == 1,
      "summary: the session stopped by its budget, with the time", json.dumps(stopped))
request(PROXY, "POST", "/v1/responses", openai_headers("sess-big", **{"x-mock-input": "100000"}), RESPONSES_BODY)
day = request(PROXY, "POST", "/v1/responses", openai_headers("sess-after"), RESPONSES_BODY)
ra = int(day[1].get("retry-after", "0"))
check(day[0] == 429 and 0 < ra <= 86400 and as_json(day[2]).get("error", {}).get("code") == "rate_limit_exceeded",
      "the day budget answers 429 with retry-after until midnight UTC", f"{day[0]} {ra}")

# --- the control endpoint needs the token
status, _, _ = request(PROXY, "POST", "/api/reset")
check(status == 401, "reset without the control token gets 401")
status, _, _ = request(PROXY, "POST", "/api/reset", {"authorization": f"Bearer {WRONG_TOKEN}"})
check(status == 401, "reset with a wrong token gets 401")
status, _, data = reset()
check(status == 200 and as_json(data).get("removed", 0) > 0, "reset with the control token clears the records")
again = request(PROXY, "POST", "/v1/responses", openai_headers("sess-after"), RESPONSES_BODY)
check(again[0] == 200 and summary()["sessions"][0]["id"] == "sess-after", "after the reset, requests pass again")

# --- Host and Origin
status, _, _ = request(PROXY, "GET", "/api/summary", host="attacker.example")
check(status == 421, "a request with another Host gets 421")
status, _, _ = request(PROXY, "GET", "/api/summary", host="127.0.0.1.attacker.example")
check(status == 421, "a Host that starts with 127.0.0.1 but is another name gets 421")
status, _, _ = request(PROXY, "POST", "/v1/messages", anthropic_headers("s-host"), MESSAGES_BODY,
                       host="attacker.example")
check(status == 421, "an API request with another Host gets 421")
status, _, _ = request(PROXY, "GET", "/api/summary", host=f"localhost:{PROXY}")
check(status == 200, "localhost is a local name")
status, _, _ = request(PROXY, "POST", "/api/reset",
                       {"origin": "http://attacker.example", "authorization": f"Bearer {CONTROL_TOKEN}"})
check(status == 403, "a cross-site Origin gets 403, also with the control token")
status, _, _ = request(PROXY, "POST", "/v1/messages",
                       anthropic_headers("s-origin", origin="http://attacker.example"), MESSAGES_BODY)
check(status == 403, "an API request with a cross-site Origin gets 403")
status, _, _ = request(PROXY, "POST", "/v1/messages", anthropic_headers("s-origin", origin="null"), MESSAGES_BODY)
check(status == 403, "Origin: null gets 403")
status, _, _ = request(PROXY, "GET", "/api/summary", {"origin": f"http://127.0.0.1:{PROXY}"})
check(status == 200, "the proxy's own origin is accepted")

# --- the dashboard
status, hs, data = request(PROXY, "GET", "/")
check(status == 200 and hs.get("content-type", "").startswith("text/html")
      and "default-src 'self'" in hs.get("content-security-policy", ""), "the dashboard is served with its CSP")
for f in ["/", "/dashboard/app.js", "/dashboard/style.css"]:
    status, _, data = request(PROXY, "GET", f)
    text = data.decode()
    check(status == 200 and not re.search(r"(src|href)=[\"']?(https?:)?//", text) and "http://" not in text
          and "https://" not in text, f"{f} loads nothing from another host")

# The page that the proxy serves has the markup of the reload control, the
# status region and the link to the same values as JSON. What the script does
# with them (stopping the reload, keeping the choice, ten records, the state
# words, the focus) is tested in test/dashboard_test.js.
_, _, page = request(PROXY, "GET", "/")
page = page.decode()
check('<button id="reload" type="button">' in page and '<button id="read-now" type="button" hidden>' in page,
      "dashboard markup: the buttons that stop and resume the reload, and read once")
check('role="status"' in page, "dashboard markup: a status region under the title")
check('href="/api/summary"' in page, "dashboard markup: the notes link to the same values as JSON")

# --- no CORS header in any answer of the proxy
check(not cors_seen, "no answer of the proxy has a CORS header", str(sorted(set(cors_seen))))

# --- the log: one JSON object per line, with no credential
log = subprocess.run(LOG_COMMAND, shell=True, capture_output=True, text=True).stdout
lines = [l for l in log.splitlines() if l.startswith("{")]
parsed = []
for l in lines:
    try:
        parsed.append(json.loads(l))
    except ValueError:
        failures.append("log line is JSON")
check(len(parsed) > 40, "the access log has one JSON line per request", str(len(parsed)))
check(PROMPT_MARKER not in log and RESPONSE_MARKER not in log, "no prompt or response text in the proxy's log")
leaked = [s for s in SECRETS if s in log]
check(not leaked, "no key or token in the proxy's log", f"{len(leaked)} found")
kinds = {p["credential"] for p in parsed}
check({"api_key", "none", "oauth", "other"} <= kinds, "the log names the kind of each credential", str(kinds))
check(any(p.get("session") == "sess-one" and p.get("input_tokens") == "30" and p.get("cache_read_tokens") == "200"
          for p in parsed), "the log line has the session and the tokens")

print(f"proxy_test: {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
