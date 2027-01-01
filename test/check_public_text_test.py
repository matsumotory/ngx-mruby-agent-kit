#!/usr/bin/env python3
"""Tests of test/check_public_text.py. test/run.sh runs them:

    python3 -I test/check_public_text_test.py

The strings that the check must find (keys, local paths, addresses) are
put together at run time, so that this file holds none of them and passes
the check itself. The bodies of the keys are random values made for the
run: they are written into the file that AGENT_KIT_TEST_VALUES names, which
test/run.sh searches its output for, and no assertion prints them.
"""

import importlib.util
import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "check_public_text.py")

_spec = importlib.util.spec_from_file_location("check_public_text", SCRIPT)
cpt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cpt)

VALUES = os.environ.get("AGENT_KIT_TEST_VALUES", "")
if not VALUES:
    sys.exit("check_public_text_test: AGENT_KIT_TEST_VALUES is not set; test/run.sh names the file of the run's values")
# Random bodies: 20 hex digits, and 16 upper-case hex digits for the form of
# an AWS access key.
R = secrets.token_hex(10)
RU = secrets.token_hex(8).upper()
with open(VALUES, "a") as f:
    f.write(R + "\n" + RU + "\n")


def hide(text):
    return str(text).replace(R, "<made value>").replace(RU, "<made value>")


def j(*parts):
    return "".join(parts)


def kinds(line, stage2=False):
    patterns = cpt.STAGE1 + (cpt.STAGE2 if stage2 else [])
    return [k for k, _ in cpt.scan_line(line, patterns)]


class Case(unittest.TestCase):
    # A failure prints the message given, through hide(), and not the
    # values compared, which may hold a made value.
    longMessage = False


class SecretTest(Case):
    def test_key_shapes(self):
        samples = [
            j("AI", "za", R),
            j("sk", "-ant-", "api03-", R),
            j("sk", "-ant-", "oat01-", R),
            # The body that the provider issues may hold a dash among its
            # first characters.
            j("sk", "-ant-", "api03-", R[:2], "-", R[2:]),
            j("sk", "-ant-", "oat01-", R[:1], "-", R[1:3], "_", R[3:]),
            j("sk", "-ant-", "admin01-", "-", R),
            j("sk", "-proj-", R[:3], "-", R[3:]),
            j("sk", "-ant-", R),
            j("sk", "-proj-", R),
            j("sk", "-", R),
            j(R, "T3Bl", "bkFJ", R),
            j("ya", "29.", R),
            j("ey", "J", R, ".", R, "."),
            j("gh", "p_", R),
            j("github", "_pat_", R),
            j("AK", "IA", RU),
            j("xo", "xb-", R),
            j("-----BEGIN ", "RSA PRIVATE", " KEY-----"),
            j("-----BEGIN ", "PRIVATE", " KEY-----"),
        ]
        for n, s in enumerate(samples):
            with self.subTest(n=n):
                found = kinds("x = '%s'" % s)
                self.assertEqual(found, ["secret"], "sample %d: %s" % (n, found))

    def test_prefix_without_key(self):
        # A prefix that the proxy's code compares with holds no key.
        for s in [
            "token.start_with?('%s')" % j("sk", "-ant-", "oat"),
            "keys start with `%s` or `%s`" % (j("sk", "-ant-", "api"), j("sk", "-ant-", "usr-")),
            "an Admin API key starts with %s" % j("sk", "-ant-", "admin01-"),
            "the proxy compares `%s`, `%s` and `%s`" % (
                j("sk", "-ant-", "sid"), j("sk", "-ant-", "si-"), j("sk", "-ant-", "admin")),
            "a project key starts with %s..." % j("sk", "-proj-"),
            "<your API key>",
            "the task-runner and the risk-assessment",
        ]:
            with self.subTest(s=s):
                self.assertEqual(kinds(s), [], s)


