"""Points an agent at the local proxy, and undoes it.

    agent_settings.py claude-code plan  [--project DIR] [--port N]
    agent_settings.py claude-code apply --yes [--project DIR] [--port N]
    agent_settings.py claude-code undo  [--project DIR] [--force]
    agent_settings.py codex plan  [--port N]
    agent_settings.py codex apply --yes [--port N]
    agent_settings.py codex undo  [--force]
    agent_settings.py claude-code-subscription plan  [--data-dir DIR] [--port N] [--block-on-failure]
    agent_settings.py claude-code-subscription apply --yes --data-dir DIR [--port N] [--block-on-failure]
    agent_settings.py claude-code-subscription undo  [--data-dir DIR] [--force]
    agent_settings.py antigravity plan  [--port N]
    agent_settings.py antigravity apply --yes [--port N]
    agent_settings.py antigravity undo  [--force]
    agent_settings.py antigravity-hooks plan  [--port N] [--block-on-failure]
    agent_settings.py antigravity-hooks apply --yes [--port N] [--block-on-failure]
    agent_settings.py antigravity-hooks undo

plan prints the files that apply would change and the exact lines it would
add, and changes nothing. apply writes them, only with --yes: the setup
skills run it after the user has read the plan and agreed. Before the
first write to a file, apply keeps a copy of it (or the fact that it did
not exist) in the state directory of the kit, with what it added.

undo checks every file first and changes nothing when one of them cannot
be undone. Then, for each file:
- when the file is still what apply wrote, it puts the copy back, byte for
  byte, or removes the file (and the directories) that apply created;
- when the file changed after apply, as the agents' own settings files do
  in normal use (Claude Code saves permission grants in
  settings.local.json, Codex saves trusted projects in config.toml), it
  removes only what apply added and keeps the other changes: the key
  env.ANTHROPIC_BASE_URL when it still has the value that apply wrote, or
  the block that apply appended to config.toml, when it is still there
  unchanged. It refuses when what apply added was itself edited, and
  --force then puts the copy back, discarding the later changes.
A file that is a symbolic link stays a link: apply and undo write the file
it points to.

Claude Code: env.ANTHROPIC_BASE_URL in .claude/settings.local.json of the
project (Claude Code reads the env block of its settings files).

Codex: a provider [model_providers.ngx_mruby_agent_kit] appended to
config.toml in CODEX_HOME (~/.codex by default), with base_url, env_key
OPENAI_API_KEY and wire_api "responses", and a profile file
agent-kit.config.toml beside it that selects the provider, so that
`codex --profile agent-kit` uses the proxy and plain `codex` does not.

Claude Code, subscription track: the telemetry variables in the env block
of the user's settings (settings.json in CLAUDE_CONFIG_DIR, ~/.claude by
default; Claude Code ignores them in a project's settings), which send its
OpenTelemetry events as OTLP/HTTP JSON to the local ngx_mruby. Apply also
writes hook.curl, the URL of the hook endpoint and the hook token of
kit.env, into the plugin's data directory (mode 600), where the plugin's
hook command reads it, and hook-block-on-failure beside it when the user
chose to block tool calls and prompts while the proxy does not answer.
The plan never shows the token. Undo removes the variables as above, and
the two files.

Antigravity CLI, API key track: "modelProvider": "gemini" in the CLI's
settings (~/.gemini/antigravity-cli/settings.json), which makes the CLI
use the Gemini API key in GEMINI_API_KEY. A plugin cannot set it. The plan
also prints the two variables that the user sets in the shell that starts
the CLI, GEMINI_API_KEY and GOOGLE_GEMINI_BASE_URL (pointing at the kit):
the setup writes no shell file and never sees the key. Undo removes the
key that apply added, byte for byte when nothing else changed the file.

Antigravity CLI, hooks: apply writes hook.curl, the URL of the hook
endpoint and the hook token of kit.env, into the directory antigravity of
the state directory (mode 600), where bin/agent-kit-hook reads it, and
hook-block-on-failure beside it when the user chose to block tool calls
while the proxy does not answer. The plugin's hook itself (hooks.json) is
installed with the plugin. Undo removes the two files.

The state directory is $AGENT_KIT_STATE_DIR, or
${XDG_STATE_HOME:-~/.local/state}/ngx-mruby-agent-kit. No key or token is
read or written by this script, except the kit's own hook token, which
apply copies from kit.env into the plugin's data directory.
"""
import argparse
import difflib
import hashlib
import json
import os
import stat
import sys

