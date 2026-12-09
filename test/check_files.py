"""Checks of the tracked files that need no Docker.

- Every relative link of a Markdown file points at a file or directory
  that git tracks (anchors are not checked).
- No tracked file contains the home directory of a person's machine
  (/Users/<name>/ or /home/<name>/), which would leak a local path. Files
  that are not UTF-8 text are searched as bytes.
- No Python bytecode (__pycache__/, .pyc) is tracked: it holds the absolute
  path of the checkout where it was written.
- No tracked file holds a value in the form of a provider's key or token
  (AGENTS.md, "Build and test"): the tests make their credentials when they
  run. A prefix alone, as the documents and the proxy's code name it
  (sk-ant-oat, sk-), is not a value. A finding names the file and the line,
  never the value.

Run from the root of the checkout: python3 -I test/check_files.py
"""
import re
import subprocess
import sys

tracked = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True).stdout.decode().split("\0")
tracked = [p for p in tracked if p]
paths = set(tracked)
dirs = set()
for p in tracked:
    parts = p.split("/")
    for i in range(1, len(parts)):
        dirs.add("/".join(parts[:i]))

errors = []
link = re.compile(r"\]\(([^)\s]+)\)")
home = re.compile(r"/(Users|home)/[A-Za-z0-9._-]+/")
home_bytes = re.compile(rb"/(Users|home)/[A-Za-z0-9._-]+/")
# The forms of the providers' keys and tokens, and the forms that the tests
# make at run time (a prefix followed by random hex, with or without a dash
# between them). Each needs a body of 8 or more letters, digits or
# underscores after its prefix, so a prefix that a document names
# (sk-ant-oat, sk-ant-admin01-) does not match.
credentials = [
    ("a Google API key", rb"AIza[0-9A-Za-z_-]{20,}"),
    ("an Anthropic key or token", rb"(?<![A-Za-z0-9])sk-ant-(?:[a-z]+[0-9]*-?)?[A-Za-z0-9_]{8,}"),
    ("an OpenAI key", rb"(?<![A-Za-z0-9])sk-(?:(?:proj|svcacct|admin)-)?[A-Za-z0-9_]{8,}"),
    ("an OpenAI key", rb"[A-Za-z0-9_-]{4,}T3BlbkFJ"),
    ("a Google OAuth token", rb"ya29\.[A-Za-z0-9_-]{8,}"),
    ("a JWT", rb"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\."),
    ("a GitHub token", rb"gh[pousr]_[A-Za-z0-9]{20,}"),
    ("a GitHub token", rb"github_pat_[A-Za-z0-9_]{20,}"),
    ("an AWS access key", rb"AKIA[0-9A-Z]{16}"),
    ("a Slack token", rb"xox[abpr]-[0-9A-Za-z-]{8,}"),
    ("a private key", rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]
credentials = [(name, re.compile(form)) for name, form in credentials]

for p in tracked:
    if "__pycache__/" in p or p.endswith((".pyc", ".pyo")):
        errors.append(f"{p}: Python bytecode is not tracked (it holds the path of the checkout)")
    try:
        raw = open(p, "rb").read()
    except (IsADirectoryError, FileNotFoundError):
        continue
    for name, form in credentials:
        for m in form.finditer(raw):
            line = raw.count(b"\n", 0, m.start()) + 1
            errors.append(f"{p}:{line}: holds a value in the form of {name}")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        if home_bytes.search(raw):
            errors.append(f"{p}: contains a local home directory path")
        continue
    if p != "test/check_files.py" and home.search(text):
        errors.append(f"{p}: contains a local home directory path")
    if not p.endswith(".md"):
        continue
    base = p.rsplit("/", 1)[0] if "/" in p else ""
    for target in link.findall(text):
        if re.match(r"^[a-z]+:", target) or target.startswith("#"):
            continue
        target = target.split("#", 1)[0]
        parts = (base.split("/") if base else []) + target.split("/")
        norm = []
        for part in parts:
            if part in ("", "."):
                continue
            if part == "..":
                if norm:
                    norm.pop()
                continue
            norm.append(part)
        resolved = "/".join(norm)
        if resolved not in paths and resolved not in dirs:
            errors.append(f"{p}: link to {target} does not resolve to a tracked file")

for e in errors:
    print(e)
print(f"check_files: {len(tracked)} tracked files, {len(errors)} problem(s)")
sys.exit(1 if errors else 0)
