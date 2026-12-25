"""The remote MCP servers behind the kit: their registration, their pins, and
the setup and undo that point an agent's existing registration of a server
at the kit and back.

    agent-kit-mcp list
    agent-kit-mcp add NAME URL [--allow TOOL,TOOL] [--allow-unpinned]
    agent-kit-mcp set NAME [--allow TOOL,TOOL | --allow-more TOOL,TOOL | --every-tool]
                           [--allow-unpinned | --no-allow-unpinned]
    agent-kit-mcp remove NAME
    agent-kit-mcp url NAME
    agent-kit-mcp connect claude-code NAME plan|apply|undo [--yes] [--project DIR] [--allow ...] [--allow-unpinned]
                                           [--outside-project]
    agent-kit-mcp connect codex NAME plan|apply|undo [--yes] [--project DIR] [--allow ...] [--allow-unpinned]
    agent-kit-mcp pins [NAME]
    agent-kit-mcp diff NAME [TOOL]
    agent-kit-mcp accept NAME TOOL HASH
    agent-kit-mcp clear NAME
    agent-kit-mcp forget NAME
    agent-kit-mcp save-pins

add registers a new server; on a name that is registered already with the
same URL, it changes only the settings that it is given, as set does. set
changes the settings of a registered server and keeps the others.

The registration is servers.json in the directory mcp of the kit's state
directory; the proxy reads it when agent-kit-start runs. The pins live in
the proxy's memory; save-pins (which agent-kit-start, agent-kit-stop,
accept, clear and forget run) keeps them in pins.json beside it, from where the
proxy takes them back when it starts.

clear ends the stops that wait because a session of the agent may still hold
a description: that of a list which the kit could not read, and that of a
change which a newer one replaced. Run it after the server was reconnected in
every session of the agent that uses it. The pins and the newest changes
stay; forget removes them as well.

connect never reads, prints, copies or stores the value of a header or
any other credential of the agent's configuration. It changes only the URL
of the server:

- Claude Code, a server of the project's .mcp.json: the value of its "url"
  is replaced in place, and nothing else of the file changes. undo puts the
  URL back; the file is then byte for byte what it was when nothing else
  changed it. No copy of the file is kept, because it holds the server's
  headers. A .mcp.json that a symbolic link leads out of the project is
  changed only with --outside-project, after the user has seen its place;
  undo needs no option as long as the link leads to the file that apply
  wrote.
- Claude Code, a server of ~/.claude.json (local or user scope): Claude
  Code rewrites that file while it runs, so the kit does not write it.
  connect prints the claude mcp commands that move the server, with a
  placeholder for each header value, for the user to run.
- Claude Code uses one definition of a name: local scope before project
  scope before user scope, without merging them. A name that more than one
  scope defines is refused, because the kit could change a definition
  that Claude Code does not use.
- Codex, a server of config.toml in CODEX_HOME: the value of its url = line
  is replaced in place, as for .mcp.json. A name that a project's
  .codex/config.toml defines is refused: Codex reads those files above the
  user's config.toml, and the kit does not change them.

A server whose entry has no header (no token in a header) is refused: it
may sign in with OAuth, and an OAuth token must not pass through the kit.

A URL is printed as its scheme and host only, because its path or its
query may hold a key; `url NAME` prints the whole URL for the user's own
terminal.
"""
import argparse
import hashlib
import json
import os
import re
import shlex
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from agent_settings import (DEFAULT_PORT, check_place, kit_env, read_bytes, real_place, sha, state_dir,  # noqa: E402
                            write_file)

NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
URL = re.compile(r"^(https?)://([^/?#\s@]+)(/[^#\s]*)?$")
PLACEHOLDER = "<your {}>"
# How much of a change's hash diff prints and accept gives back (the proxy
# compares as many hexadecimal digits).
HASH_SHOWN = 16
# This command, as the user runs it from any directory.
SELF = shlex.quote(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "agent-kit-mcp"))


