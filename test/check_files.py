"""Checks of the tracked files that need no Docker.

- Every relative link of a Markdown file points at a file or directory
  that git tracks (anchors are not checked).
- No tracked file contains the home directory of a person's machine
  (/Users/<name>/ or /home/<name>/), which would leak a local path. Files
  that are not UTF-8 text are searched as bytes.
- No Python bytecode (__pycache__/, .pyc) is tracked: it holds the absolute
  path of the checkout where it was written.
- No tracked file holds a value in the form of a provider's key or token
  (AGENTS.md, "Build and test"; the forms are CREDENTIALS of
  test/check_public_text.py): the tests make their credentials when they
  run. A prefix alone, as the documents and the proxy's code name it
  (sk-ant-oat, sk-), is not a value. A finding names the file and the line,
  never the value.
- A workflow's job whose condition reads pull_request.draft has another
  name in a draft than its id, which is the name that a required check has.
  GitHub counts a skipped job as a pass of a required check.

Run from the root of the checkout: python3 -I test/check_files.py
"""
import importlib.util
import os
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
job = re.compile(r"^  ([A-Za-z0-9_-]+):[^\n]*\n((?:    .*\n)+)", re.M)
job_if = re.compile(r"^    if:.*(?:\n {5,}.*)*", re.M)
draft_name = re.compile(
    r"^    name: \$\{\{ github\.event\.pull_request\.draft && '([^']+)' \|\| '([^']+)' \}\}(?: +#.*)?$", re.M)
# The forms of the providers' keys and tokens, and the forms that the tests
# make at run time, are listed once, in CREDENTIALS of
# test/check_public_text.py, which reads the text that a pull request
# publishes with them. It is loaded by its path, since python3 -I leaves
# the directory of this script out of the module search path.
_spec = importlib.util.spec_from_file_location(
    "check_public_text", os.path.join(os.path.dirname(os.path.abspath(__file__)), "check_public_text.py"))
_check_public_text = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_check_public_text)
credentials = [(name, re.compile(form.encode())) for name, form in _check_public_text.CREDENTIALS]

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
    if p.startswith(".github/workflows/"):
        lines = [s.rstrip() for s in text.splitlines()]
        lines = [s for s in lines if s and not s.lstrip().startswith("#")]
        for name, body in job.findall(("\n".join(lines) + "\n").split("\njobs:", 1)[-1]):
            condition = job_if.search(body)
            if not condition or "pull_request.draft" not in condition.group():
                continue
            m = draft_name.search(body)
            if not m or m.group(1) == name or m.group(2) != name:
                errors.append(f"{p}: the job {name} is skipped in a draft and needs another name there")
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
