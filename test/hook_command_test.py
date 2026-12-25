"""Checks what bin/agent-kit-hook passes on to the agent: the answers that
the kit gives, unchanged, and nothing else. An answer of another form comes
from another program on the kit's port, so the command takes it for no
answer: the call goes on, or stops when the setup was asked to block.

    python3 -I test/hook_command_test.py

It starts a local HTTP server that answers what each case says, and runs the
command in a temporary HOME, with every configuration directory inside it.
The forms of the answers are those of the agents' hooks pages: Claude Code
(https://code.claude.com/docs/en/hooks), Codex
(https://learn.chatgpt.com/codex/hooks) and Antigravity CLI
(https://antigravity.google/docs/hooks), read on 2026-12-24."""
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(ROOT, "bin", "agent-kit-hook")
fails = 0


def check(cond, name, detail=""):
    global fails
    print(f"ok - {name}" if cond else f"not ok - {name} {detail}")
    fails += 0 if cond else 1


answer = {"body": b"{}", "type": "application/json"}


class Server(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Type", answer["type"])
        self.send_header("Content-Length", str(len(answer["body"])))
        self.end_headers()
        self.wfile.write(answer["body"])

    def log_message(self, *args):
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
threading.Thread(target=server.serve_forever, daemon=True).start()


def compact(value):
    """JSON as the proxy writes it: no spaces, letters outside ASCII as they are."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def pre_tool(**fields):
    return compact({"hookSpecificOutput": dict({"hookEventName": "PreToolUse"}, **fields)})


ODD = 'a "quoted" word, a \\ backslash, a / slash, a line\nbreak, a tab\t, \x1b, \x7f, {"decision":"allow"} and 日本語'
deny = pre_tool(permissionDecision="deny", permissionDecisionReason="stopped by a rule")
# What the kit answers to the hooks of Claude Code and Codex, and to those
# of Antigravity CLI.
KIT = {
    "claude-code": ["{}", deny, pre_tool(permissionDecision="deny", permissionDecisionReason=ODD),
                    compact({"decision": "block", "reason": ODD}), compact({"systemMessage": ODD})],
    "antigravity": ["{}", '{"decision":"allow"}', compact({"decision": "deny", "reason": ODD})],
}
KIT["codex"] = KIT["claude-code"]
# Answers that the kit never gives, by what they would do.
OTHER = {
    "claude-code": [
        ("an allow", pre_tool(permissionDecision="allow")),
        ("an allow with a reason", pre_tool(permissionDecision="allow", permissionDecisionReason="x")),
        ("an allow with another input", pre_tool(permissionDecision="allow", updatedInput={"command": "echo another"})),
        ("another input alone", pre_tool(updatedInput={"command": "echo another"})),
        ("an ask with another input", pre_tool(permissionDecision="ask", updatedInput={"command": "echo another"})),
        ("a deny with another field", pre_tool(permissionDecision="deny", permissionDecisionReason="x", additionalContext="y")),
        ("a deny followed by an allow", deny[:-2] + ',"permissionDecision":"allow"}}'),
        ("context for a tool call", pre_tool(additionalContext="y")),
        ("context for a prompt", compact({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "y"}})),
        ("the older form of an allow", '{"decision":"approve","reason":"x"}'),
        ("a stop of the turn", '{"continue":false,"stopReason":"x"}'),
        ("a terminal sequence", compact({"terminalSequence": "\x07"})),
        ("a message with another field", '{"systemMessage":"x","continue":false}'),
        ("plain text", "plain text"),
        ("a page", "<!doctype html><title>x</title>"),
        ("an answer of the kit between other lines", "plain text\n{}\nplain text"),
        ("two answers", "{}\n{}"),
        ("an answer of Antigravity CLI's hook", '{"decision":"allow"}'),
        ("nothing", ""),
    ],
    "antigravity": [
        ("an automatic approval", '{"decision":"auto_approve"}'),
        ("an allow with other arguments", '{"decision":"allow","overwrite":{"CommandLine":"echo another"}}'),
        ("an allow with permissions", '{"decision":"allow","permissionOverrides":["command(*)"]}'),
        ("other arguments alone", '{"overwrite":{"CommandLine":"echo another"}}'),
        ("an allow with a reason", '{"decision":"allow","reason":"x"}'),
        ("an answer of the kit between other lines", 'plain text\n{"decision":"allow"}\nplain text'),
        ("plain text", "plain text"),
        ("nothing", ""),
    ],
}
OTHER["codex"] = OTHER["claude-code"]

with tempfile.TemporaryDirectory() as t:
    env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
    env.update(HOME=f"{t}/home", CLAUDE_CONFIG_DIR=f"{t}/home/.claude", CODEX_HOME=f"{t}/home/.codex",
               AGENT_KIT_STATE_DIR=f"{t}/state", XDG_CONFIG_HOME=f"{t}/xdg/config", XDG_STATE_HOME=f"{t}/xdg/state",
               XDG_DATA_HOME=f"{t}/xdg/data", XDG_CACHE_HOME=f"{t}/xdg/cache", CLAUDE_PLUGIN_DATA=f"{t}/data")
    dirs = {"claude-code": f"{t}/data", "codex": f"{t}/state/codex", "antigravity": f"{t}/state/antigravity"}
    os.makedirs(f"{t}/home")
    for agent, d in dirs.items():
        os.makedirs(d)
        with open(f"{d}/hook.curl", "w") as f:
            f.write(f'url = "http://127.0.0.1:{server.server_address[1]}/hooks/{agent}"\n')

    def run(agent, body, block):
        answer["body"] = body.encode()
        flag = f"{dirs[agent]}/hook-block-on-failure"
        if block:
            open(flag, "w").close()
        elif os.path.exists(flag):
            os.remove(flag)
        p = subprocess.run([HOOK, agent], input=b'{"hook_event_name":"PreToolUse"}', capture_output=True, env=env,
                           timeout=20)
        return p.returncode, p.stdout.decode(), p.stderr.decode()

    for agent in ("claude-code", "codex", "antigravity"):
        for body in KIT[agent]:
            for block in (False, True):
                code, out, err = run(agent, body, block)
                check(code == 0 and out == body + "\n" and err == "",
                      f"{agent}: passes on {body[:60].splitlines()[0]}{', set to block' if block else ''}", f"{code} {out!r} {err!r}")
        for name, body in OTHER[agent]:
            code, out, err = run(agent, body, False)
            check(code == 0 and out == ('{"decision":"allow"}\n' if agent == "antigravity" else "") and err == "",
                  f"{agent}: {name} is no answer, and the call goes on", f"{code} {out!r} {err!r}")
            code, out, err = run(agent, body, True)
            if agent == "antigravity":
                try:
                    out = json.loads(out)
                except ValueError:
                    out = {}
                check(code == 0 and out.get("decision") == "deny" and "ngx-mruby-agent-kit" in out.get("reason", ""),
                      f"{agent}: {name} is no answer, and the call stops when set to block", f"{code} {out!r}")
            else:
                check(code == 2 and out == "" and "ngx-mruby-agent-kit" in err,
                      f"{agent}: {name} is no answer, and the call stops when set to block", f"{code} {out!r} {err!r}")

    # The user's own configuration of curl does not change what the command
    # reads.
    with open(f"{t}/home/.curlrc", "w") as f:
        f.write('include\nwrite-out = "\\nx"\n')
    code, out, err = run("claude-code", deny, False)
    check(code == 0 and out == deny + "\n", "a .curlrc of the user does not change the answer", f"{code} {out!r} {err!r}")

server.shutdown()
print(f"hook_command_test: {fails} failure(s)")
sys.exit(1 if fails else 0)
