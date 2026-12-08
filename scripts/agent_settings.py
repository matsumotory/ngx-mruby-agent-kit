"""Points an agent at the local proxy, and undoes it byte for byte.

    agent_settings.py claude-code plan  [--project DIR] [--port N]
    agent_settings.py claude-code apply --yes [--project DIR] [--port N]
    agent_settings.py claude-code undo  [--project DIR] [--force]
    agent_settings.py codex plan  [--port N]
    agent_settings.py codex apply --yes [--port N]
    agent_settings.py codex undo  [--force]

plan prints the files that apply would change and the exact lines it would
add, and changes nothing. apply writes them, only with --yes: the setup
skills run it after the user has read the plan and agreed. Before the
first write to a file, apply keeps a copy of it (or the fact that it did
not exist) in the state directory of the kit; undo puts that copy back, so
that the file is again byte for byte what it was, and removes a file or
directory that apply created. undo refuses when the file has changed since
apply wrote it, so that it does not throw away the user's later edits;
--force restores the copy anyway.

Claude Code: env.ANTHROPIC_BASE_URL in .claude/settings.local.json of the
project (Claude Code reads the env block of its settings files).

Codex: a provider [model_providers.ngx_mruby_agent_kit] appended to
config.toml in CODEX_HOME (~/.codex by default), with base_url, env_key
OPENAI_API_KEY and wire_api "responses", and a profile file
agent-kit.config.toml beside it that selects the provider, so that
`codex --profile agent-kit` uses the proxy and plain `codex` does not.

The state directory is $AGENT_KIT_STATE_DIR, or
${XDG_STATE_HOME:-~/.local/state}/ngx-mruby-agent-kit. No key or token is
read or written by this script.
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
    tmp = path + ".agent-kit.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, path)


def missing_dirs(path):
    """The directories above path that do not exist, the outermost first."""
    out = []
    d = os.path.dirname(os.path.abspath(path))
    while not os.path.isdir(d):
        out.append(d)
        d = os.path.dirname(d)
    return list(reversed(out))


def apply_change(path, new):
    """Writes new to path, after keeping what was there before."""
    rec_dir, rec_json, rec_orig = record_paths(path)
    old = read_bytes(path)
    if os.path.exists(rec_json):
        rec = json.load(open(rec_json))
        if old is None or sha(old) != rec["applied_sha256"]:
            sys.exit(f"{path} was changed after the last apply; run undo (or undo --force) first")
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
    with open(rec_json + ".tmp", "w") as f:
        json.dump(rec, f)
    os.replace(rec_json + ".tmp", rec_json)


def undo_change(path, force):
    """Puts back what apply kept. Returns a line for the user."""
    _, rec_json, rec_orig = record_paths(path)
    if not os.path.exists(rec_json):
        return f"{path}: nothing to undo"
    rec = json.load(open(rec_json))
    now = read_bytes(path)
    if not force and (now is None or sha(now) != rec["applied_sha256"]):
        sys.exit(f"{path} was changed after apply wrote it; undo would discard that change. "
                 "Run undo --force to restore the copy kept before apply anyway.")
    if rec["existed"]:
        write_file(path, read_bytes(rec_orig), rec["mode"])
        os.remove(rec_orig)
        line = f"{path}: restored as it was before apply"
    else:
        if now is not None:
            os.remove(path)
        for d in reversed(rec["created_dirs"]):
            try:
                os.rmdir(d)
            except OSError:
                pass
        line = f"{path}: removed (it did not exist before apply)"
    os.remove(rec_json)
    return line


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
    if env is None:
        env = {}
    if not isinstance(env, dict):
        sys.exit(f"env in {path} is not an object")
    env["ANTHROPIC_BASE_URL"] = f"http://127.0.0.1:{port}"
    data["env"] = env
    return old, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()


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
    block = (
        "\n"
        "# Added by ngx-mruby-agent-kit setup; its undo restores this file.\n"
        f"[model_providers.{CODEX_PROVIDER}]\n"
        'name = "ngx-mruby-agent-kit local proxy"\n'
        f'base_url = "http://127.0.0.1:{port}/v1"\n'
        'env_key = "OPENAI_API_KEY"\n'
        'wire_api = "responses"\n'
    )
    base = old if old is not None else b""
    if base and not base.endswith(b"\n"):
        base += b"\n"
    new_config = base + (block if base else block.lstrip("\n")).encode()
    old_profile = read_bytes(profile)
    new_profile = (
        "# Added by ngx-mruby-agent-kit setup: `codex --profile agent-kit` sends the\n"
        "# model requests through the local proxy. Its undo removes this file.\n"
        f'model_provider = "{CODEX_PROVIDER}"\n'
    ).encode()
    return [(config, old, new_config), (profile, old_profile, new_profile)]


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("agent", choices=["claude-code", "codex"])
    p.add_argument("action", choices=["plan", "apply", "undo"])
    p.add_argument("--project", default=os.getcwd(), help="the project of Claude Code (default: this directory)")
    p.add_argument("--port", type=int, default=int(os.environ.get("AGENT_KIT_PORT") or DEFAULT_PORT))
    p.add_argument("--yes", action="store_true", help="apply: the user has agreed to the plan")
    p.add_argument("--force", action="store_true", help="undo: restore even if the file changed after apply")
    a = p.parse_args()

    if a.agent == "claude-code":
        path = claude_path(a.project)
        if a.action == "undo":
            print(undo_change(path, a.force))
            return
        old, new = claude_new(path, a.port)
        if a.action == "plan" or not a.yes:
            show_plan(path, old, new)
            if a.action == "apply":
                sys.exit("apply needs --yes, after the user has agreed to the plan above")
            return
        apply_change(path, new)
        print(f"{path}: written. Claude Code reads it when its next session starts.")
        return

    config, profile = codex_paths()
    if a.action == "undo":
        for path in (profile, config):
            print(undo_change(path, a.force))
        return
    changes = codex_new(a.port)
    if a.action == "plan" or not a.yes:
        for path, old, new in changes:
            show_plan(path, old, new)
        if a.action == "apply":
            sys.exit("apply needs --yes, after the user has agreed to the plan above")
        return
    for path, _, new in changes:
        apply_change(path, new)
        print(f"{path}: written")
    print(f"Start Codex with `codex --profile {CODEX_PROFILE}` to use the proxy.")


if __name__ == "__main__":
    main()