DEFAULT_PORT = 18420
CODEX_PROVIDER = "ngx_mruby_agent_kit"
CODEX_PROFILE = "agent-kit"


def state_dir():
    d = os.environ.get("AGENT_KIT_STATE_DIR")
    if not d:
        base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
        d = os.path.join(base, "ngx-mruby-agent-kit")
    return d


def record_paths(path):
    key = hashlib.sha256(os.path.abspath(path).encode()).hexdigest()[:32]
    d = os.path.join(state_dir(), "records")
    return d, os.path.join(d, key + ".json"), os.path.join(d, key + ".orig")


def read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write_file(path, data, mode=None):
    """Writes data to path, or to the file that path links to, so that a
    symbolic link stays a link. A new file is written in place of the old
    one in one step (a temporary file and a rename)."""
    target = os.path.realpath(path)
    tmp = target + ".agent-kit.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, target)


def remove_file(path):
    os.remove(os.path.realpath(path) if os.path.islink(path) and os.path.exists(path) else path)


def missing_dirs(path):
    """The directories above path that do not exist, the outermost first."""
    out = []
    d = os.path.dirname(os.path.abspath(path))
    while not os.path.isdir(d):
        out.append(d)
        d = os.path.dirname(d)
    return list(reversed(out))


def apply_change(path, new, added):
    """Writes new to path, after keeping what was there before. added says
    what apply adds, so that undo can remove only that."""
    rec_dir, rec_json, rec_orig = record_paths(path)
    old = read_bytes(path)
    if os.path.exists(rec_json):
        rec = json.load(open(rec_json))
        if old is None or sha(old) != rec["applied_sha256"]:
            sys.exit(f"{path} was changed after the last apply; run undo first")
    else:
        os.makedirs(rec_dir, mode=0o700, exist_ok=True)
        rec = {"path": os.path.abspath(path), "existed": old is not None, "created_dirs": missing_dirs(path)}
        if old is not None:
            rec["mode"] = stat.S_IMODE(os.stat(path).st_mode)
            write_file(rec_orig, old, 0o600)
    for d in rec["created_dirs"]:
        os.makedirs(d, exist_ok=True)
    mode = rec.get("mode")
    write_file(path, new, mode if mode is not None else 0o644)
    rec["applied_sha256"] = sha(new)
    rec["added"] = added
    with open(rec_json + ".tmp", "w") as f:
        json.dump(rec, f)
    os.replace(rec_json + ".tmp", rec_json)


def applied(path):
    """True when apply wrote path and it has not changed since."""
    _, rec_json, _ = record_paths(path)
    if not os.path.exists(rec_json):
        return False
    now = read_bytes(path)
    return now is not None and sha(now) == json.load(open(rec_json))["applied_sha256"]


def plan_undo(path, force):
    """What undo would do to path, without doing it: (action, data, note).
    action is None (nothing to undo), "restore", "remove", "edit" or
    "forget" (only the record goes, the file stays); it
    exits with a message when the file cannot be undone."""
    _, rec_json, rec_orig = record_paths(path)
    if not os.path.exists(rec_json):
        return None, None, f"{path}: nothing to undo"
    rec = json.load(open(rec_json))
    now = read_bytes(path)
    if force or (now is not None and sha(now) == rec["applied_sha256"]):
        if rec["existed"]:
            return "restore", read_bytes(rec_orig), f"{path}: restored byte for byte as it was before apply"
        return "remove", None, f"{path}: removed (it did not exist before apply)"
    if now is None:
        sys.exit(f"{path} was removed after apply; nothing of it to undo. Run undo --force to forget the record.")
    if json_key_removed(now, rec["added"]):
        # The key that apply added was removed after apply (Antigravity CLI
        # prints this step for going back to the Google sign-in): nothing
        # of apply is left, so undo forgets the record and keeps the file.
        if not rec["existed"] and now.strip() in (b"", b"{}"):
            return "remove", None, f"{path}: removed (it did not exist before apply, and holds nothing else)"
        return "forget", None, (f"{path}: {rec['added']['key']} was removed after apply, so nothing of apply is "
                                "left; the file is kept as it is")
    edited = remove_added(path, now, rec["added"])
    if edited is None:
        sys.exit(f"{path}: what apply added was changed after apply, so undo cannot tell it apart. "
                 "Run undo --force to restore the copy kept before apply, discarding the later changes.")
    if not rec["existed"] and edited.strip() in (b"", b"{}"):
        return "remove", None, f"{path}: removed (it did not exist before apply, and holds nothing else)"
    return "edit", edited, f"{path}: removed what apply added; the changes made after apply are kept"


