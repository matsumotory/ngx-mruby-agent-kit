"""The remote MCP servers behind the kit: their registration, their pins, and
the setup and undo that point an agent's existing registration of a server
at the kit and back.

    agent-kit-mcp list
    agent-kit-mcp add NAME URL [--allow TOOL,TOOL] [--allow-unpinned]
    agent-kit-mcp remove NAME
    agent-kit-mcp url NAME
    agent-kit-mcp connect claude-code NAME plan|apply|undo [--yes] [--project DIR] [--allow ...] [--allow-unpinned]
    agent-kit-mcp connect codex NAME plan|apply|undo [--yes] [--allow ...] [--allow-unpinned]
    agent-kit-mcp pins [NAME]
    agent-kit-mcp diff NAME TOOL
    agent-kit-mcp accept NAME [TOOL]
    agent-kit-mcp forget NAME
    agent-kit-mcp save-pins

The registration is servers.json in the directory mcp of the kit's state
directory; the proxy reads it when agent-kit-start runs. The pins live in
the proxy's memory; save-pins (which agent-kit-start, agent-kit-stop,
accept and forget run) keeps them in pins.json beside it, from where the
proxy takes them back when it starts.

connect never reads, prints, copies or stores the value of a header or
any other credential of the agent's configuration. It changes only the URL
of the server:

- Claude Code, a server of the project's .mcp.json: the value of its "url"
  is replaced in place, and nothing else of the file changes. undo puts the
  URL back; the file is then byte for byte what it was when nothing else
  changed it. No copy of the file is kept, because it holds the server's
  headers.
- Claude Code, a server of ~/.claude.json (local or user scope): Claude
  Code rewrites that file while it runs, so the kit does not write it.
  connect prints the claude mcp commands that move the server, with a
  placeholder for each header value, for the user to run.
- Codex, a server of config.toml in CODEX_HOME: the value of its url = line
  is replaced in place, as for .mcp.json.

A server whose entry has no header (no token in a header) is refused: it
may sign in with OAuth, and an OAuth token must not pass through the kit.

A URL is printed without its query, which may hold a key; `url NAME`
prints the whole URL for the user's own terminal.
"""
import argparse
import hashlib
import json
import os
import re
import stat
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from agent_settings import DEFAULT_PORT, kit_env, read_bytes, sha, state_dir, write_file  # noqa: E402

NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
URL = re.compile(r"^(https?)://([^/?#\s@]+)(/[^#\s]*)?$")
PLACEHOLDER = "<your {}>"


def port():
    return int(os.environ.get("AGENT_KIT_PORT") or kit_env().get("AGENT_KIT_PORT") or DEFAULT_PORT)


def kit_url(name):
    return f"http://127.0.0.1:{port()}/mcp/{name}"


def mcp_dir():
    return os.path.join(state_dir(), "mcp")


def servers_path():
    return os.path.join(mcp_dir(), "servers.json")


def shown(url):
    """A URL without its query, which may hold a key."""
    return url.split("?", 1)[0] + ("?…" if "?" in url else "")


def load_servers():
    data = read_bytes(servers_path())
    if data is None:
        return {"servers": {}}
    try:
        d = json.loads(data)
    except ValueError:
        sys.exit(f"{servers_path()} is not valid JSON; fix it first")
    if not isinstance(d, dict) or not isinstance(d.get("servers"), dict):
        sys.exit(f"{servers_path()} has no object \"servers\"")
    return d


def save_servers(d):
    os.makedirs(mcp_dir(), mode=0o700, exist_ok=True)
    write_file(servers_path(), (json.dumps(d, indent=2) + "\n").encode(), 0o600)


def check_url(url):
    if not URL.match(url):
        sys.exit("the URL must be an http or https URL without user information (user:password@)")
    host = URL.match(url).group(2).lower()
    if host in (f"127.0.0.1:{port()}", f"localhost:{port()}") and "/mcp/" in url:
        sys.exit("the URL already points at the kit")
    if "${" in url:
        sys.exit("the URL holds a variable (${...}); the kit needs the URL that it stands for")


def register(name, url, allow, allow_unpinned):
    if not NAME.match(name):
        sys.exit("the name is 1 to 64 letters, digits, '_' or '-'")
    check_url(url)
    d = load_servers()
    old = d["servers"].get(name)
    if old is not None and old.get("url") != url:
        sys.exit(f"{name} is registered already with another URL ({shown(old.get('url', ''))}); remove it first")
    entry = {"url": url}
    if allow is not None:
        entry["allow"] = allow
    if allow_unpinned:
        entry["allow_unpinned"] = True
    d["servers"][name] = entry
    save_servers(d)