def port():
    return int(os.environ.get("AGENT_KIT_PORT") or kit_env().get("AGENT_KIT_PORT") or DEFAULT_PORT)


def kit_url(name):
    return f"http://127.0.0.1:{port()}/mcp/{name}"


def mcp_dir():
    return os.path.join(state_dir(), "mcp")


def servers_path():
    return os.path.join(mcp_dir(), "servers.json")


def shown(url):
    """The scheme and host of a URL: its path or its query may hold a key."""
    m = URL.match(url)
    if not m:
        return "<a URL that is not valid>"
    rest = m.group(3) or ""
    return f"{m.group(1)}://{m.group(2)}" + ("/…" if rest not in ("", "/") else "")


def reach_note(name, url):
    """Who can use a server whose URL may hold a key: the kit adds the path
    and the query to every request, so the key is no longer needed. Empty
    for a URL without a query whose path is one short word, as /mcp."""
    parts = urllib.parse.urlsplit(url)
    segments = [s for s in parts.path.split("/") if s]
    if not parts.query and (not segments or (len(segments) == 1 and len(segments[0]) <= 16)):
        return ""
    return (f"The kit adds the path and the query of this URL to every request for {name}. If they hold a key, whoever "
            f"reaches {kit_url(name)} on this machine can use the server without them: another user of the machine, a "
            "container, a program. A server that also takes the key in a header is safer behind the kit that way.")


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
    """Registers a server. On a name that is registered already with the
    same URL, only the settings that are given change: an allow-list or
    the permission for tools that are not pinned is never dropped because
    an option was left out."""
    if not NAME.match(name):
        sys.exit("the name is 1 to 64 letters, digits, '_' or '-'")
    check_url(url)
    d = load_servers()
    old = d["servers"].get(name)
    if old is not None and old.get("url") != url:
        sys.exit(f"{name} is registered already with another URL ({shown(old.get('url', ''))}); remove it first")
    entry = dict(old) if isinstance(old, dict) else {"url": url}
    if allow is not None:
        entry["allow"] = allow
    if allow_unpinned:
        entry["allow_unpinned"] = True
    d["servers"][name] = entry
    save_servers(d)
    return entry


def change(name, allow=None, more=None, every=False, unpinned=None):
    """Changes the settings of a registered server, and keeps the others."""
    d = load_servers()
    entry = d["servers"].get(name)
    if not isinstance(entry, dict):
        sys.exit(f"{name} is not registered; register it with agent-kit-mcp add")
    if every:
        entry.pop("allow", None)
    elif allow is not None:
        entry["allow"] = allow
    elif more:
        if not isinstance(entry.get("allow"), list):
            sys.exit(f"{name} allows every tool already")
        entry["allow"] = entry["allow"] + [t for t in more if t not in entry["allow"]]
    if unpinned is True:
        entry["allow_unpinned"] = True
    elif unpinned is False:
        entry.pop("allow_unpinned", None)
    save_servers(d)
    return entry


def describe(entry):
    allow = ", ".join(entry["allow"]) if isinstance(entry.get("allow"), list) else "every tool"
    return f"allowed: {allow}" + ("; tools that are not pinned allowed" if entry.get("allow_unpinned") else "")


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
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10) as r:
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


def tool_shown(tool):
    """A tool's name, which its server chose, for a terminal: as a JSON
    string with escapes when it holds a character that a terminal acts on
    (a control character, one that changes the direction of the text)."""
    return tool if tool.isprintable() else json.dumps(tool)


def show_pins(name):
    data = control("GET", "/api/mcp/pins")
    for group, label in (("pins", "pinned"), ("changes", "changed, waiting for accept")):
        for key in sorted(data.get(group, {})):
            _, server, tool = key.split(":", 2)
            if name and server != name:
                continue
            print(f"{server} {tool_shown(tool)}: {label}")