class LocalPathTest(Case):
    def test_paths(self):
        samples = [
            j("/", "Users", "/alice/src/x"),
            j("--add-module=/", "home", "/alice/x"),
            j("cd ~ && ls /", "home", "/bob/"),
            j("/", "private", "/tmp/x"),
            j("/", "private", "/var/x"),
            j("/", "var", "/folders/ab/x"),
            j("/", "tmp", "/claude-502/-", "home", "-alice-src-x/0a/scratchpad"),
            j("C:", "\\", "Users", "\\", "alice", "\\", "x"),
            j("file://", "/", "Users", "/alice/x"),
            j("docker run -v", "/", "home", "/alice/src:/src"),
            j("cc -I", "/", "Users", "/alice/include"),
        ]
        for s in samples:
            with self.subTest(s=s):
                self.assertEqual(kinds(s), ["local path"], s)

    def test_allowed_paths(self):
        for s in [
            j("/", "home", "/runner/work/ngx-mruby-agent-kit/"),
            j("/", "home", "/user/"),
            j("/", "home", "/<name>/x"),
            j("/", "Users", "/<you>/x"),
            "/path/to/ngx-mruby-agent-kit",
            j("https://example.com/", "home", "/alice/x"),
            j("https://example.com/", "Users", "/alice/x"),
            "${TMPDIR:-/tmp}/agent-kit-run.XXXXXX",
            # The form of the hook field scratchpad_dir in the kit's tests.
            j("/", "tmp", "/claude-1000/x/scratchpad"),
            j("/srv/", "home", "/alice/x"),
            j("pre-v", "/", "home", "/alice/x"),
        ]:
            with self.subTest(s=s):
                self.assertEqual(kinds(s), [], s)


class EmailTest(Case):
    def test_address(self):
        for s in [
            j("mail ", "alice", "@", "corp.co.jp"),
            j("mailto:", "alice", "@", "corp.org"),
            j("write to ", "alice", "@", "corp.org", ": soon"),
        ]:
            with self.subTest(s=s):
                self.assertEqual(kinds(s), ["e-mail address"], s)

    def test_allowed(self):
        for s in [
            j("Co-Authored-By: X <", "noreply", "@", "anthropic.com>"),
            j("1+x@", "users.", "noreply.", "github.com"),
            j("t", "@", "example.invalid"),
            j("a", "@", "example.com"),
            j("https://user:pass", "@", "api.example.net:8080/"),
            j("https://user:pass", "@", "host.io/"),
            "x = @ivar.method",
            j("git clone ", "git", "@", "github.com", ":matsumotory/ngx-mruby-agent-kit.git"),
            j("ssh://", "git", "@", "github.com", "/matsumotory/ngx-mruby-agent-kit.git"),
            "/plugin install ngx-mruby-agent-kit@ngx-mruby-agent-kit",
        ]:
            with self.subTest(s=s):
                self.assertEqual(kinds(s), [], s)

    def test_dependabot_trailer(self):
        address = j("support", "@", "github.com")
        self.assertEqual(kinds(j("Signed-off-by: dependabot[bot] <", address, ">")), [])
        for s in [
            j("write to ", address),
            j("Signed-off-by: alice <", address, ">"),
            j("Signed-off-by: dependabot[bot] <", "alice", "@", "corp.org", ">"),
            j("see Signed-off-by: dependabot[bot] <", address, ">"),
            j("Signed-off-by: dependabot[bot] <", address, "> ", "alice", "@", "corp.org"),
        ]:
            with self.subTest(s=s):
                self.assertEqual(kinds(s), ["e-mail address"], s)


