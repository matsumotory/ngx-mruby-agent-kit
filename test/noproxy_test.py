"""Checks that the commands that post to the local ngx_mruby never go
through a proxy of the environment: the status line command of the plan
usage option, bin/agent-kit-hook for Claude Code, Codex and Antigravity
CLI, and the
control calls of scripts/mcp_settings.py. Each carries a token of the kit,
and the hooks carry the agent's tool input and prompt.

It starts two local HTTP servers: one stands for the kit, the other for a
proxy that http_proxy, HTTP_PROXY and ALL_PROXY name, without no_proxy.
The commands must reach the first and never the second. It runs in a
temporary HOME, with every configuration directory inside it."""
import http.server
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The token of the kit for this run, made at random and written into the
# file of the run's values (AGENT_KIT_TEST_VALUES), which test/run.sh
# searches its output for. check() prints it as <made value>.
VALUES = os.environ.get("AGENT_KIT_TEST_VALUES", "")
if not VALUES:
    sys.exit("noproxy_test: AGENT_KIT_TEST_VALUES is not set; test/run.sh names the file of the run's values")
TOKEN = secrets.token_hex(16)
with open(VALUES, "a") as f:
    f.write(TOKEN + "\n")
fails = 0


def check(cond, name, detail=""):
    global fails
    if cond:
        print(f"ok - {name}")
    else:
        fails += 1
        print(f"not ok - {name} {detail}".replace(TOKEN, "<made value>"))


def server(seen, answer):
    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append((self.command, self.path, self.headers.get("Authorization"), body))
            out = json.dumps(answer).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        do_GET = do_POST

        def log_message(self, *args):
            pass

    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


kit_seen, proxy_seen = [], []
kit = server(kit_seen, {})
proxy = server(proxy_seen, {})
KIT = kit.server_address[1]
PROXY = f"http://127.0.0.1:{proxy.server_address[1]}"

with tempfile.TemporaryDirectory() as t:
    env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_") and k.lower() != "no_proxy"}
    env.update(HOME=f"{t}/home", CLAUDE_CONFIG_DIR=f"{t}/home/.claude", CODEX_HOME=f"{t}/home/.codex",
               AGENT_KIT_STATE_DIR=f"{t}/state", XDG_CONFIG_HOME=f"{t}/xdg/config", XDG_STATE_HOME=f"{t}/xdg/state",
               XDG_DATA_HOME=f"{t}/xdg/data", XDG_CACHE_HOME=f"{t}/xdg/cache", AGENT_KIT_PORT=str(KIT),
               http_proxy=PROXY, HTTP_PROXY=PROXY, ALL_PROXY=PROXY, all_proxy=PROXY)
    for d in ("home", "state/codex", "state/antigravity", "plugin-data"):
        os.makedirs(f"{t}/{d}")
    with open(f"{t}/state/kit.env", "w") as f:
        f.write(f"AGENT_KIT_PORT={KIT}\nAGENT_KIT_CONTROL_TOKEN={TOKEN}\nAGENT_KIT_HOOK_TOKEN={TOKEN}\n")
    for agent, d in (("claude-code", f"{t}/plugin-data"), ("codex", f"{t}/state/codex"),
                     ("antigravity", f"{t}/state/antigravity")):
        with open(f"{d}/hook.curl", "w") as f:
            f.write(f'url = "http://127.0.0.1:{KIT}/hooks/{agent}"\nheader = "Authorization: Bearer {TOKEN}"\n')
    with open(f"{t}/plugin-data/statusline", "wb") as f:
        f.write(open(os.path.join(ROOT, "bin", "agent-kit-statusline"), "rb").read())
    os.chmod(f"{t}/plugin-data/statusline", 0o700)

    hook_input = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                             "tool_input": {"command": "echo hook-input-marker"}}).encode()
    hook = os.path.join(ROOT, "bin", "agent-kit-hook")
    for agent in ("claude-code", "codex", "antigravity"):
        e = dict(env, CLAUDE_PLUGIN_DATA=f"{t}/plugin-data")
        p = subprocess.run([hook, agent], input=hook_input, capture_output=True, env=e, timeout=20)
        check(p.returncode == 0 and any(s[1] == f"/hooks/{agent}" for s in kit_seen),
              f"agent-kit-hook {agent} reaches the kit with http_proxy set", f"{p.returncode} {kit_seen!r}")

    status_input = json.dumps({"session_id": "s-noproxy", "rate_limits": {
        "five_hour": {"used_percentage": 12.5, "resets_at": 1796800000}}}).encode()
    p = subprocess.run([f"{t}/plugin-data/statusline", "echo wrapped"], input=status_input, capture_output=True,
                       env=env, timeout=20)
    deadline = time.time() + 10
    while time.time() < deadline and not any(s[1] == "/hooks/claude-code/plan-usage" for s in kit_seen):
        time.sleep(0.1)
    check(p.stdout == b"wrapped\n" and any(s[1] == "/hooks/claude-code/plan-usage" for s in kit_seen),
          "the status line command reaches the kit with http_proxy set", f"{p.stdout!r} {kit_seen!r}")

    p = subprocess.run([sys.executable, "-I", "-B", os.path.join(ROOT, "scripts", "mcp_settings.py"), "pins"],
                       capture_output=True, env=env, timeout=20)
    check(any(s[2] == f"Bearer {TOKEN}" and s[1].startswith("/api/") for s in kit_seen),
          "mcp_settings.py reaches the kit's control endpoint with http_proxy set",
          f"{p.returncode} {p.stdout[-200:]!r} {p.stderr[-200:]!r}")

    time.sleep(0.5)
    check(proxy_seen == [], "nothing went to the proxy of the environment", repr(proxy_seen))

kit.shutdown()
proxy.shutdown()
print(f"noproxy_test: {fails} failure(s)")
sys.exit(1 if fails else 0)
