"""Points an agent at the local proxy, and undoes it.

    agent_settings.py claude-code plan  [--project DIR] [--port N] [--outside-project]
    agent_settings.py claude-code apply --yes [--project DIR] [--port N] [--outside-project]
    agent_settings.py claude-code undo  [--project DIR] [--force] [--outside-project]
    agent_settings.py codex plan  [--port N]
    agent_settings.py codex apply --yes [--port N]
    agent_settings.py codex undo  [--force]
    agent_settings.py claude-code-subscription plan  [--data-dir DIR] [--port N] [--block-on-failure] [--plan-usage]
    agent_settings.py claude-code-subscription apply --yes --data-dir DIR [--port N] [--block-on-failure] [--plan-usage]
    agent_settings.py claude-code-subscription undo  [--data-dir DIR] [--force]
    agent_settings.py codex-subscription plan  [--port N] [--block-on-failure]
    agent_settings.py codex-subscription apply --yes [--port N] [--block-on-failure]
    agent_settings.py codex-subscription undo  [--force]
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
it points to, and the plan names that file. The settings file of a project
is changed only when its real place is inside the project: a repository can
hold links, and a link must not decide which other file of the user a setup
writes. --outside-project goes on with a file outside it, after the user
has seen its name and agreed; undo of such a file needs no option as long
as the link leads to the file that apply wrote.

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

Claude Code, plan usage (--plan-usage, an option of the subscription
setup): statusLine in the same settings file points at the wrapper
bin/agent-kit-statusline, which apply copies into the plugin's data
directory as statusline. A status line command that was there before
becomes the wrapper's argument, so that its output stays; padding,
refreshInterval and the other keys of statusLine stay as they were. Undo
puts statusLine back as it was (or removes it) and removes the copy.

Codex, subscription track: an otlp-http log exporter with protocol json to
the local ngx_mruby, as the key exporter of [otel] in config.toml of
CODEX_HOME (Codex ignores [otel] in a project's .codex/config.toml). When
config.toml has an [otel] table, apply adds the line under its header;
otherwise it appends the table. It refuses a config.toml whose [otel]
already names an exporter, or that sets otel in another form than an
[otel] table. Apply also writes hook.curl (and hook-block-on-failure when
chosen) into the directory codex of the state directory, where the hook
command of the Codex plugin reads it. Undo removes the line or the table,
byte for byte when nothing else changed config.toml, and the two files.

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

Each setup keeps its own record of a file that two setups change, and
undo of one keeps the change of the other. undo --force of a Codex setup
while the other one is set up too undoes both, back to the copy of
config.toml kept before the first of them.

plan shows only what apply adds, never the lines around it or the values
of the file, which may hold the user's keys and tokens.

The state directory is $AGENT_KIT_STATE_DIR, or
${XDG_STATE_HOME:-~/.local/state}/ngx-mruby-agent-kit. No key or token is
read or written by this script, except the kit's own hook token, which
apply copies from kit.env into hook.curl.
"""
import argparse
import hashlib
import json
import os
import re
import shlex
import stat
import sys
import tempfile

DEFAULT_PORT = 18420
CODEX_PROVIDER = "ngx_mruby_agent_kit"
CODEX_PROFILE = "agent-kit"
# The tags of the records of the setups that share a file with another.
TAG_PLAN_USAGE = "claude-code-plan-usage"
TAG_CODEX_OTEL = "codex-subscription"


def state_dir():
    d = os.environ.get("AGENT_KIT_STATE_DIR")
    if not d:
        base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
        d = os.path.join(base, "ngx-mruby-agent-kit")
    return d


def record_paths(path, tag=None):
    """The record of one setup's change of path. Two setups may change the
    same file (Codex's config.toml takes the provider of the API key track
    and the [otel] exporter of the subscription track; Claude Code's user
    settings take the telemetry variables and the status line): each keeps
    a record of its own, under its tag. The first setups have no tag."""
    name = os.path.abspath(path) if tag is None else os.path.abspath(path) + "\0" + tag
    key = hashlib.sha256(name.encode()).hexdigest()[:32]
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


def write_file(path, data, mode):
    """Writes data to path, or to the file that path links to, so that a
    symbolic link stays a link. The content goes into a new file beside it,
    with a name that no file had and that only the user can read, which gets
    mode when it is complete and then takes the place of the old one in one
    step."""
    target = os.path.realpath(path)
    fd, tmp = tempfile.mkstemp(prefix=".agent-kit-", suffix=".tmp", dir=os.path.dirname(target))
    try:
        with open(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(), mode)
        os.replace(tmp, target)
    except BaseException:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        raise