class WhoDecidedTest(Case):
    def test_found(self):
        for s in [
            j("The ", "owner", " decided on 2026-10-04 that"),
            j("as the ", "owner", " said"),
            j("the ", "owner", "'s decision of 2026-11-02"),
            j("decided by ", "the ", "owner"),
            j("本人", "の指示で"),
            j("ユーザー", "の指摘により"),
            j("オーナー", "の決定で"),
            j("プロジェクト", "オーナー", "の指示で"),
            j("the ", "owner", " answered that"),
            j("as the ", "owner", " clarified"),
            j("オーナー", "は、この語を使うと決めました"),
            j("本人", "は先に出すことを選びました"),
            j("オーナー", "が決めた範囲"),
        ]:
            with self.subTest(s=s):
                self.assertEqual(kinds(s), ["who decided"], s)

    def test_role_in_a_procedure(self):
        for s in [
            "the owner of the pull request merges it",
            "and asks the repository's owner instead of merging",
            j("the resource ", "owner", " decided"),
            j("the resource ", "owner", "'s choice"),
            j("エンド", "ユーザー", "の指示に従う"),
            j("ユーザー", "は設定を選びます"),
            j("オーナー", "は、リリースを公開するかを決めます"),
            j("リソース", "オーナー", "は同意を求められる"),
        ]:
            with self.subTest(s=s):
                self.assertEqual(kinds(s), [], s)


class Stage2Test(Case):
    def test_found(self):
        cases = [
            (j("~", "/code/x"), "home path"),
            (j("in Docker ", "Desktop"), "developer's machine"),
            (j("on an arm64 ", "Mac"), "developer's machine"),
            (j("on this ", "Mac"), "developer's machine"),
            (j("Mac", "Book"), "developer's machine"),
            (j("Ros", "etta"), "developer's machine"),
            (j("手元の", "Mac"), "developer's machine"),
            (j("the ", "leader"), "division of the work"),
            (j("took ", "over the PR"), "division of the work"),
            (j("引き", "取って"), "division of the work"),
            (j("checked on granted ", "credits"), "credits for the work"),
            (j("付与の", "クレジット"), "credits for the work"),
        ]
        for s, kind in cases:
            with self.subTest(s=s):
                self.assertEqual(kinds(s, stage2=True), [kind], s)
                # Files are read with stage 1 only.
                self.assertEqual(kinds(s), [], s)

    def test_words_of_the_kit(self):
        # The kit's own text: sessions of the agents, their subagents, the
        # providers' billing, the files where an agent keeps its settings,
        # and the conditions that a result depends on.
        for s in [
            "the session that counts a request with a repeated session header",
            "a subagent's thread has a conversation id of its own",
            "the providers answer a used-up credit balance with 429",
            "the free tier of the Gemini API",
            "API キーの従量課金とクレジット残高",
            "このセッションの予算と別のセッション",
            "writes ~/.codex/config.toml and ~/.claude/settings.json",
            "Claude Code saves its state in ~/.claude.json",
            "macOS runs it in a Linux container",
            "in an ubuntu:24.04 container on linux/arm64",
            "Claude Code, Codex CLI, Antigravity CLI and the Gemini API",
        ]:
            with self.subTest(s=s):
                self.assertEqual(kinds(s, stage2=True), [], s)


class CredentialsTest(Case):
    def test_check_files_reads_the_same_forms(self):
        # test/check_files.py runs on import, so its source is read: it
        # takes CREDENTIALS from this module and holds no form of its own.
        with open(os.path.join(HERE, "check_files.py"), encoding="utf-8") as f:
            source = f.read()
        self.assertIn("_check_public_text.CREDENTIALS", source, "check_files.py reads CREDENTIALS")
        self.assertNotIn('rb"AIza', source, "check_files.py holds no form of its own")


def run(args, cwd):
    return subprocess.run([sys.executable, "-I", SCRIPT] + args, cwd=cwd,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True)