def json_key_removed(now, added):
    """True when added is a json-key and now is a JSON object without that key."""
    if added.get("kind") != "json-key":
        return False
    try:
        data = json.loads(now.decode("utf-8-sig"))
    except ValueError:
        return False
    return isinstance(data, dict) and added["key"] not in data


def remove_added(path, now, added):
    """now without what apply added, or None when that was edited."""
    if added["kind"] == "json-env":
        try:
            data = json.loads(now)
        except ValueError:
            return None
        env = data.get("env") if isinstance(data, dict) else None
        if not isinstance(env, dict) or env.get(added["key"]) != added["value"]:
            return None
        del env[added["key"]]
        if added["created_env"] and not env:
            del data["env"]
        return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()
    if added["kind"] == "json-env-keys":
        try:
            data = json.loads(now)
        except ValueError:
            return None
        env = data.get("env") if isinstance(data, dict) else None
        if not isinstance(env, dict) or any(env.get(k) != v for k, v in added["values"].items()):
            return None
        for k in added["values"]:
            del env[k]
        if added["created_env"] and not env:
            del data["env"]
        return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()
    if added["kind"] == "json-key":
        try:
            data = json.loads(now.decode("utf-8-sig"))
        except ValueError:
            return None
        if not isinstance(data, dict) or data.get(added["key"]) != added["value"]:
            return None
        del data[added["key"]]
        return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()
    if added["kind"] == "append":
        block = added["bytes"].encode()
        if now.count(block) != 1:
            return None
        return now.replace(block, b"", 1)
    return None  # "whole": the whole file is apply's, and it was edited


def do_undo(path, action, data, force):
    _, rec_json, rec_orig = record_paths(path)
    rec = json.load(open(rec_json))
    if action == "restore":
        write_file(path, data, rec["mode"])
    elif action == "remove":
        if os.path.lexists(path):
            remove_file(path)
        for d in reversed(rec["created_dirs"]):
            try:
                os.rmdir(d)
            except OSError:
                pass
    elif action == "edit":
        write_file(path, data, stat.S_IMODE(os.stat(path).st_mode))
    if os.path.exists(rec_orig):
        os.remove(rec_orig)
    os.remove(rec_json)


def undo(paths, force):
    plans = [(p,) + plan_undo(p, force) for p in paths]  # every file is checked before any change
    for path, action, data, note in plans:
        if action:
            do_undo(path, action, data, force)
        print(note)


def show_plan(path, old, new):
    if old is None:
        print(f"{path} does not exist; apply creates it with:")
        sys.stdout.write("".join("+ " + l for l in new.decode().splitlines(True)))
    else:
        print(f"{path}: apply changes these lines:")
        diff = difflib.unified_diff(old.decode().splitlines(True), new.decode().splitlines(True),
                                    "before", "after", n=1)
        sys.stdout.write("".join(diff))
    if not new.endswith(b"\n"):
        print()


# Claude Code ---------------------------------------------------------------

def claude_path(project):
    return os.path.join(os.path.abspath(project), ".claude", "settings.local.json")


def claude_new(path, port):
    old = read_bytes(path)
    data = {}
    if old is not None and old.strip():
        try:
            data = json.loads(old)
        except ValueError:
            sys.exit(f"{path} is not valid JSON; fix it before running setup")
        if not isinstance(data, dict):
            sys.exit(f"{path} does not hold a JSON object")
    env = data.get("env")
    created_env = env is None
    if env is None:
        env = {}
    if not isinstance(env, dict):
        sys.exit(f"env in {path} is not an object")
    if "ANTHROPIC_BASE_URL" in env:
        sys.exit(f"{path} already sets ANTHROPIC_BASE_URL ({env['ANTHROPIC_BASE_URL']}); "
                 "remove it, or run undo if an earlier setup wrote it")
    value = f"http://127.0.0.1:{port}"
    env["ANTHROPIC_BASE_URL"] = value
    data["env"] = env
    added = {"kind": "json-env", "key": "ANTHROPIC_BASE_URL", "value": value, "created_env": created_env}
    return old, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode(), added