def remove_file(path):
    os.remove(os.path.realpath(path) if os.path.islink(path) and os.path.exists(path) else path)


def real_place(path, base=None):
    """Where path really is, when a symbolic link leads there: path itself,
    or a directory between base and path, is a link. None otherwise. The
    links above base (by default the directory of path) do not count."""
    base = base or os.path.dirname(os.path.abspath(path))
    real = os.path.realpath(path)
    return None if real == os.path.join(os.path.realpath(base), os.path.relpath(path, base)) else real


def check_place(path, project, allowed, record=None):
    """Stops when path, a file of the project, is really outside it, unless
    the user has allowed that, or record (the record of an apply that undo
    reads) says that this is the file that apply wrote."""
    real, root = os.path.realpath(path), os.path.realpath(project)
    if allowed or real.startswith(root.rstrip(os.sep) + os.sep):
        return
    if record is not None and record.get("target") == real:
        return
    if record is not None:
        was = f", and apply wrote {record['target']}" if record.get("target") else ""
        sys.exit(f"{path} is really {real} (a symbolic link leads there), which is outside the project {project}{was}. "
                 "Undo changed nothing. If this is the file to change, run undo with --outside-project")
    sys.exit(f"{path} is really {real} (a symbolic link leads there), which is outside the project {project}. The "
             "setup changes only files inside the project, so it changed nothing. If this is the file to change, add "
             "--outside-project; otherwise put a file of the project in the place of the link")


def missing_dirs(path):
    """The directories above path that do not exist, the outermost first."""
    out = []
    d = os.path.dirname(os.path.abspath(path))
    while not os.path.isdir(d):
        out.append(d)
        d = os.path.dirname(d)
    return list(reversed(out))


def apply_change(path, new, added, tag=None):
    """Writes new to path, after keeping what was there before. added says
    what apply adds, so that undo can remove only that."""
    rec_dir, rec_json, rec_orig = record_paths(path, tag)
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
    rec["target"] = os.path.realpath(path)
    rec["applied_sha256"] = sha(new)
    rec["added"] = added
    write_file(rec_json, json.dumps(rec).encode(), 0o600)


def recorded(path, tag=None):
    """True when a setup of this tag changed path and was not undone."""
    return os.path.exists(record_paths(path, tag)[1])


def applied(path, tag=None):
    """True when apply wrote path and it has not changed since."""
    _, rec_json, _ = record_paths(path, tag)
    if not os.path.exists(rec_json):
        return False
    now = read_bytes(path)
    return now is not None and sha(now) == json.load(open(rec_json))["applied_sha256"]


def plan_undo(path, force, tag=None, now=False):
    """What undo would do to path, without doing it: (action, data, note).
    action is None (nothing to undo), "restore", "remove", "edit" or
    "forget" (only the record goes, the file stays); it exits with a
    message when the file cannot be undone. now is the content to undo
    from, when an earlier undo of the same run changes the file first
    (None: the file would not exist); by default, the file's."""
    _, rec_json, rec_orig = record_paths(path, tag)
    if not os.path.exists(rec_json):
        return None, None, f"{path}: nothing to undo"
    rec = json.load(open(rec_json))
    if now is False:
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
        if added.get("previous") is None:
            del data[added["key"]]
        else:
            data[added["key"]] = added["previous"]
        return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()
    if added["kind"] in ("append", "insert"):
        block = added["bytes"].encode()
        if now.count(block) != 1:
            return None
        return now.replace(block, b"", 1)
    if added["kind"] == "append-table":
        # A table that apply appended. Lines that were added under it after
        # apply would move to the table above it without it, so undo
        # refuses then.
        block = added["bytes"].encode()
        if now.count(block) != 1:
            return None
        before, after = now.split(block, 1)
        for line in after.decode().splitlines():
            if line.strip().startswith("["):
                break
            if line.strip() and not line.strip().startswith("#"):
                return None
        return before + after
    return None  # "whole": the whole file is apply's, and it was edited


def do_undo(path, action, data, force, tag=None):
    _, rec_json, rec_orig = record_paths(path, tag)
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


def undo(paths, force, tag=None):
    undo_tagged([(p, tag) for p in paths], force)