class CommandTest(Case):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name
        self.git("init", "-q")
        self.write("README.md", "ngx-mruby-agent-kit\n")
        self.commit("base")
        self.base = self.git("rev-parse", "HEAD").strip()

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(
            ["git", "-c", "init.defaultBranch=main", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"] + list(args),
            cwd=self.repo, check=True, stdout=subprocess.PIPE,
            universal_newlines=True).stdout

    def write(self, path, text):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def test_clean(self):
        self.write("docs/a.md", "line one\nline two\n")
        self.commit("docs: add a page")
        result = run([self.base, "HEAD"], self.repo)
        self.assertEqual(result.returncode, 0, hide(result.stdout + result.stderr))
        self.assertEqual(result.stdout, "", hide(result.stdout))
        # The last line says what was read, also that no title or
        # description was given.
        self.assertEqual(result.stderr.splitlines()[-1],
                         "check_public_text: no findings (added lines: 2, lines of the commits: 2, "
                         "commit messages: 1, "
                         "title: not given, description: not given)", result.stderr)
        title = os.path.join(self.repo, "title.txt")
        body = os.path.join(self.repo, "body.txt")
        for path in (title, body):
            with open(path, "w") as f:
                f.write("docs: add a page\n")
        result = run([self.base, "HEAD", "--title-file", title, "--body-file", body], self.repo)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr.splitlines()[-1],
                         "check_public_text: no findings (added lines: 2, lines of the commits: 2, "
                         "commit messages: 1, "
                         "title: read, description: read)", result.stderr)

    def test_findings(self):
        key = j("sk", "-ant-", "api03-", R)
        made = j("sk", "-ant-", R)
        self.write("docs/a.md", "line one\nkey %s\n" % key)
        self.write("test/b.py", "x = 1\ny = '%s'\n" % made)
        self.commit(j("docs: checked in Docker ", "Desktop"))
        body = os.path.join(self.repo, "body.txt")
        with open(body, "w") as f:
            f.write("ok\n%s\n" % j("~", "/x"))
        result = run([self.base, "HEAD", "--body-file", body], self.repo)
        out = result.stdout
        self.assertEqual(result.returncode, 1, hide(out + result.stderr))
        self.assertIn("docs/a.md, line 2: secret:", out, hide(out))
        self.assertIn("test/b.py, line 2: secret:", out, hide(out))
        self.assertIn("line 1: developer's machine:", out, hide(out))
        self.assertIn("the body of the pull request, line 2: home path:", out, hide(out))
        self.assertFalse(R in out + result.stderr, "the output holds the made value")
        self.assertEqual(len(out.splitlines()), 4, hide(out))
        self.assertEqual(result.stderr.splitlines()[-1],
                         "check_public_text: 3 finding(s) (added lines: 4, lines of the commits: 4, "
                         "commit messages: 1, "
                         "title: not given, description: read). Do what each line says; "
                         "the rules are in \"What public records hold\" in AGENTS.md.", hide(result.stderr))

    def test_added_line_that_starts_with_two_plus_signs(self):
        # In a hunk, "+++ " is an added line, not the header of a file.
        path = j("/", "Users", "/alice/x")
        self.write("proxy/a.rb", "c = 0\n")
        self.commit("proxy: a")
        base = self.git("rev-parse", "HEAD").strip()
        self.write("proxy/a.rb", "c = 0\n++ counter;\n# %s\n" % path)
        self.commit("proxy: count")
        result = run([base, "HEAD"], self.repo)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(result.stdout.splitlines(),
                         ["proxy/a.rb, line 3: local path: " + cpt.FIX_PATH], result.stdout)

    def test_file_names_that_git_quotes(self):
        path = j("/", "Users", "/alice/x")
        for name in ["docs/日本語.md", "docs/a b.md", 'docs/q"t.md']:
            with self.subTest(name=name):
                self.write(name, "x %s\n" % path)
                self.commit("docs: add a page")
                result = run([self.base, "HEAD"], self.repo)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("%s, line 1: local path:" % name, result.stdout, result.stdout)

    def test_event_file(self):
        event = os.path.join(self.repo, "event.json")
        with open(event, "w", encoding="utf-8") as f:
            json.dump({"pull_request": {"title": j("on this ", "Mac"),
                                        "body": "ok\n" + "あ" * 70000 + "\n" +
                                                j("~", "/x")}}, f)
        result = run([self.base, "HEAD", "--event-file", event], self.repo)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "the title of the pull request, line 1: developer's machine: " + cpt.FIX_MACHINE,
            "the body of the pull request, line 3: home path: " + cpt.FIX_HOME], result.stdout)
        with open(event, "w", encoding="utf-8") as f:
            json.dump({"pull_request": {"title": "docs: a page", "body": None}}, f)
        result = run([self.base, "HEAD", "--event-file", event], self.repo)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr.splitlines()[-1],
                         "check_public_text: no findings (added lines: 0, lines of the commits: 0, "
                         "commit messages: 0, "
                         "title: read, description: read)", result.stderr)

    def test_stage2_is_not_for_files(self):
        self.write("docs/a.md", j("run it in Docker ", "Desktop\n"))
        self.commit("docs: add a page")
        result = run([self.base, "HEAD"], self.repo)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_merge_commits_of_the_branch_are_read(self):
        # A branch that took in main: the message of its own merge goes to
        # main with the pull request and is read; the commits and the merges
        # that are on main already are not.
        main = self.git("rev-parse", "--abbrev-ref", "HEAD").strip()
        self.git("checkout", "-q", "-b", "topic")
        self.write("docs/a.md", "a\n")
        self.commit("docs: a")
        self.git("checkout", "-q", "-b", "other", main)
        self.write("docs/b.md", j("The ", "owner", " decided this.\n"))
        self.commit(j("docs: b, on this ", "Mac"))
        self.git("checkout", "-q", main)
        self.git("merge", "-q", "--no-ff", "-m", j("other, on this ", "Mac"), "other")
        self.git("checkout", "-q", "topic")
        self.git("merge", "-q", "--no-ff", "-m", "Merge branch 'main' into topic", main)
        result = run([main, "topic"], self.repo)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("(added lines: 1, lines of the commits: 1, commit messages: 2,",
                      result.stderr, result.stderr)
        self.git("commit", "-q", "--amend", "-m", j("merge on this ", "Mac"))
        merge = self.git("rev-parse", "HEAD").strip()
        result = run([main, "topic"], self.repo)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "the message of commit %s, line 1: developer's machine: %s"
            % (merge[:12], cpt.FIX_KEPT_MESSAGE)], result.stdout)

    def test_message_that_no_commit_can_change(self):
        # A later commit does not change a message, so a check that failed
        # here could pass again only after a rewrite of the branch.
        self.write("docs/a.md", "a\n")
        self.commit(j("docs: a\n\nWritten in Docker ", "Desktop"))
        first = self.git("rev-parse", "HEAD").strip()
        self.write("docs/b.md", "b\n")
        self.commit("docs: b")
        result = run([self.base, "HEAD"], self.repo)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "the message of commit %s, line 3: developer's machine: %s"
            % (first[:12], cpt.FIX_KEPT_MESSAGE)], result.stdout)
        self.assertIn(cpt.ADVICE, result.stderr, result.stderr)

    def test_secret_in_a_message(self):
        # It has to be revoked, and no commit does that.
        self.write("docs/a.md", "a\n")
        self.commit("docs: a\n\nkey %s\n" % j("sk", "-ant-", "api03-", R))
        first = self.git("rev-parse", "HEAD").strip()
        self.write("docs/b.md", "b\n")
        self.commit("docs: b")
        result = run([self.base, "HEAD"], self.repo)
        self.assertEqual(result.returncode, 1, hide(result.stdout + result.stderr))
        self.assertEqual(result.stdout.splitlines(), [
            "the message of commit %s, line 3: secret: %s"
            % (first[:12], cpt.FIX_MESSAGE_SECRET)], hide(result.stdout))
        self.assertIn(cpt.ADVICE, result.stderr, hide(result.stderr))
        self.assertFalse(R in result.stdout + result.stderr, "the output holds the made value")

    def test_secret_that_a_later_commit_removes(self):
        # The merge takes both commits to main, so the head is not enough.
        self.write("docs/a.md", "one\nkey %s\n" % j("sk", "-ant-", "api03-", R))
        self.commit("docs: a")
        first = self.git("rev-parse", "HEAD").strip()
        self.write("docs/a.md", "one\n")
        self.commit("docs: a, without the line")
        result = run([self.base, "HEAD"], self.repo)
        self.assertEqual(result.returncode, 1, hide(result.stdout + result.stderr))
        self.assertEqual(result.stdout.splitlines(), [
            "docs/a.md, line 2 in commit %s: secret: %s" % (first[:12], cpt.FIX_KEPT_SECRET)],
            hide(result.stdout))
        self.assertIn(cpt.ADVICE, result.stderr, hide(result.stderr))
        self.assertFalse(R in result.stdout + result.stderr, "the output holds the made value")

    def test_path_that_a_later_commit_removes(self):
        # A new commit has repaired the head, so the check passes; it still
        # names the commit that keeps the line.
        self.write("docs/a.md", "see %s\n" % j("/", "Users", "/alice/x"))
        self.commit("docs: a")
        first = self.git("rev-parse", "HEAD").strip()
        result = run([self.base, "HEAD"], self.repo)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        # A line of the head is reported once, not again for its commit.
        self.assertEqual(result.stdout.splitlines(),
                         ["docs/a.md, line 1: local path: " + cpt.FIX_PATH], result.stdout)
        self.write("docs/a.md", "see /path/to/x\n")
        self.commit("docs: a, with an example path")
        result = run([self.base, "HEAD"], self.repo)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "docs/a.md, line 1 in commit %s: local path: %s" % (first[:12], cpt.FIX_KEPT)],
            result.stdout)
        self.assertIn(cpt.ADVICE, result.stderr, result.stderr)
        self.assertEqual(result.stderr.splitlines()[-1],
                         "check_public_text: no findings, 1 line(s) that only a commit holds "
                         "(added lines: 1, lines of the commits: 2, commit messages: 2, "
                         "title: not given, description: not given)", result.stderr)

    def conflict(self):
        """A merge of main into topic that stops at a conflict in docs/a.md."""
        main = self.git("rev-parse", "--abbrev-ref", "HEAD").strip()
        self.write("docs/a.md", "one\ntwo\nthree\n")
        self.commit("docs: a")
        self.git("checkout", "-q", "-b", "topic")
        self.write("docs/a.md", "one\ntopic\nthree\n")
        self.commit("docs: topic")
        self.git("checkout", "-q", main)
        self.write("docs/a.md", "one\n%s\nthree\n" % j("/", "Users", "/bob/x"))
        self.commit("docs: main")
        self.git("checkout", "-q", "topic")
        with self.assertRaises(subprocess.CalledProcessError):
            self.git("merge", "-q", main)
        return main

    def test_line_written_in_a_merge(self):
        # What the resolution of a conflict writes is in no parent. What it
        # takes from main is published already.
        main = self.conflict()
        self.write("docs/a.md", "one\ntopic\n%s\nkey %s\nthree\n" % (
            j("/", "Users", "/bob/x"), j("sk", "-ant-", "api03-", R)))
        self.commit("Merge branch 'main' into topic")
        merge = self.git("rev-parse", "HEAD").strip()
        result = run([main, "topic"], self.repo)
        self.assertEqual(result.returncode, 1, hide(result.stdout + result.stderr))
        self.assertEqual(result.stdout.splitlines(),
                         ["docs/a.md, line 4: secret: " + cpt.FIX_SECRET], hide(result.stdout))
        self.write("docs/a.md", "one\ntopic\nthree\n")
        self.commit("docs: a, without the line")
        result = run([main, "topic"], self.repo)
        self.assertEqual(result.returncode, 1, hide(result.stdout + result.stderr))
        self.assertEqual(result.stdout.splitlines(), [
            "docs/a.md, line 4 in commit %s: secret: %s" % (merge[:12], cpt.FIX_KEPT_SECRET)],
            hide(result.stdout))

    def test_line_written_in_a_merge_of_three_parents(self):
        main = self.git("rev-parse", "--abbrev-ref", "HEAD").strip()
        for name in ["one", "two"]:
            self.git("checkout", "-q", "-b", name, self.base)
            self.write("docs/%s.md" % name, name + "\n")
            self.commit("docs: " + name)
        self.git("checkout", "-q", main)
        self.write("docs/three.md", "three\n")
        self.commit("docs: three")
        self.git("merge", "-q", "--no-commit", "one", "two")
        self.write("docs/four.md", "key %s\n" % j("sk", "-ant-", "api03-", R))
        self.commit("Merge one and two")
        merge = self.git("rev-list", "--parents", "-n", "1", "HEAD").split()
        self.assertEqual(len(merge), 4, "the merge has three parents")
        os.remove(os.path.join(self.repo, "docs/four.md"))
        self.commit("docs: remove four")
        result = run([self.base, "HEAD"], self.repo)
        self.assertEqual(result.returncode, 1, hide(result.stdout + result.stderr))
        self.assertEqual(result.stdout.splitlines(), [
            "docs/four.md, line 1 in commit %s: secret: %s" % (merge[0][:12], cpt.FIX_KEPT_SECRET)],
            hide(result.stdout))

    def test_commits_of_the_base_are_not_read(self):
        main = self.git("rev-parse", "--abbrev-ref", "HEAD").strip()
        self.git("checkout", "-q", "-b", "topic")
        self.write("docs/b.md", "b\n")
        self.commit("docs: b")
        self.git("checkout", "-q", main)
        self.write("docs/a.md", "key %s\n" % j("sk", "-ant-", "api03-", R))
        self.commit("docs: a")
        self.write("docs/a.md", "a\n")
        self.commit("docs: a, without the line")
        self.git("checkout", "-q", "topic")
        self.git("merge", "-q", "--no-ff", "-m", "Merge branch 'main' into topic", main)
        result = run([main, "topic"], self.repo)
        self.assertEqual(result.returncode, 0, hide(result.stdout + result.stderr))
        self.assertEqual(result.stdout, "", hide(result.stdout))

    def test_settings_of_git_that_change_a_diff(self):
        for name, value in [("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"),
                            ("log.showRoot", "false"), ("color.ui", "always"),
                            ("log.showSignature", "true")]:
            self.git("config", name, value)
        # A commit without a parent, whose whole tree is new.
        self.git("checkout", "-q", "--orphan", "topic")
        self.write("docs/a.md", "key %s\n" % j("sk", "-ant-", "api03-", R))
        self.commit("docs: a")
        root = self.git("rev-parse", "HEAD").strip()
        self.write("docs/a.md", "see %s\n" % j("/", "Users", "/alice/x"))
        self.commit("docs: a, without the line")
        self.git("merge", "-q", "--allow-unrelated-histories", "-m", "Merge the base", self.base)
        result = run([self.base, "HEAD"], self.repo)
        self.assertEqual(result.returncode, 1, hide(result.stdout + result.stderr))
        self.assertEqual(result.stdout.splitlines(), [
            "docs/a.md, line 1: local path: " + cpt.FIX_PATH,
            "docs/a.md, line 1 in commit %s: secret: %s" % (root[:12], cpt.FIX_KEPT_SECRET)],
            hide(result.stdout))

    def test_all(self):
        self.write("docs/a.md", j("The ", "owner", " decided this.\n"))
        self.commit("docs: add a page")
        result = run(["--all"], self.repo)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("docs/a.md, line 1: who decided:", result.stdout, result.stdout)
        self.assertIn("(tracked files: 2, title: not given, description: not given)",
                      result.stderr, result.stderr)

    def test_usage(self):
        self.assertEqual(run([], self.repo).returncode, 2)


if __name__ == "__main__":
    unittest.main()