def diff(name, tool):
    """Shows each change that waits (of one tool, or of every tool of the
    server) and the command that accepts that change and no other: it
    names the change's hash, and the proxy refuses it when the description
    changed again since. A change that a newer one replaced is shown as
    well, because a session that listed the tools in between may hold it."""
    import difflib
    data = control("GET", "/api/mcp/pins")
    prefix = f"chg:{name}:"
    keys = [f"{prefix}{tool}"] if tool is not None else sorted(k for k in data.get("changes", {}) if k.startswith(prefix))
    shown_any = False

    def lines(text):
        return json.dumps(json.loads(text), indent=2, sort_keys=True).splitlines(True)

    for key in keys:
        t = key[len(prefix):]
        value = data.get("changes", {}).get(key)
        if value is None:
            continue
        shown_any = True
        try:
            entry = json.loads(value)
        except ValueError:
            entry = {}
        pinned, _ = pin_text(data.get("pins", {}).get(f"pin:{name}:{t}"))
        changes = ([] if entry.get("past") else [(entry, "")]) + [
            (c, ", an earlier change, which a session that listed the tools then may still hold")
            for c in ([entry] if entry.get("past") else []) + list(reversed(entry.get("earlier") or []))]
        for change, what in changes:
            at = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(change.get("at") or 0))
            print(f"== {name} {tool_shown(t)} ({at}{what})")
            new = change.get("text")
            if pinned is None or new is None:
                print("The description is longer than the kit keeps; compare it in the agent or at the server.")
            else:
                sys.stdout.write("".join(difflib.unified_diff(lines(pinned), lines(new), "pinned", "changed")))
            if not t.isprintable():
                print("\nThe name holds characters that a terminal acts on, so there is no command that accepts the change. "
                      f"The kit does not pin such a tool any more; to remove its pin with the others of the server:\n"
                      f"  {SELF} forget {name}\n")
                continue
            print(f"\nTo accept this change, and only this one:\n  {SELF} accept {name} {shlex.quote(t)} "
                  f"{(change.get('h') or '')[:HASH_SHOWN]}\n")
        if entry.get("more"):
            print(f"{tool_shown(t)} changed more often than the kit keeps.")
        if entry.get("more") or entry.get("past") or entry.get("earlier"):
            print("To end the stop for the earlier changes without accepting them, reconnect the server in every session of "
                  f"the agent that uses it, then run:\n  {SELF} clear {name}\n")
    if not shown_any:
        print(f"{name}" + (f" {tool_shown(tool)}" if tool is not None else "") + ": no change waits for accept")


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


def claude_scopes(project, name):
    """The definitions of name that Claude Code reads for the project, in its
    order of precedence: [(scope, path, entry)], local, project, user."""
    found = []
    path = claude_json_path()
    d = {}
    raw = read_bytes(path)
    if raw is not None:
        try:
            d = json.loads(raw)
        except ValueError:
            d = {}
    if not isinstance(d, dict):
        d = {}
    # The project's entry, keyed by its path; a path that names the same
    # directory another way (a symbolic link, a doubled "/") counts.
    for key, value in (d.get("projects") or {}).items():
        if isinstance(value, dict) and os.path.realpath(key) == os.path.realpath(project):
            if name in (value.get("mcpServers") or {}):
                found.append(("local", path, value["mcpServers"][name]))
            break
    mcp_json = os.path.join(project, ".mcp.json")
    raw = read_bytes(mcp_json)
    if raw is not None:
        try:
            servers = json.loads(raw).get("mcpServers") or {}
        except (ValueError, AttributeError):
            sys.exit(f"{mcp_json} is not a JSON object; fix it first")
        if name in servers:
            found.append(("project", mcp_json, servers[name]))
    if name in (d.get("mcpServers") or {}):
        found.append(("user", path, d["mcpServers"][name]))
    return found