# Claude Code, subscription track ------------------------------------------

# Variables that apply refuses to override: its own, and the endpoint of all
# signals, which a collector of the user's may use (the logs variable of
# apply would take the logs away from it).
TELEMETRY_CONFLICTS = ["OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_LOGS_HEADERS"]


def claude_user_settings():
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    return os.path.join(base, "settings.json")


def telemetry_values(port):
    return {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "OTEL_LOGS_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_LOGS_PROTOCOL": "http/json",
        "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": f"http://127.0.0.1:{port}/otlp/v1/logs",
    }


def telemetry_new(path, port):
    old = read_bytes(path)
    data = {}
    if old is not None and old.strip():
        try:
            data = json.loads(old)
        except ValueError:
            sys.exit(f"{path} is not valid JSON; fix it before running setup")
        if not isinstance(data, dict):
            sys.exit(f"{path} does not hold a JSON object")
    env = data.get("env")
    created_env = env is None
    if env is None:
        env = {}
    if not isinstance(env, dict):
        sys.exit(f"env in {path} is not an object")
    values = telemetry_values(port)
    taken = [k for k in list(values) + TELEMETRY_CONFLICTS if k in env]
    if taken:
        sys.exit(f"{path} already sets {', '.join(taken)}: Claude Code already exports its telemetry somewhere. "
                 "The setup does not change that; remove them first, or run undo if an earlier setup wrote them")
    env.update(values)
    data["env"] = env
    added = {"kind": "json-env-keys", "values": values, "created_env": created_env}
    return old, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode(), added


def kit_env():
    """The settings of kit.env, which bin/agent-kit-start writes."""
    out = {}
    path = os.path.join(state_dir(), "kit.env")
    try:
        with open(path) as f:
            for line in f:
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.rstrip("\n").split("=", 1)
                    out[k.strip()] = v
    except FileNotFoundError:
        pass
    return out


def hook_files(data_dir):
    return os.path.join(data_dir, "hook.curl"), os.path.join(data_dir, "hook-block-on-failure")


def write_hook_files(data_dir, port, block, endpoint="claude-code"):
    token = kit_env().get("AGENT_KIT_HOOK_TOKEN", "")
    if len(token) < 16:
        sys.exit("kit.env has no AGENT_KIT_HOOK_TOKEN: run agent-kit-start first, which adds it")
    os.makedirs(data_dir, mode=0o700, exist_ok=True)
    conf, block_file = hook_files(data_dir)
    body = ("# Written by the setup of ngx-mruby-agent-kit: the hook endpoint and the hook\n"
            "# token for bin/agent-kit-hook. Keep it private; the undo removes it.\n"
            f'url = "http://127.0.0.1:{port}/hooks/{endpoint}"\n'
            f'header = "Authorization: Bearer {token}"\n').encode()
    write_file(conf, body, 0o600)
    if block:
        write_file(block_file, b"", 0o600)
    elif os.path.lexists(block_file):
        os.remove(block_file)


def remove_hook_files(data_dir):
    for path in hook_files(data_dir):
        if os.path.lexists(path):
            os.remove(path)
            print(f"{path}: removed")


# Antigravity CLI ------------------------------------------------------------

def antigravity_settings():
    return os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "settings.json")


def antigravity_hook_dir():
    return os.path.join(state_dir(), "antigravity")


def antigravity_new(path):
    """(old, new, added) for modelProvider, or None when the file already
    has "modelProvider": "gemini" (set before, not by apply)."""
    old = read_bytes(path)
    data = {}
    if old is not None and old.strip():
        try:
            data = json.loads(old.decode("utf-8-sig"))
        except ValueError:
            sys.exit(f"{path} is not valid JSON; fix it before running setup")
        if not isinstance(data, dict):
            sys.exit(f"{path} does not hold a JSON object")
    if "modelProvider" in data:
        if data["modelProvider"] == "gemini":
            return None
        sys.exit(f"{path} sets modelProvider to {json.dumps(data['modelProvider'])}; the setup changes no other value. "
                 "Antigravity CLI accepts only \"gemini\" there")
    data["modelProvider"] = "gemini"
    added = {"kind": "json-key", "key": "modelProvider", "value": "gemini"}
    return old, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode(), added