def unregister(name):
    d = load_servers()
    if d["servers"].pop(name, None) is not None:
        save_servers(d)
        return True
    return False


def allow_list(text):
    if text is None:
        return None
    return [t.strip() for t in text.split(",") if t.strip()]


# The proxy's control endpoints -----------------------------------------

def control(method, path, body=None):
    token = kit_env().get("AGENT_KIT_CONTROL_TOKEN", "")
    if len(token) < 16:
        sys.exit("kit.env has no AGENT_KIT_CONTROL_TOKEN: run agent-kit-start first")
    req = urllib.request.Request(f"http://127.0.0.1:{port()}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        sys.exit(f"the proxy answered {e.code}: {e.read().decode(errors='replace')[:300]}")
    except OSError as e:
        sys.exit(f"the proxy does not answer on 127.0.0.1:{port()} ({e.__class__.__name__}); start it with agent-kit-start")


def save_pins(quiet=False):
    data = control("GET", "/api/mcp/pins")
    os.makedirs(mcp_dir(), mode=0o700, exist_ok=True)
    write_file(os.path.join(mcp_dir(), "pins.json"), (json.dumps(data, indent=1) + "\n").encode(), 0o600)
    if not quiet:
        print(f"{os.path.join(mcp_dir(), 'pins.json')}: {len(data.get('pins', {}))} pins and "
              f"{len(data.get('changes', {}))} changes saved")


def pin_text(value):
    try:
        v = json.loads(value)
    except (TypeError, ValueError):
        return None, None
    return v.get("text"), v.get("at")


def show_pins(name):
    data = control("GET", "/api/mcp/pins")
    for group, label in (("pins", "pinned"), ("changes", "changed, waiting for accept")):
        for key in sorted(data.get(group, {})):
            _, server, tool = key.split(":", 2)
            if name and server != name:
                continue
            print(f"{server} {tool}: {label}")


def diff(name, tool):
    import difflib
    data = control("GET", "/api/mcp/pins")
    old, _ = pin_text(data.get("pins", {}).get(f"pin:{name}:{tool}"))
    new, at = pin_text(data.get("changes", {}).get(f"chg:{name}:{tool}"))
    if new is None and at is None:
        print(f"{name} {tool}: no change waits for accept")
        return
    if old is None or new is None:
        print(f"{name} {tool}: the description is longer than the kit keeps; compare it in the agent or at the server")
        return

    def lines(text):
        return json.dumps(json.loads(text), indent=2, sort_keys=True).splitlines(True)

    sys.stdout.write("".join(difflib.unified_diff(lines(old), lines(new), "pinned", "changed")))


# Claude Code ----------------------------------------------------------------

def claude_json_path():
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return os.path.join(base, ".claude.json") if base else os.path.join(os.path.expanduser("~"), ".claude.json")


def record_path(path, name):
    key = hashlib.sha256((os.path.abspath(path) + "\0" + name).encode()).hexdigest()[:32]
    return os.path.join(state_dir(), "records", "mcp-" + key + ".json")


def json_literal_count(raw, value):
    """The literal of value as it appears in raw JSON text, and how often."""
    for lit in (json.dumps(value), json.dumps(value, ensure_ascii=False), json.dumps(value).replace("/", "\\/")):
        n = raw.count(lit.encode())
        if n:
            return lit, n
    return json.dumps(value), 0


def http_entry_problem(entry, header_keys):
    if not isinstance(entry, dict):
        return "the entry is not an object"
    if entry.get("type") not in ("http", "streamable-http") and not (entry.get("type") is None and "url" in entry):
        return "it is not a remote server over Streamable HTTP (type http)"
    if not isinstance(entry.get("url"), str):
        return "it has no url"
    if not any(entry.get(k) for k in header_keys):
        return ("it sends no header token, so it may sign in with OAuth, and an OAuth token must not pass "
                "through the kit (the MCP specification forbids passing it through)")
    return None


def claude_code(a):
    project = os.path.abspath(a.project)
    path = os.path.join(project, ".mcp.json")
    raw = read_bytes(path)
    entry = None
    if raw is not None:
        try:
            entry = (json.loads(raw).get("mcpServers") or {}).get(a.name)
        except (ValueError, AttributeError):
            sys.exit(f"{path} is not a JSON object; fix it first")
    if entry is not None or os.path.exists(record_path(path, a.name)):
        return url_swap(a, path, entry, "json", ("headers", "headersHelper"))
    return claude_printed(a, project)


def claude_printed(a, project):
    """A server of ~/.claude.json: the commands for the user."""
    path = claude_json_path()
    rec = record_path(path, a.name)
    if a.action == "undo":
        if not os.path.exists(rec):
            print(f"{a.name}: nothing to undo")
            return
        r = json.load(open(rec))
        url = r["url"] if "?" not in r["url"] else f"\"$(agent-kit-mcp url {a.name})\""
        unregister(a.name) if r.get("registered") else None
        os.remove(rec)
        print(f"{a.name}: removed from the kit. Run these to point Claude Code at the server again "
              f"(the header values are yours to fill in; the kit never read them):\n")
        print(f"  claude mcp remove {a.name} --scope {r['scope']}")
        print("  " + add_command(a.name, r["scope"], url, r["headers"], r["helper"]))
        return
    raw = read_bytes(path)
    scope, entry = None, None
    if raw is not None:
        try:
            d = json.loads(raw)
        except ValueError:
            d = {}
        # The project's entry, keyed by its path; a path that names the same
        # directory another way (a symbolic link, a doubled "/") counts.
        local = {}
        for key, value in (d.get("projects") or {}).items():
            if isinstance(value, dict) and os.path.realpath(key) == os.path.realpath(project):
                local = value.get("mcpServers") or {}
                break
        if a.name in local:
            scope, entry = "local", local[a.name]
        elif a.name in (d.get("mcpServers") or {}):
            scope, entry = "user", d["mcpServers"][a.name]
    if entry is None:
        sys.exit(f"no MCP server named {a.name} in {os.path.join(project, '.mcp.json')} or in {path} "
                 f"(for the project {project} or for the user)")
    problem = http_entry_problem(entry, ("headers", "headersHelper"))
    if problem:
        sys.exit(f"{a.name} cannot be put behind the kit: {problem}")
    url = entry["url"]
    check_url(url)
    headers = sorted((entry.get("headers") or {}).keys())
    helper = bool(entry.get("headersHelper"))
    print(f"{a.name} is a server of {path} ({scope} scope), which Claude Code rewrites while it runs, so the kit "
          "does not write it. ")
    print(f"apply registers {a.name} in the kit ({servers_path()}) with its URL {shown(url)}"
          + (f", allowed tools {', '.join(a.allow_list)}" if a.allow_list is not None else "")
          + (", tools that are not pinned allowed" if a.allow_unpinned else "")
          + ", and prints these commands for you to run, with your header values in place of the placeholders:\n")
    print(f"  claude mcp remove {a.name} --scope {scope}")
    print("  " + add_command(a.name, scope, kit_url(a.name), headers, helper))
    if a.action == "plan" or not a.yes:
        if a.action == "apply":
            sys.exit("\napply needs --yes, after the user has agreed to the plan above")
        return
    register(a.name, url, a.allow_list, a.allow_unpinned)
    os.makedirs(os.path.dirname(rec), mode=0o700, exist_ok=True)
    with open(rec, "w") as f:
        json.dump({"kind": "printed", "url": url, "scope": scope, "headers": headers, "helper": helper,
                   "registered": True}, f)
    print(f"\n{servers_path()}: {a.name} registered. Run agent-kit-start to load it, then the commands above.")


def add_command(name, scope, url, headers, helper):
    if helper:
        return (f"claude mcp add-json {name} --scope {scope} "
                f"'{{\"type\":\"http\",\"url\":\"{url}\",\"headersHelper\":\"{PLACEHOLDER.format('headersHelper command')}\"}}'")
    hs = " ".join(f"--header \"{h}: {PLACEHOLDER.format(h + ' value')}\"" for h in headers)
    return f"claude mcp add --transport http --scope {scope} {name} {url} {hs}".rstrip()


# Codex ------------------------------------------------------------------------

def codex_config():
    home = os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")
    return os.path.join(home, "config.toml")


def codex(a):
    path = codex_config()
    raw = read_bytes(path)
    entry = None
    if a.action != "undo" and raw is not None and not os.path.exists(record_path(path, a.name)):
        try:
            import tomllib
        except ImportError:
            sys.exit("python3 3.11 or later is needed to read config.toml (tomllib)")
        try:
            entry = (tomllib.loads(raw.decode()).get("mcp_servers") or {}).get(a.name)
        except (ValueError, UnicodeDecodeError) as e:
            sys.exit(f"{path} is not valid TOML: {e}")
        if entry is None:
            sys.exit(f"no [mcp_servers.{a.name}] in {path}")
        if isinstance(entry, dict) and "url" in entry:
            entry = dict(entry, type="http")
    return url_swap(a, path, entry, "toml",
                    ("bearer_token_env_var", "http_headers", "env_http_headers", "http_headers_helper"))


def toml_url_line(raw, name):
    """(start, end) of the string literal of url in [mcp_servers.<name>], or
    a reason why it cannot be found once."""
    text = raw.decode()
    header = re.compile(r'^\s*\[\s*mcp_servers\s*\.\s*(?:"' + re.escape(name) + r'"|' + re.escape(name) + r')\s*\]\s*(#.*)?$',
                        re.M)
    m = list(header.finditer(text))
    if len(m) != 1:
        return f"[mcp_servers.{name}] is not one table header of its own in the file (an inline table is not changed)"
    start = m[0].end()
    nxt = re.compile(r"^\s*\[", re.M).search(text, start)
    end = nxt.start() if nxt else len(text)
    lines = list(re.compile(r'^[ \t]*url[ \t]*=[ \t]*("(?:[^"\\\n]|\\.)*")[ \t]*(#.*)?$', re.M).finditer(text, start, end))
    if len(lines) != 1:
        return f"the table [mcp_servers.{name}] has no single line url = \"...\""
    s, e = lines[0].span(1)
    return len(text[:s].encode()), len(text[:e].encode())


def url_swap(a, path, entry, fmt, header_keys):
    """Replaces the URL of the server in path with the kit's, in place, or
    undoes it. No copy of the file is kept."""
    rec = record_path(path, a.name)
    if a.action == "undo":
        return url_unswap(a, path, rec)
    if os.path.exists(rec):
        print(f"{path}: {a.name} already points at the kit; nothing to change")
        return
    problem = http_entry_problem(entry, header_keys)
    if problem:
        sys.exit(f"{a.name} cannot be put behind the kit: {problem}")
    url = entry["url"]
    check_url(url)
    raw = read_bytes(path)
    new_url = kit_url(a.name)
    if fmt == "json":
        old_lit, n = json_literal_count(raw, url)
        if n != 1:
            sys.exit(f"{path}: the URL of {a.name} appears {n} times; change it by hand")
        i = raw.index(old_lit.encode())
        span = (i, i + len(old_lit.encode()))
        new_lit = json.dumps(new_url)
    else:
        span = toml_url_line(raw, a.name)
        if isinstance(span, str):
            sys.exit(f"{path}: {span}; change it by hand")
        old_lit = raw[span[0]:span[1]].decode()
        new_lit = json.dumps(new_url)  # a TOML basic string of these characters is the same
    new = raw[:span[0]] + new_lit.encode() + raw[span[1]:]
    print(f"{path}: apply changes only the URL of {a.name}:\n  {shown(url)}\n  -> {new_url}")
    print(f"and registers {a.name} in the kit ({servers_path()}) with the URL {shown(url)}"
          + (f", allowed tools {', '.join(a.allow_list)}" if a.allow_list is not None else ", every tool allowed")
          + (", tools that are not pinned allowed." if a.allow_unpinned else "."))
    print("The headers of the server stay as they are, and the agent sends them to the kit, which passes them on "
          "unchanged and never stores or shows them.")
    if a.action == "plan" or not a.yes:
        if a.action == "apply":
            sys.exit("\napply needs --yes, after the user has agreed to the plan above")
        return
    register(a.name, url, a.allow_list, a.allow_unpinned)
    mode = stat.S_IMODE(os.stat(path).st_mode)
    write_file(path, new, mode)
    os.makedirs(os.path.dirname(rec), mode=0o700, exist_ok=True)
    with open(rec, "w") as f:
        json.dump({"kind": "url-swap", "path": os.path.abspath(path), "old": old_lit, "new": new_lit,
                   "applied_sha256": sha(new)}, f)
    print(f"{path}: written. Run agent-kit-start to load the registration; the agent uses the kit from its next "
          "connection to the server.")


def url_unswap(a, path, rec):
    if not os.path.exists(rec):
        print(f"{path}: nothing to undo for {a.name}")
        return
    r = json.load(open(rec))
    raw = read_bytes(path)
    if raw is None:
        sys.exit(f"{path} was removed after apply; nothing of it to undo")
    new, old = r["new"].encode(), r["old"].encode()
    if raw.count(new) != 1:
        sys.exit(f"{path}: the kit's URL of {a.name} is not there once any more, so undo cannot tell where to put the "
                 f"old URL back. Set it by hand to the URL that `agent-kit-mcp url {a.name}` prints.")
    same = sha(raw) == r["applied_sha256"]
    write_file(path, raw.replace(new, old, 1), stat.S_IMODE(os.stat(path).st_mode))
    unregister(a.name)
    os.remove(rec)
    print(f"{path}: the URL of {a.name} points at the server again"
          + ("; the file is byte for byte what it was before apply" if same else
             "; the changes made to the file after apply are kept"))
    print(f"{servers_path()}: {a.name} removed. Run agent-kit-start to unload it.")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    s = sub.add_parser("add")
    s.add_argument("name")
    s.add_argument("url")
    s.add_argument("--allow", help="the tools that may run, separated by commas (default: every tool)")
    s.add_argument("--allow-unpinned", action="store_true", help="let tools run that the kit could not pin")
    s = sub.add_parser("remove")
    s.add_argument("name")
    s = sub.add_parser("url")
    s.add_argument("name")
    s = sub.add_parser("connect")
    s.add_argument("agent", choices=["claude-code", "codex"])
    s.add_argument("name")
    s.add_argument("action", choices=["plan", "apply", "undo"])
    s.add_argument("--yes", action="store_true", help="apply: the user has agreed to the plan")
    s.add_argument("--project", default=os.getcwd(), help="claude-code: the project (default: this directory)")
    s.add_argument("--allow")
    s.add_argument("--allow-unpinned", action="store_true")
    s = sub.add_parser("pins")
    s.add_argument("name", nargs="?")
    s = sub.add_parser("diff")
    s.add_argument("name")
    s.add_argument("tool")
    s = sub.add_parser("accept")
    s.add_argument("name")
    s.add_argument("tool", nargs="?")
    s = sub.add_parser("forget")
    s.add_argument("name")
    sub.add_parser("save-pins")
    a = p.parse_args()

    if a.cmd == "list":
        d = load_servers()
        if not d["servers"]:
            print("no MCP server is registered in the kit")
        for name in sorted(d["servers"]):
            e = d["servers"][name]
            allow = ", ".join(e["allow"]) if isinstance(e.get("allow"), list) else "every tool"
            print(f"{name}: {shown(e.get('url', ''))} -> {kit_url(name)}; allowed: {allow}"
                  + ("; tools that are not pinned allowed" if e.get("allow_unpinned") else ""))
    elif a.cmd == "add":
        register(a.name, a.url, allow_list(a.allow), a.allow_unpinned)
        print(f"{servers_path()}: {a.name} registered. Run agent-kit-start to load it, and point the agent at "
              f"{kit_url(a.name)}.")
    elif a.cmd == "remove":
        print(f"{a.name}: " + ("removed. Run agent-kit-start to unload it." if unregister(a.name) else "not registered"))
    elif a.cmd == "url":
        e = load_servers()["servers"].get(a.name)
        if e is None:
            sys.exit(f"{a.name} is not registered")
        print(e["url"])
    elif a.cmd == "connect":
        a.allow_list = allow_list(a.allow)
        (claude_code if a.agent == "claude-code" else codex)(a)
    elif a.cmd == "pins":
        show_pins(a.name)
    elif a.cmd == "diff":
        diff(a.name, a.tool)
    elif a.cmd == "accept":
        out = control("POST", "/api/mcp/accept", {"server": a.name, "tool": a.tool})
        print(f"{a.name}: accepted {', '.join(out.get('accepted', [])) or 'nothing (no change was waiting)'}")
        save_pins(quiet=True)
    elif a.cmd == "forget":
        control("POST", "/api/mcp/forget", {"server": a.name, "tool": None})
        print(f"{a.name}: the pins and marks are removed; the next tools/list pins the tools again")
        save_pins(quiet=True)
    elif a.cmd == "save-pins":
        save_pins()


if __name__ == "__main__":
    main()