def claude_code(a):
    project = os.path.abspath(a.project)
    mcp_json = os.path.join(project, ".mcp.json")
    if a.action == "undo":
        rec = record_path(mcp_json, a.name)
        if os.path.exists(rec):
            check_place(mcp_json, project, a.outside_project, json.load(open(rec)))
            return url_unswap(a, mcp_json, rec)
        return claude_printed(a, project, None, None)
    if os.path.exists(record_path(mcp_json, a.name)):
        print(f"{mcp_json}: {a.name} already points at the kit; nothing to change")
        return
    found = claude_scopes(project, a.name)
    if not found:
        sys.exit(f"no MCP server named {a.name} in {mcp_json} or in {claude_json_path()} "
                 f"(for the project {project} or for the user)")
    if len(found) > 1:
        where = ", ".join(f"{scope} scope ({path})" for scope, path, _ in found)
        sys.exit(f"{a.name} is defined in more than one scope: {where}. Claude Code uses only the definition of the "
                 f"first, {found[0][0]} scope, and does not merge them, so the kit could change a definition that "
                 "Claude Code does not use. Remove the definitions that you do not use (claude mcp remove "
                 f"{a.name} --scope <scope>), then run this again.")
    scope, path, entry = found[0]
    if scope == "project":
        check_place(path, project, a.outside_project)
        return url_swap(a, path, entry, "json", ("headers", "headersHelper"))
    return claude_printed(a, project, scope, entry)


def claude_printed(a, project, scope, entry):
    """A server of ~/.claude.json: the commands for the user."""
    path = claude_json_path()
    rec = record_path(path, a.name)
    if a.action == "undo":
        if not os.path.exists(rec):
            print(f"{a.name}: nothing to undo")
            return
        r = json.load(open(rec))
        keyed = "?" in r["url"] or shown(r["url"]).endswith("/…")
        url = f"\"$({SELF} url {a.name})\"" if keyed else shlex.quote(r["url"])
        os.remove(rec)
        if keyed:
            # The URL may hold a key, so it is not printed: the command
            # reads it from the kit's registration, which stays until the
            # user has run it.
            print(f"{a.name}: run these to point Claude Code at the server again (the header values are yours to "
                  "fill in; the kit never read them). The last one removes the server from the kit, after the "
                  "URL was read from it:\n")
        else:
            if r.get("registered"):
                unregister(a.name)
            print(f"{a.name}: removed from the kit. Run these to point Claude Code at the server again "
                  "(the header values are yours to fill in; the kit never read them):\n")
        for line in commands(a.name, r["scope"], r.get("project"), url, r["headers"], r["helper"]):
            print("  " + line)
        if keyed:
            print(f"  {SELF} remove {a.name}")
        return
    if os.path.exists(rec):
        print(f"{a.name} is registered in the kit already; run the commands that apply printed, or undo first")
        return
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
          + ", and prints these commands for you to run, with your header values in place of the placeholders"
          + (f". Run them in the project's directory, because a local-scope server belongs to the project that "
             "the command runs in" if scope == "local" else "")
          + ":\n")
    for line in commands(a.name, scope, project if scope == "local" else None, kit_url(a.name), headers, helper):
        print("  " + line)
    if reach_note(a.name, url):
        print("\n" + reach_note(a.name, url))
    if a.action == "plan" or not a.yes:
        if a.action == "apply":
            sys.exit("\napply needs --yes, after the user has agreed to the plan above")
        return
    register(a.name, url, a.allow_list, a.allow_unpinned)
    os.makedirs(os.path.dirname(rec), mode=0o700, exist_ok=True)
    record = {"kind": "printed", "url": url, "scope": scope, "headers": headers, "helper": helper,
              "project": project if scope == "local" else None, "registered": True}
    write_file(rec, json.dumps(record).encode(), 0o600)
    print(f"\n{servers_path()}: {a.name} registered. Run agent-kit-start to load it, then the commands above.")


def commands(name, scope, project, url, headers, helper):
    """claude mcp remove and add for a server of ~/.claude.json. A local-scope
    server belongs to the project of the directory where the command runs
    (Claude Code's MCP page), so its commands start in that directory."""
    cd = f"cd {shlex.quote(project)} && " if project else ""
    return [f"{cd}claude mcp remove {name} --scope {scope}", cd + add_command(name, scope, url, headers, helper)]


