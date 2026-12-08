#!/bin/sh
# Runs every check of the repository. CI runs this same command
# (.github/workflows/test.yml); run it before a pull request is marked ready.
set -eu
cd "$(dirname "$0")/.."

echo "== tracked files"
python3 -I test/check_files.py

echo "test/run.sh: all checks passed"