def undo_tagged(items, force):
    """Undoes the changes of (path, tag) in order, after checking each. A
    later change of the same file is undone first, so that each restores
    the bytes that the next one found."""
    plans = []
    content = {}  # what each file holds after the undos planned so far
    for p, t in items:  # every file is checked before any change
        now = content[p] if p in content else read_bytes(p)
        plan = plan_undo(p, force, t, now)
        if plan[0] == "remove":
            content[p] = None
        elif plan[0] in ("restore", "edit"):
            content[p] = plan[1]
        plans.append((p, t) + plan)
    for path, tag, action, data, note in plans:
        if action:
            do_undo(path, action, data, force, tag)
        print(note)


def show_plan(path, old, new, added, base=None):
    """Prints what apply adds to path, and nothing else of the file: the
    lines around a change and the values that are there may hold the user's
    keys and tokens (an MCP server's headers in config.toml, an env block in
    settings.json), and the setup skills show this output to the user, which
    puts it in the conversation. added lists the records of the changes, and
    base is the project of a project's file."""
    print_plan(path, old, new, added)
    real = real_place(path, base)
    if real:
        print(f"{path} leads to {real} (a symbolic link): apply writes that file, and the link stays.")


def print_plan(path, old, new, added):
    if all(a["kind"] == "whole" for a in added):
        # A file that is the kit's own: its whole content.
        print(f"{path} does not exist; apply creates it with:" if old is None else
              f"{path}: apply writes it with:")
        out = ["+ " + l for l in new.decode().splitlines(True)]
        sys.stdout.write("".join(out))
        if out and not out[-1].endswith("\n"):
            print()
        return
    if old is None:
        print(f"{path} does not exist; apply creates it with only these values:")
    else:
        print(f"{path}: apply adds only these lines (the rest of the file is not shown, and stays):")
    for a in added:
        for line in added_lines(a):
            print("+ " + line)
    if any(a["kind"].startswith("json") for a in added) and old is not None and old.strip():
        try:
            same = (json.dumps(json.loads(old.decode("utf-8-sig")), indent=2, ensure_ascii=False) + "\n").encode() == old
        except ValueError:
            same = True
        if not same:
            print("Apply writes the file back as JSON indented by two spaces: its other keys and values stay as "
                  "they are, but its layout changes.")


def added_lines(a):
    """The lines that show one change, without a value of the user's."""
    kind = a["kind"]
    if kind == "json-env":
        return ['in "env": ' + json.dumps({a["key"]: a["value"]}, ensure_ascii=False)[1:-1]]
    if kind == "json-env-keys":
        return ['in "env": ' + json.dumps({k: v}, ensure_ascii=False)[1:-1] for k, v in a["values"].items()]
    if kind == "json-key":
        value = a["value"]
        if a["key"] == "statusLine":
            prev = a.get("previous")
            shown = {"type": "command",
                     "command": (a["wrapper"] + " <the status line command that was there before, as its argument>"
                                 if prev else a["wrapper"])}
            kept = sorted(k for k in (prev or {}) if k not in ("type", "command"))
            line = json.dumps({"statusLine": shown}, ensure_ascii=False)[1:-1]
            return [line] + ([f"(the other keys of statusLine stay: {', '.join(kept)})"] if kept else [])
        return [json.dumps({a["key"]: value}, ensure_ascii=False)[1:-1]]
    if kind in ("append", "append-table"):
        return ["(at the end of the file)"] + [l for l in a["bytes"].splitlines() if l]
    if kind == "insert":
        return ["(under the line [otel])"] + [l for l in a["bytes"].splitlines() if l]
    return []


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


def telemetry_new(path, port, old):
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
    for path in hook_files(data_dir) + (statusline_path(data_dir),):
        if os.path.lexists(path):
            os.remove(path)
            print(f"{path}: removed")


# Claude Code, plan usage ----------------------------------------------------

def statusline_path(data_dir):
    return os.path.join(data_dir, "statusline")