def antigravity_shell(port):
    return (
        "\nThe setup writes no key and no shell file. In the shell that starts the CLI (or your shell's profile),\n"
        "set these two yourself; the kit never sees the key outside its requests:\n\n"
        "  export GEMINI_API_KEY=<your Gemini API key>\n"
        f"  export GOOGLE_GEMINI_BASE_URL=http://127.0.0.1:{port}\n\n"
        "With \"modelProvider\": \"gemini\", every session of the CLI uses the key in GEMINI_API_KEY, billed per\n"
        "token, instead of the Google sign-in; a session without GOOGLE_GEMINI_BASE_URL sends its requests to the\n"
        "Gemini API directly. The CLI does not start in a shell without GEMINI_API_KEY: it exits, reporting that\n"
        "the key is not set, also when you want only the hooks or your Google sign-in. To sign in again,\n"
        "run agent-kit-connect antigravity undo, which removes modelProvider, and restart the CLI.\n"
    )


# Codex ---------------------------------------------------------------------

def codex_home():
    return os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")


def codex_paths():
    home = codex_home()
    return os.path.join(home, "config.toml"), os.path.join(home, CODEX_PROFILE + ".config.toml")


def codex_new(port):
    config, profile = codex_paths()
    old = read_bytes(config)
    if old is not None and f"[model_providers.{CODEX_PROVIDER}]".encode() in old:
        sys.exit(f"{config} already has [model_providers.{CODEX_PROVIDER}]; run undo first")
    base = old if old is not None else b""
    if base and not base.endswith(b"\n"):
        base += b"\n"  # the last line of the file gets its newline; undo leaves it
    appended = "\n" if base else ""
    appended += (
        "# Added by ngx-mruby-agent-kit setup; its undo removes this block.\n"
        f"[model_providers.{CODEX_PROVIDER}]\n"
        'name = "ngx-mruby-agent-kit local proxy"\n'
        f'base_url = "http://127.0.0.1:{port}/v1"\n'
        'env_key = "OPENAI_API_KEY"\n'
        'wire_api = "responses"\n'
    )
    new_config = base + appended.encode()
    old_profile = read_bytes(profile)
    new_profile = (
        "# Added by ngx-mruby-agent-kit setup: `codex --profile agent-kit` sends the\n"
        "# model requests through the local proxy. Its undo removes this file.\n"
        f'model_provider = "{CODEX_PROVIDER}"\n'
    ).encode()
    return [(config, old, new_config, {"kind": "append", "bytes": appended}),
            (profile, old_profile, new_profile, {"kind": "whole"})]


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("agent", choices=["claude-code", "codex", "claude-code-subscription", "antigravity",
                                     "antigravity-hooks"])
    p.add_argument("action", choices=["plan", "apply", "undo"])
    p.add_argument("--project", default=os.getcwd(), help="the project of Claude Code (default: this directory)")
    p.add_argument("--port", type=int, default=int(os.environ.get("AGENT_KIT_PORT") or DEFAULT_PORT))
    p.add_argument("--yes", action="store_true", help="apply: the user has agreed to the plan")
    p.add_argument("--force", action="store_true", help="undo: restore the copy even if the file changed after apply")
    p.add_argument("--data-dir", help="claude-code-subscription: the plugin's data directory (CLAUDE_PLUGIN_DATA)")
    p.add_argument("--block-on-failure", action="store_true",
                   help="claude-code-subscription, antigravity-hooks: stop tool calls (and Claude Code's prompts) "
                        "while the proxy does not answer")
    a = p.parse_args()

    if a.agent == "antigravity":
        path = antigravity_settings()
        if a.action == "undo":
            undo([path], a.force)
            print("Unset GOOGLE_GEMINI_BASE_URL in the shell (and GEMINI_API_KEY, if you set it only for the kit).")
            return
        if applied(path):
            print(f"{path}: already set up; nothing to change")
            print(antigravity_shell(a.port), end="")
            return
        change = antigravity_new(path)
        if change is None:
            print(f"{path} already has \"modelProvider\": \"gemini\"; the setup writes nothing there.")
            print(antigravity_shell(a.port), end="")
            return
        old, new, added = change
        if a.action == "plan" or not a.yes:
            show_plan(path, old, new)
            print(antigravity_shell(a.port), end="")
            if a.action == "apply":
                sys.exit("apply needs --yes, after the user has agreed to the plan above")
            return
        apply_change(path, new, added)
        print(f"{path}: written. Antigravity CLI reads it when it starts.")
        print(antigravity_shell(a.port), end="")
        return

    if a.agent == "antigravity-hooks":
        where = antigravity_hook_dir()
        if a.action == "undo":
            remove_hook_files(where)
            print("The plugin's hook now lets every tool call go on; uninstall the plugin to remove it.")
            return
        failure = "stop the tool call" if a.block_on_failure else "let the tool call go on"
        if a.action == "plan" or not a.yes:
            print(f"Apply writes {os.path.join(where, 'hook.curl')} (mode 600): the URL "
                  f"http://127.0.0.1:{a.port}/hooks/antigravity and the hook token of kit.env, which is not shown "
                  f"here. It changes no settings of Antigravity CLI: the plugin's PreToolUse hook (hooks.json) is "
                  f"installed with the plugin. When the proxy does not answer the hook within 3 seconds, the hook "
                  f"will {failure}.")
            if a.action == "apply":
                sys.exit("apply needs --yes, after the user has agreed to the plan above")
            return
        write_hook_files(where, a.port, a.block_on_failure, "antigravity")
        print(f"{os.path.join(where, 'hook.curl')}: written (mode 600)")
        return

    if a.agent == "claude-code-subscription":
        path = claude_user_settings()
        if a.action == "undo":
            undo([path], a.force)
            if a.data_dir:
                remove_hook_files(a.data_dir)
            return
        if a.action == "apply" and not a.data_dir:
            sys.exit("apply needs --data-dir, the plugin's data directory")
        failure = "stop the tool call or the prompt" if a.block_on_failure else "let the tool call or the prompt go on"
        if a.action == "apply" and a.yes and len(kit_env().get("AGENT_KIT_HOOK_TOKEN", "")) < 16:
            sys.exit("kit.env has no AGENT_KIT_HOOK_TOKEN: run agent-kit-start first, which adds it")
        if applied(path):
            print(f"{path}: already set up; nothing to change")
        else:
            old, new, added = telemetry_new(path, a.port)
            if a.action == "plan" or not a.yes:
                show_plan(path, old, new)
            else:
                apply_change(path, new, added)
                print(f"{path}: written. Claude Code reads it when its next session starts.")
        where = a.data_dir or "the plugin's data directory"
        if a.action == "plan" or not a.yes:
            print(f"\nApply also writes {os.path.join(where, 'hook.curl')} (mode 600): the URL "
                  f"http://127.0.0.1:{a.port}/hooks/claude-code and the hook token of kit.env, which is not shown "
                  f"here. When the proxy does not answer a hook within 3 seconds, the hook will {failure}.")
            shell = [k for k in list(telemetry_values(a.port)) + TELEMETRY_CONFLICTS if k in os.environ]
            if shell:
                print(f"\nNote: this shell sets {', '.join(shell)}; a Claude Code started from it may use those values.")
            if a.action == "apply":
                sys.exit("apply needs --yes, after the user has agreed to the plan above")
            return
        write_hook_files(a.data_dir, a.port, a.block_on_failure)
        print(f"{os.path.join(a.data_dir, 'hook.curl')}: written (mode 600)")
        return

    if a.agent == "claude-code":
        path = claude_path(a.project)
        if a.action == "undo":
            undo([path], a.force)
            return
        if applied(path):
            print(f"{path}: already set up; nothing to change")
            return
        old, new, added = claude_new(path, a.port)
        if a.action == "plan" or not a.yes:
            show_plan(path, old, new)
            if a.action == "apply":
                sys.exit("apply needs --yes, after the user has agreed to the plan above")
            return
        apply_change(path, new, added)
        print(f"{path}: written. Claude Code reads it when its next session starts.")
        return

    config, profile = codex_paths()
    if a.action == "undo":
        undo([profile, config], a.force)
        return
    if applied(config) and applied(profile):
        print(f"{config} and {profile}: already set up; nothing to change")
        return
    changes = codex_new(a.port)
    if a.action == "plan" or not a.yes:
        for path, old, new, _ in changes:
            show_plan(path, old, new)
        if a.action == "apply":
            sys.exit("apply needs --yes, after the user has agreed to the plan above")
        return
    for path, _, new, added in changes:
        apply_change(path, new, added)
        print(f"{path}: written")
    print(f"Start Codex with `codex --profile {CODEX_PROFILE}` to use the proxy.")


if __name__ == "__main__":
    main()
