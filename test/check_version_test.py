"""Tests of test/check_version.py, on repositories that it makes in a
temporary directory.

    python3 -I test/check_version_test.py
"""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECK = os.path.join(ROOT, "test", "check_version.py")
MANIFESTS = [".claude-plugin/plugin.json", ".codex-plugin/plugin.json", ".antigravity-plugin/plugin.json"]
failures = 0


def check(cond, name, detail=""):
    global failures
    print(f"ok - {name}" if cond else f"not ok - {name} {detail}")
    failures += 0 if cond else 1


with tempfile.TemporaryDirectory() as repo:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(HOME=repo, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")

    def git(*args):
        return subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True).stdout.decode().strip()

    def commit(files):
        for path, text in files.items():
            full = os.path.join(repo, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as f:
                f.write(text)
        git("add", "-A")
        git("commit", "-q", "-m", "x")

    def versions(*values):
        return {p: json.dumps({"name": "x", "version": v}) for p, v in zip(MANIFESTS, values)}

    def branch(name, *commits, start="main"):
        git("checkout", "-q", "-b", name, start)
        for files in commits:
            commit(files)
        return run("main", name)

    def run(*args):
        p = subprocess.run([sys.executable, "-I", CHECK, *args], cwd=repo, env=env, capture_output=True)
        return p.returncode, (p.stdout + p.stderr).decode()

    git("init", "-q", "-b", "main")
    commit(dict(versions("0.9.0", "0.9.0", "0.9.0"), **{"proxy/a.rb": "1\n", "README.md": "1\n", "compose.yaml": "1\n"}))

    code, out = branch("docs", {"README.md": "2\n", "docs/x.md": "1\n", "test/x.py": "1\n"})
    check(code == 0, "a change of documents and tests needs no new version", out)
    for path in ("proxy/a.rb", "compose.yaml", "bin/x", "scripts/x.py", "hooks.json", "claude-code/skills/x/SKILL.md",
                 "codex/hooks/hooks.json", "antigravity/skills/x/SKILL.md"):
        code, out = branch("same-" + path.replace("/", "-"), {path: "2\n"})
        check(code == 1 and path in out and "raise" in out, f"a change of {path} without a new version is refused", out)
    code, out = branch("raised", {"proxy/a.rb": "2\n"}, versions("0.10.0", "0.10.0", "0.10.0"))
    check(code == 0, "a change of proxy/ with 0.10.0 after 0.9.0 passes", out)
    code, out = branch("lower", dict(versions("0.8.9", "0.8.9", "0.8.9"), **{"proxy/a.rb": "2\n"}))
    check(code == 1, "a lower version is refused", out)
    code, out = branch("two", dict(versions("0.9.1", "0.9.1", "0.9.0"), **{"proxy/a.rb": "2\n"}))
    check(code == 1 and "different versions" in out, "the three manifests name one version", out)
    code, out = branch("form", versions("0.9.1-x", "0.9.1-x", "0.9.1-x"))
    check(code == 1 and "X.Y.Z" in out, "a version of another form is refused", out)

    # Two branches raise 0.9.0 to 0.9.1; one of them is merged first.
    git("checkout", "-q", "-b", "second", "main")
    commit(dict(versions("0.9.1", "0.9.1", "0.9.1"), **{"proxy/b.rb": "2\n"}))
    git("checkout", "-q", "main")
    commit(dict(versions("0.9.1", "0.9.1", "0.9.1"), **{"proxy/a.rb": "2\n"}))
    code, out = run("main", "second")
    check(code == 1, "the version of the base as it is now counts, not that of the merge base", out)
    code, out = run("main", "main")
    check(code == 0, "nothing changed since the base: no new version", out)
    code, out = run("no-such-ref")
    check(code == 2, "a base that is not there is an error, not a pass", out)

print(f"check_version_test: {failures} failure(s)")
sys.exit(1 if failures else 0)