def statusline_new(path, old, data_dir):
    """The settings with statusLine pointing at the wrapper, which keeps the
    command that was there as its argument."""
    data = json.loads(old) if old is not None and old.strip() else {}
    if not isinstance(data, dict):
        sys.exit(f"{path} does not hold a JSON object")
    previous = data.get("statusLine")
    if previous is not None:
        if not isinstance(previous, dict) or previous.get("type") != "command" \
                or not isinstance(previous.get("command"), str):
            sys.exit(f"statusLine in {path} is not a command status line; the setup does not change it")
        if statusline_path(data_dir) in previous["command"]:
            sys.exit(f"statusLine in {path} already runs the kit's status line command; run undo first")
    wrapper = shlex.quote(os.path.abspath(statusline_path(data_dir)))
    value = dict(previous or {})
    value["type"] = "command"
    value["command"] = wrapper + (" " + shlex.quote(previous["command"]) if previous else "")
    data["statusLine"] = value
    added = {"kind": "json-key", "key": "statusLine", "value": value, "previous": previous, "wrapper": wrapper}
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode(), added, previous


# Where an organization's settings files are (the managed settings page of
# Claude Code's documentation); MDM and server-managed settings cannot be
# read from here.
CLAUDE_MANAGED_DIRS = {"darwin": "/Library/Application Support/ClaudeCode", "linux": "/etc/claude-code"}


def json_object(path):
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def statusline_notes(path, user_settings, project):
    """The documented cases in which Claude Code would not run the status
    line command that apply writes to the user's settings, as far as the
    files on this machine show them: a statusLine of a higher level (the
    project's two files, an organization's settings), disableAllHooks
    outside managed settings, and allowManagedHooksOnly."""
    notes = []
    try:
        user = json.loads(user_settings) if user_settings and user_settings.strip() else {}
    except ValueError:
        user = {}
    proj = [os.path.join(os.path.abspath(project), ".claude", n) for n in ("settings.json", "settings.local.json")]
    for f, data in [(path, user if isinstance(user, dict) else {})] + [(f, json_object(f)) for f in proj]:
        if data and data.get("disableAllHooks") is True:
            notes.append(f"{f} sets disableAllHooks to true, so Claude Code runs no status line of the user's "
                         "settings while it is in force; the plan usage would not be sent")
    for f in proj:
        data = json_object(f)
        if data and "statusLine" in data:
            notes.append(f"{f} sets its own statusLine, which takes the place of the user's in that project; "
                         "there, the plan usage would not be sent")
    d = CLAUDE_MANAGED_DIRS.get(sys.platform)
    if d:
        files = [os.path.join(d, "managed-settings.json")]
        try:
            files += sorted(os.path.join(d, "managed-settings.d", n)
                            for n in os.listdir(os.path.join(d, "managed-settings.d")) if n.endswith(".json"))
        except OSError:
            pass
        for f in files:
            data = json_object(f)
            if data and ("statusLine" in data or data.get("allowManagedHooksOnly") is True):
                key = "statusLine" if "statusLine" in data else "allowManagedHooksOnly"
                notes.append(f"the organization's settings ({f}) set {key}, so Claude Code runs only the status "
                             "line of the managed settings; the plan usage would not be sent")
    notes.append("Claude Code runs a status line only in a folder whose workspace trust was accepted, and an "
                 "organization's MDM or server-managed settings, which this setup cannot read, may also set "
                 "statusLine, disableAllHooks or allowManagedHooksOnly")
    return notes


def install_statusline(data_dir):
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "agent-kit-statusline")
    os.makedirs(data_dir, mode=0o700, exist_ok=True)
    write_file(statusline_path(data_dir), read_bytes(src), 0o700)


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


# Codex, subscription track -------------------------------------------------

CODEX_OTEL_COMMENT = "# Added by ngx-mruby-agent-kit setup-subscription; its undo removes this.\n"
TABLE_HEADER = re.compile(r'^\s*\[')
# A TOML key may be bare, in double quotes or in single quotes, and a
# dotted key may have spaces around its dots. Without Python's tomllib
# (before 3.11, as the python3 of macOS), these checks alone decide
# whether config.toml already sets an exporter.
def _key(name):
    return f'(?:{name}|"{name}"|\'{name}\')'


OTEL_HEADER = re.compile(rf'^\s*\[\s*{_key("otel")}\s*\]\s*(#.*)?$')
OTEL_SUBTABLE = re.compile(rf'^\s*\[\[?\s*{_key("otel")}\s*\.\s*({_key("exporter")})?')
OTEL_TOP_KEY = re.compile(rf'^\s*{_key("otel")}\s*[.=]')
EXPORTER_KEY = re.compile(rf'^\s*{_key("exporter")}\s*[.=]')


def codex_hook_dir():
    return os.path.join(state_dir(), "codex")


