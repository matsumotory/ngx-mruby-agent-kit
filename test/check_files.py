"""Checks of the tracked files that need no Docker.

- Every relative link of a Markdown file points at a file or directory
  that git tracks (anchors are not checked).
- No tracked file contains the home directory of a person's machine
  (/Users/<name>/ or /home/<name>/), which would leak a local path. Files
  that are not UTF-8 text are searched as bytes.
- No Python bytecode (__pycache__/, .pyc) is tracked: it holds the absolute
  path of the checkout where it was written.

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

for p in tracked:
    if "__pycache__/" in p or p.endswith((".pyc", ".pyo")):
        errors.append(f"{p}: Python bytecode is not tracked (it holds the path of the checkout)")
    try:
        raw = open(p, "rb").read()
    except (IsADirectoryError, FileNotFoundError):
        continue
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
