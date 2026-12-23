#!/usr/bin/env python3
"""Check that a change of what the plugins install raises their version.

    python3 -I test/check_version.py BASE [HEAD]

An agent keeps the copy of a plugin that it installed until the version in
the plugin's manifest changes (Claude Code's page "Versions and updates";
Antigravity CLI's page "Build plugins" asks for a new version with every
release), so a change that leaves the version as it is reaches no one who
has the plugin already.

- The manifests of the three plugins name one version, X.Y.Z.
- When HEAD (the default) changed, since its merge base with BASE, a file
  that an installed plugin uses (INSTALLED below), that version is higher
  than the one of BASE. It is compared with BASE itself, not with the merge
  base, so that two changes that both raised 1.0.0 to 1.0.1 are told apart
  once one of them is on BASE.

It reads commits only, never the working tree. It exits with 1 when the
version has to be raised, and with 2 on a usage or git error.
"""
import json
import re
import subprocess
import sys

MANIFESTS = [".claude-plugin/plugin.json", ".codex-plugin/plugin.json", ".antigravity-plugin/plugin.json"]
# What an installed plugin runs or shows: the manifests, the hooks, the
# skills, the commands and scripts, the proxy with its rules and dashboard,
# and the compose file with the image.
INSTALLED = MANIFESTS + ["hooks.json", "compose.yaml", "antigravity/", "bin/", "claude-code/", "codex/", "proxy/",
                         "scripts/"]


def git(*args):
    p = subprocess.run(["git", *args], capture_output=True)
    if p.returncode:
        print(f"check_version: git {args[0]} failed: {p.stderr.decode(errors='replace').strip()}", file=sys.stderr)
        sys.exit(2)
    return p.stdout


def version(commit):
    """The version of the plugins at commit, as numbers."""
    found = {}
    for path in MANIFESTS:
        value = json.loads(git("show", f"{commit}:{path}")).get("version")
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
            sys.exit(f"check_version: the version of {path} is not X.Y.Z")
        found[path] = value
    if len(set(found.values())) != 1:
        sys.exit("check_version: the manifests name different versions: "
                 + ", ".join(f"{p} {v}" for p, v in found.items()))
    return tuple(int(n) for n in found[MANIFESTS[0]].split("."))


def main():
    if len(sys.argv) not in (2, 3):
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        sys.exit(2)
    base, head = sys.argv[1], (sys.argv + ["HEAD"])[2]
    now = version(head)
    since = git("merge-base", base, head).decode().strip()
    names = git("diff", "--name-only", "--no-renames", "-z", since, head, "--").decode().split("\0")
    changed = [n for n in names if n and any(n == i or (i.endswith("/") and n.startswith(i)) for i in INSTALLED)]
    text = ".".join(map(str, now))
    if not changed:
        print(f"check_version: version {text}; no file that an installed plugin uses changed")
        return
    before = version(base)
    if now <= before:
        sys.exit(f"check_version: {len(changed)} file(s) that an installed plugin uses changed ({', '.join(changed[:5])}"
                 f"{', ...' if len(changed) > 5 else ''}), but the version is {text} and that of the base "
                 f"{'.'.join(map(str, before))}: raise \"version\" in {', '.join(MANIFESTS)}")
    print(f"check_version: version {text}, above {'.'.join(map(str, before))} of the base; {len(changed)} changed file(s) "
          "of an installed plugin")


if __name__ == "__main__":
    main()