def codex_otel_line(port):
    return (f'exporter = {{ otlp-http = {{ endpoint = "http://127.0.0.1:{port}/otlp/v1/logs", '
            'protocol = "json" } }\n')


def codex_otel_new(port):
    """config.toml with the log exporter of the kit in [otel]: the bytes,
    and what was added. It reads the file by lines and changes only the
    form that it understands; with Python's tomllib it also checks that the
    result parses and holds the exporter."""
    config, _ = codex_paths()
    old = read_bytes(config)
    text = old.decode() if old is not None else ""
    lines = text.splitlines(keepends=True)
    header = None
    in_otel = False
    top = True
    for i, line in enumerate(lines):
        if TABLE_HEADER.match(line):
            top = False
            in_otel = bool(OTEL_HEADER.match(line))
            if in_otel:
                if header is not None:
                    sys.exit(f"{config} has [otel] twice; fix it before running the setup")
                header = i
            m = OTEL_SUBTABLE.match(line)
            if m and m.group(1):
                sys.exit(f"{config} already sets an exporter of [otel]: Codex already exports its logs somewhere. "
                         "The setup does not change that; remove it first")
            continue
        if top and OTEL_TOP_KEY.match(line):
            sys.exit(f"{config} sets otel with a dotted key or an inline table; the setup changes only an [otel] "
                     "table. Write the lines that the plan shows by hand, or move the settings into an [otel] table")
        if in_otel and EXPORTER_KEY.match(line):
            sys.exit(f"{config} already sets exporter in [otel]: Codex already exports its logs somewhere (or sets "
                     "\"none\"). The setup does not change that; remove it first")
    exporter = codex_otel_line(port)
    if header is not None:
        at = sum(len(l) for l in lines[:header + 1])
        inserted = CODEX_OTEL_COMMENT + exporter
        if not lines[header].endswith("\n"):
            inserted = "\n" + inserted.rstrip("\n")
        new = text[:at] + inserted + text[at:]
        added = {"kind": "insert", "bytes": inserted}
    else:
        base = text
        if base and not base.endswith("\n"):
            base += "\n"  # the last line of the file gets its newline; undo leaves it
        block = ("\n" if base else "") + CODEX_OTEL_COMMENT + "[otel]\n" + exporter
        new = base + block
        added = {"kind": "append-table", "bytes": block}
    try:
        import tomllib
    except ImportError:
        tomllib = None
    if tomllib is not None:
        try:
            parsed = tomllib.loads(new)
        except tomllib.TOMLDecodeError as e:
            sys.exit(f"{config} would not be valid TOML with the exporter added ({e}). Its [otel] may already "
                     "set an exporter in a form that the setup does not read; the setup does not change an "
                     "exporter that is there, and changed nothing. Check [otel] in the file")
        want = {"otlp-http": {"endpoint": f"http://127.0.0.1:{port}/otlp/v1/logs", "protocol": "json"}}
        if parsed.get("otel", {}).get("exporter") != want:
            sys.exit(f"{config}: the exporter would not end up in [otel] as the setup expects; it changed "
                     "nothing. Check [otel] in the file")
    return config, old, new.encode(), added


def applied_before(path, first, second):
    """True when the setup of tag first changed path before the setup of tag
    second: what first added is in the copy that second kept before its
    apply."""
    _, rec_json, rec_orig = record_paths(path, second)
    rec = json.load(open(rec_json))
    first_bytes = json.load(open(record_paths(path, first)[1]))["added"]["bytes"].encode()
    return rec["existed"] and first_bytes in (read_bytes(rec_orig) or b"")


def codex_undo(tag, force):
    """Undoes one of the two Codex setups: the API key track (tag None: the
    provider in config.toml and the profile file) or the subscription track
    (the exporter of [otel] and the hook files). Without --force, each undo
    removes only its own lines and keeps the other's. --force restores the
    copy of config.toml kept before an apply; while the other setup is set
    up too, the copy kept before the earlier of the two would leave the
    other's record naming lines that are gone, and the copy kept before the
    later one would bring back the lines of an undone setup. So --force
    then undoes both, back to the copy kept before the first of them, and
    says so."""
    config, profile = codex_paths()
    other = None if tag == TAG_CODEX_OTEL else TAG_CODEX_OTEL
    both = force and recorded(config, tag) and recorded(config, other)
    if not both:
        if tag is None:
            undo([profile, config], force)
        else:
            undo([config], force, tag)
            remove_hook_files(codex_hook_dir())
        return
    # The later change first, so that the earlier one's copy is the last
    # one written.
    order = [TAG_CODEX_OTEL, None] if applied_before(config, None, TAG_CODEX_OTEL) else [None, TAG_CODEX_OTEL]
    print(f"{config}: both Codex setups changed it (the API key track's provider and the subscription track's "
          "exporter of [otel]), so undo --force undoes both and restores the copy kept before the first of them.")
    undo_tagged([(profile, None)] + [(config, t) for t in order], force)
    remove_hook_files(codex_hook_dir())