def add_command(name, scope, url, headers, helper):
    """url is a shell word already (quoted, or a command substitution)."""
    if helper:
        # add-json takes the static headers and the helper together; Claude
        # Code merges what the helper prints into the static headers.
        hs = ",".join(f"{json.dumps(h)}:{json.dumps(PLACEHOLDER.format(h + ' value'))}" for h in headers)
        body = (f'{{"type":"http","url":"\'{url}\'"' + (f',"headers":{{{hs}}}' if headers else "")
                + f',"headersHelper":"{PLACEHOLDER.format("headersHelper command")}"}}')
        return f"claude mcp add-json {name} --scope {scope} '{body}'"
    hs = " ".join(f"--header \"{h}: {PLACEHOLDER.format(h + ' value')}\"" for h in headers)
    return f"claude mcp add --transport http --scope {scope} {name} {url} {hs}".rstrip()


# Codex ------------------------------------------------------------------------

def codex_config():
    home = os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")
    return os.path.join(home, "config.toml")


def codex_project_files(project):
    """The project config files of Codex for a directory: .codex/config.toml
    of each directory from the project root (the nearest directory above
    with .git, Codex's default marker) down to the directory, or of the
    directory alone when none has .git (Codex's advanced configuration
    page). The user's config.toml is not one of them."""
    chain = []
    d = os.path.abspath(project)
    while True:
        chain.append(d)
        if os.path.exists(os.path.join(d, ".git")):
            break
        parent = os.path.dirname(d)
        if parent == d:
            chain = chain[:1]
            break
        d = parent
    user = os.path.realpath(codex_config())
    files = [os.path.join(x, ".codex", "config.toml") for x in reversed(chain)]
    return [f for f in files if os.path.isfile(f) and os.path.realpath(f) != user]


def toml_servers(path, raw):
    try:
        import tomllib
    except ImportError:
        sys.exit("python3 3.11 or later is needed to read config.toml (tomllib)")
    try:
        return tomllib.loads(raw.decode()).get("mcp_servers") or {}
    except (ValueError, UnicodeDecodeError) as e:
        sys.exit(f"{path} is not valid TOML: {e}")