def failure_text(block):
    return "stop the tool call or the prompt" if block else "let the tool call or the prompt go on"


def claude_subscription(a):
    path = claude_user_settings()
    if a.action == "undo":
        # The status line first: it was written after the telemetry, so
        # each undo restores the bytes that the next one found.
        undo_tagged([(path, TAG_PLAN_USAGE), (path, None)], a.force)
        if a.data_dir:
            remove_hook_files(a.data_dir)
        return
    if a.action == "apply" and not a.data_dir:
        sys.exit("apply needs --data-dir, the plugin's data directory")
    writing = a.action == "apply" and a.yes
    if writing and len(kit_env().get("AGENT_KIT_HOOK_TOKEN", "")) < 16:
        sys.exit("kit.env has no AGENT_KIT_HOOK_TOKEN: run agent-kit-start first, which adds it")
    where = a.data_dir or "the plugin's data directory"
    first = read_bytes(path)
    current = first
    changes = []
    if recorded(path):
        print(f"{path}: the telemetry variables are set up already")
    else:
        _, new, added = telemetry_new(path, a.port, current)
        changes.append((None, new, added))
        current = new
    previous = None
    if a.plan_usage:
        if recorded(path, TAG_PLAN_USAGE):
            print(f"{path}: the status line of the plan usage is set up already")
        else:
            try:
                new, added, previous = statusline_new(path, current, where)
            except ValueError:
                sys.exit(f"{path} is not valid JSON; fix it before running setup")
            changes.append((TAG_PLAN_USAGE, new, added))
            current = new
    if not writing:
        if changes:
            show_plan(path, first, current, [ad for _, _, ad in changes])
        print(f"\nApply also writes {os.path.join(where, 'hook.curl')} (mode 600): the URL "
              f"http://127.0.0.1:{a.port}/hooks/claude-code and the hook token of kit.env, which is not shown "
              f"here. When the proxy does not answer a hook within 3 seconds, the hook will {failure_text(a.block_on_failure)}.")
        if any(t == TAG_PLAN_USAGE for t, _, _ in changes):
            wrapped = ("runs the status line command that was there before with /bin/sh on the same input and "
                       "shows its output, as before (the command itself is not shown here)" if previous else
                       "prints nothing, since no status line command was set; Claude Code shows a status line row, "
                       "blank, and hides some footer hints such as '? for shortcuts' while a status line is set")
            print(f"\nApply also copies the status line command into {statusline_path(where)}. On each update of "
                  f"the status line, it posts to http://127.0.0.1:{a.port}/hooks/claude-code/plan-usage, in the "
                  "background with a timeout of 2 seconds, the session id and the used percentage and the reset "
                  "time of the five-hour and the seven-day windows, and nothing else of what Claude Code passes "
                  f"to the status line. It then {wrapped}.")
            for note in statusline_notes(path, first, a.project):
                print(f"\nNote: {note}")
        shell = [k for k in list(telemetry_values(a.port)) + TELEMETRY_CONFLICTS if k in os.environ]
        if shell:
            print(f"\nNote: this shell sets {', '.join(shell)}; a Claude Code started from it may use those values.")
        if a.action == "apply":
            sys.exit("apply needs --yes, after the user has agreed to the plan above")
        return
    if any(t == TAG_PLAN_USAGE for t, _, _ in changes):
        install_statusline(a.data_dir)
        print(f"{statusline_path(a.data_dir)}: written")
    for tag, new, added in changes:
        apply_change(path, new, added, tag)
    if changes:
        print(f"{path}: written. Claude Code reads it when its next session starts.")
    write_hook_files(a.data_dir, a.port, a.block_on_failure)
    print(f"{os.path.join(a.data_dir, 'hook.curl')}: written (mode 600)")


def codex_subscription(a):
    config, _ = codex_paths()
    hook_dir = codex_hook_dir()
    if a.action == "undo":
        codex_undo(TAG_CODEX_OTEL, a.force)
        return
    writing = a.action == "apply" and a.yes
    if writing and len(kit_env().get("AGENT_KIT_HOOK_TOKEN", "")) < 16:
        sys.exit("kit.env has no AGENT_KIT_HOOK_TOKEN: run agent-kit-start first, which adds it")
    change = None
    if recorded(config, TAG_CODEX_OTEL):
        print(f"{config}: the exporter of [otel] is set up already")
    else:
        change = codex_otel_new(a.port)
    if not writing:
        if change:
            show_plan(config, change[1], change[2], [change[3]])
        print(f"\nApply also writes {os.path.join(hook_dir, 'hook.curl')} (mode 600): the URL "
              f"http://127.0.0.1:{a.port}/hooks/codex and the hook token of kit.env, which is not shown here. "
              f"When the proxy does not answer a hook within 3 seconds, the hook will {failure_text(a.block_on_failure)}.")
        if a.action == "apply":
            sys.exit("apply needs --yes, after the user has agreed to the plan above")
        return
    if change:
        apply_change(config, change[2], change[3], TAG_CODEX_OTEL)
        print(f"{config}: written. Codex reads it when it starts.")
    write_hook_files(hook_dir, a.port, a.block_on_failure, "codex")
    print(f"{os.path.join(hook_dir, 'hook.curl')}: written (mode 600)")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("agent", choices=["claude-code", "codex", "claude-code-subscription", "codex-subscription",
                                     "antigravity", "antigravity-hooks"])
    p.add_argument("action", choices=["plan", "apply", "undo"])
    p.add_argument("--project", default=os.getcwd(), help="the project of Claude Code (default: this directory)")
    p.add_argument("--port", type=int, default=int(os.environ.get("AGENT_KIT_PORT") or DEFAULT_PORT))
    p.add_argument("--yes", action="store_true", help="apply: the user has agreed to the plan")
    p.add_argument("--force", action="store_true", help="undo: restore the copy even if the file changed after apply")
    p.add_argument("--data-dir", help="claude-code-subscription: the plugin's data directory (CLAUDE_PLUGIN_DATA)")
    p.add_argument("--block-on-failure", action="store_true",
                   help="claude-code-subscription, codex-subscription, antigravity-hooks: stop tool calls "
                        "(and Claude Code's and Codex's prompts) while the proxy does not answer")
    p.add_argument("--plan-usage", action="store_true",
                   help="claude-code-subscription: also send the plan usage from the status line")
    p.add_argument("--outside-project", action="store_true",
                   help="claude-code: change the settings file also when a symbolic link leads out of the project; the "
                        "user has seen the file that plan names, and agreed")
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
            show_plan(path, old, new, [added])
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
        claude_subscription(a)
        return
    if a.agent == "codex-subscription":
        codex_subscription(a)
        return

    if a.agent == "claude-code":
        path = claude_path(a.project)
        if a.action == "undo":
            if recorded(path):
                check_place(path, a.project, a.outside_project, json.load(open(record_paths(path)[1])))
            undo([path], a.force)
            return
        if applied(path):
            print(f"{path}: already set up; nothing to change")
            return
        check_place(path, a.project, a.outside_project)
        old, new, added = claude_new(path, a.port)
        if a.action == "plan" or not a.yes:
            show_plan(path, old, new, [added], os.path.abspath(a.project))
            if a.action == "apply":
                sys.exit("apply needs --yes, after the user has agreed to the plan above")
            return
        apply_change(path, new, added)
        print(f"{path}: written. Claude Code reads it when its next session starts.")
        return

    config, profile = codex_paths()
    if a.action == "undo":
        codex_undo(None, a.force)
        return
    if applied(config) and applied(profile):
        print(f"{config} and {profile}: already set up; nothing to change")
        return
    changes = codex_new(a.port)
    if a.action == "plan" or not a.yes:
        for path, old, new, added in changes:
            show_plan(path, old, new, [added])
        if a.action == "apply":
            sys.exit("apply needs --yes, after the user has agreed to the plan above")
        return
    for path, _, new, added in changes:
        apply_change(path, new, added)
        print(f"{path}: written")
    print(f"Start Codex with `codex --profile {CODEX_PROFILE}` to use the proxy.")


if __name__ == "__main__":
    main()