def codex(a):
    path = codex_config()
    raw = read_bytes(path)
    entry = None
    if a.action != "undo" and not os.path.exists(record_path(path, a.name)):
        # A project's .codex/config.toml comes before the user's file in
        # Codex's order of precedence; the kit does not change it, so a
        # server that one defines would not reach the kit.
        layers = [f for f in codex_project_files(a.project) if a.name in toml_servers(f, read_bytes(f))]
        if layers:
            sys.exit(f"{a.name} is defined in a project's config file of Codex ({', '.join(layers)}), which Codex "
                     f"reads above {path} for a trusted project. The kit changes only {path}, so Codex could keep "
                     "connecting to the server directly. Point that definition at the kit by hand "
                     f"({kit_url(a.name)}), or move the server to {path} and run this again.")
        if raw is not None:
            entry = toml_servers(path, raw).get(a.name)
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
    if real_place(path):
        print(f"{path} leads to {real_place(path)} (a symbolic link): apply writes that file, and the link stays,")
    print(f"and registers {a.name} in the kit ({servers_path()}) with the URL {shown(url)}"
          + (f", allowed tools {', '.join(a.allow_list)}" if a.allow_list is not None else ", every tool allowed")
          + (", tools that are not pinned allowed." if a.allow_unpinned else "."))
    print("The headers of the server stay as they are, and the agent sends them to the kit, which passes them on "
          "unchanged and never stores or shows them.")
    if reach_note(a.name, url):
        print(reach_note(a.name, url))
    if a.action == "plan" or not a.yes:
        if a.action == "apply":
            sys.exit("\napply needs --yes, after the user has agreed to the plan above")
        return
    register(a.name, url, a.allow_list, a.allow_unpinned)
    mode = stat.S_IMODE(os.stat(path).st_mode)
    write_file(path, new, mode)
    os.makedirs(os.path.dirname(rec), mode=0o700, exist_ok=True)
    record = {"kind": "url-swap", "path": os.path.abspath(path), "old": old_lit, "new": new_lit,
              "target": os.path.realpath(path), "applied_sha256": sha(new)}
    write_file(rec, json.dumps(record).encode(), 0o600)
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
    s = sub.add_parser("set")
    s.add_argument("name")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--allow", help="the tools that may run, separated by commas (replaces the list)")
    g.add_argument("--allow-more", help="tools to add to the allow-list, separated by commas")
    g.add_argument("--every-tool", action="store_true", help="remove the allow-list: every tool may run")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--allow-unpinned", dest="unpinned", action="store_const", const=True)
    g.add_argument("--no-allow-unpinned", dest="unpinned", action="store_const", const=False)
    s = sub.add_parser("remove")
    s.add_argument("name")
    s = sub.add_parser("url")
    s.add_argument("name")
    s = sub.add_parser("connect")
    s.add_argument("agent", choices=["claude-code", "codex"])
    s.add_argument("name")
    s.add_argument("action", choices=["plan", "apply", "undo"])
    s.add_argument("--yes", action="store_true", help="apply: the user has agreed to the plan")
    s.add_argument("--project", default=os.getcwd(), help="the project (default: this directory)")
    s.add_argument("--allow")
    s.add_argument("--allow-unpinned", action="store_true")
    s.add_argument("--outside-project", action="store_true",
                   help="claude-code: change .mcp.json also when a symbolic link leads out of the project; the user has "
                        "seen the file that plan names, and agreed")
    s = sub.add_parser("pins")
    s.add_argument("name", nargs="?")
    s = sub.add_parser("diff")
    s.add_argument("name")
    s.add_argument("tool", nargs="?")
    s = sub.add_parser("accept")
    s.add_argument("name")
    s.add_argument("tool")
    s.add_argument("hash", help="the hash that agent-kit-mcp diff printed for the change")
    s = sub.add_parser("clear")
    s.add_argument("name")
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
            print(f"{name}: {shown(e.get('url', ''))} -> {kit_url(name)}; {describe(e)}")
    elif a.cmd == "add":
        e = register(a.name, a.url, allow_list(a.allow), a.allow_unpinned)
        print(f"{servers_path()}: {a.name} registered ({describe(e)}). Run agent-kit-start to load it, and point the "
              f"agent at {kit_url(a.name)}.")
        note = reach_note(a.name, a.url)
        if note:
            print(note)
    elif a.cmd == "set":
        e = change(a.name, allow_list(a.allow), allow_list(a.allow_more), a.every_tool, a.unpinned)
        print(f"{servers_path()}: {a.name} {describe(e)}. Run agent-kit-start to load it.")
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
        out = control("POST", "/api/mcp/accept", {"server": a.name, "tool": a.tool, "hash": a.hash.lower()})
        print(f"{a.name}: accepted {', '.join(map(tool_shown, out.get('accepted', []))) or 'nothing (no change was waiting)'}"
              + (f"; another change of it waits: {SELF} diff {a.name} {shlex.quote(a.tool)}" if out.get("waiting") else ""))
        save_pins(quiet=True)
    elif a.cmd == "clear":
        out = control("POST", "/api/mcp/clear", {"server": a.name})
        print(f"{a.name}: " + ("cleared; the pins and the newest changes stay. A session that has not listed the tools again "
                               "since may still hold a description that the kit could not read or that you have not "
                               "accepted: reconnect the server in it" if out.get("cleared") else
                               "no mark of a list that the kit could not read, and no earlier change, waits"))
        save_pins(quiet=True)
    elif a.cmd == "forget":
        control("POST", "/api/mcp/forget", {"server": a.name, "tool": None})
        print(f"{a.name}: the pins and marks are removed; the next tools/list pins the tools again")
        save_pins(quiet=True)
    elif a.cmd == "save-pins":
        save_pins()


if __name__ == "__main__":
    main()
