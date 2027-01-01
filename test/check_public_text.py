#!/usr/bin/env python3
"""Check the text that a pull request publishes ("What public records hold"
in AGENTS.md).

    python3 -I test/check_public_text.py BASE HEAD [--title-file F] [--body-file F]
    python3 -I test/check_public_text.py BASE HEAD --event-file F
    python3 -I test/check_public_text.py --all

With BASE and HEAD, it reads:

- the lines that HEAD adds since its merge base with BASE, outside binary
  files, with the patterns of stage 1;
- every commit of BASE..HEAD, merges included, because the merge commit of
  a pull request takes every commit of its branch to main: the lines that
  the commit adds, also those that a later commit removes, with the
  patterns of stage 1, and its message, with the patterns of stages 1 and
  2. Of a merge, the lines are those that none of its parents has: what the
  resolution of a conflict wrote. The commits that BASE has are published
  already and are not read;
- the title and the body of the pull request, from the files given, or
  from the event payload of GitHub Actions (--event-file), with the
  patterns of stages 1 and 2.

With --all, it reads every file that git tracks, outside binary files,
with the patterns of stage 1. That shows whether a pattern matches text
that the rules allow.

Stage 1 is for every public text: values in the form of a key or a token,
local absolute paths, e-mail addresses, and wording that names who decided
something. Stage 2 is for prose only (commit messages, titles and bodies):
paths under a home directory, descriptions of the developer's machine, how
the work was divided among those who did it, and credits granted for the
work. Files are not read with stage 2: the kit's own documents describe
the agents' sessions, where the agents keep their settings, and the
providers' billing, and documentation for contributors may explain how to
run a check on each OS.

For each finding it prints the place, the kind and how to rewrite it, never
the matched text, and it exits with 1. It exits with 0 when it finds
nothing, and with 2 on a usage or git error.

A line that only an earlier commit adds, and HEAD no longer, and a line of
the message of a commit are printed with the commit. A secret there is a
finding: it has to be revoked, and a new commit revokes nothing. A line of
the other kinds there does not change the exit status: no new commit takes
it away, and a check that stayed red would ask for a rewrite of the
history, which only the repository's owner permits.

The last line, on stderr, says what it read, so that a pull request can
quote it:

    check_public_text: no findings (added lines: 412, lines of the commits: 430, commit messages: 3, title: read, description: read)

There is no marker or setting that turns a finding off: a finding is fixed
by rewriting the text, in a new commit, except for what only a commit holds.

Only the standard library of Python 3 is used. test/check_files.py reads
the tracked files with the forms of CREDENTIALS below.
"""

import argparse
import json
import os
import re
import subprocess
import sys


def _j(*parts):
    # Joins the parts of a pattern. Literal parts that would match the
    # pattern itself are split, so that this file passes its own check.
    return "".join(parts)


# The forms of the providers' keys and tokens, and the forms that the
# tests make at run time (a prefix followed by random hex, with or without
# a dash between them), as AGENTS.md ("Build and test") describes them.
# After the kind of an Anthropic or OpenAI key (sk-ant-api03-,
# sk-ant-oat01-, sk-proj-), the body that the provider issues may hold
# dashes anywhere, and 8 such characters are a value; a body right after
# the prefix (the tests' form) needs 8 letters, digits or underscores. A
# prefix alone, as a document names it (sk-ant-oat, sk-ant-usr-,
# sk-ant-admin01-), does not match. test/check_files.py reads every
# tracked file with these forms.
CREDENTIALS = [
    ("a Google API key", r"AIza[0-9A-Za-z_-]{20,}"),
    ("an Anthropic key or token",
     r"(?<![A-Za-z0-9])sk-ant-(?:[a-z]+[0-9]*-[A-Za-z0-9_-]{8,}|(?:[a-z]+[0-9]*-?)?[A-Za-z0-9_]{8,})"),
    ("an OpenAI key",
     r"(?<![A-Za-z0-9])sk-(?:(?:proj|svcacct|admin)-[A-Za-z0-9_-]{8,}"
     r"|(?:(?:proj|svcacct|admin)-)?[A-Za-z0-9_]{8,})"),
    ("an OpenAI key", _j(r"[A-Za-z0-9_-]{4,}", "T3Blbk", "FJ")),
    ("a Google OAuth token", r"ya29\.[A-Za-z0-9_-]{8,}"),
    ("a JWT", r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\."),
    ("a GitHub token", r"gh[pousr]_[A-Za-z0-9]{20,}"),
    ("a GitHub token", r"github_pat_[A-Za-z0-9_]{20,}"),
    ("an AWS access key", r"AKIA[0-9A-Z]{16}"),
    ("a Slack token", r"xox[abpr]-[0-9A-Za-z-]{8,}"),
    ("a private key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]

# A path segment: one or more characters that end at a slash, a space or a
# quote. "<" starts a placeholder such as /home/<name>/.
_SEG = r"[^/\\\s<>'\"`()]+"
# Not preceded by a part of a URL or of another path, except after file://
# (file:///Users/...) and after a short option written without a space
# (-v/home/..., -I/Users/...).
_START = (r"(?:(?<=[Ff][Ii][Ll][Ee]://)|(?<=(?<![\w-])-[A-Za-z])"
          r"|(?<![\w.~/-]))")

FIX_SECRET = ("make the credentials of a test at run time, and write a "
              "placeholder such as <your API key> in documentation")
FIX_PATH = ("write an example path such as /path/to/ngx-mruby-agent-kit, or "
            "a path relative to the repository")
FIX_EMAIL = "remove the address"
FIX_ATTRIBUTION = "write what was decided and why, not who decided it"
FIX_HOME = ("write a path relative to the repository, or an example path "
            "such as /path/to/ngx-mruby-agent-kit")
FIX_MACHINE = ("write the conditions that the result depends on: the CPU "
               "architecture, the OS or container image, and the versions")
FIX_WORK = ("write the state of the work (what is done, what is left, the "
            "next step, the checks and their commits), not who does it")
FIX_CREDITS = "leave out the keys, credits and billing used for the work"
# For a line that an earlier commit adds and the head does not.
FIX_KEPT_SECRET = ("the head does not add this line, but the merge takes the "
                   "commit to the base branch: revoke the value, then ask the "
                   "repository's owner what to do with the commit")
FIX_KEPT = ("the head does not add this line, but the merge takes the commit "
            "to the base branch: name the commit in the pull request, without "
            "quoting the line")
# For the message of a commit, which no later commit changes.
FIX_MESSAGE_SECRET = ("revoke the value, then ask the repository's owner what "
                      "to do with the commit: no new commit changes its message")
FIX_KEPT_MESSAGE = ("no new commit changes this message, and the merge takes "
                    "it to the base branch: name the commit in the pull "
                    "request, without quoting the line")
ADVICE = ("check_public_text: a new commit does not take a line or a message "
          "out of the commit that holds it, and the merge takes every commit "
          "of the branch to the base branch. Revoke a secret first: a branch "
          "that was pushed is public. Rewrite commits only when the "
          "repository's owner permits it, and ask without quoting the text.")

SECRET_KIND = "secret"

# (kind, compiled pattern, how to fix)
STAGE1 = [(SECRET_KIND, re.compile(form), FIX_SECRET) for _, form in CREDENTIALS] + [
    ("local path", re.compile(_j(_START, "/", "Users", "/", r"(?!<)", _SEG, "/")), FIX_PATH),
    ("local path", re.compile(_j(_START, "/", "home", "/", r"(?!runner/|user/|<)", _SEG, "/")), FIX_PATH),
    ("local path", re.compile(_j(_START, "/", "private", "/(?:tmp|var)/")), FIX_PATH),
    ("local path", re.compile(_j(_START, "/", "var", "/folders/")), FIX_PATH),
    # Claude Code keeps the scratchpad of a session in a directory of /tmp
    # named "claude-" and the uid, under a segment that is the project's
    # absolute path with "-" for "/", and that segment holds the
    # developer's path. The kit's tests write the form of the hook field
    # scratchpad_dir with a made-up project in place of that segment,
    # which holds no one's path.
    ("local path", re.compile(_j(_START, "/", "tmp", r"/claude-[0-9]+/-")), FIX_PATH),
    ("local path", re.compile(_j(r"\b[A-Za-z]:\\", "Users", r"\\(?!<)[^\\\s<>'\"`]+\\")), FIX_PATH),
    ("e-mail address", re.compile(
        r"(?<![\w.%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b"),
     FIX_EMAIL),
    # "resource owner" is a role of OAuth, not a person of this project.
    ("who decided", re.compile(
        r"\b(?:the )?(?<!resource )owner "
        r"(?:decided|said|asked|chose|told|wants|instructed|prefers"
        r"|answered|found|agreed|confirmed|replied|noted|requested|pointed out"
        r"|clarified|selected|authorized)\b",
        re.I), FIX_ATTRIBUTION),
    ("who decided", re.compile(
        r"(?<!resource )\bowner'?s (?:decision|instruction|request|wish|choice|preference)s?\b",
        re.I), FIX_ATTRIBUTION),
    ("who decided", re.compile(_j(r"\bdecided by the ", r"owner\b"), re.I), FIX_ATTRIBUTION),
    ("who decided", re.compile(r"本人の(?:指示|決定|発言|意向|希望|判断)"), FIX_ATTRIBUTION),
    # ユーザー not at the end of a longer katakana word (エンドユーザー, a
    # user of the product). オーナー is found also at the end of one
    # (プロジェクトオーナー, a person of this project).
    ("who decided", re.compile(
        r"(?:(?<![ァ-ヺー])ユーザー|オーナー)の(?:指示|指摘|発言|決定)"),
     FIX_ATTRIBUTION),
    # オーナー or 本人, marked by は or が, as the subject of a sentence that
    # says what that person decided, chose or answered, in the past or the
    # perfect, anywhere before the end of the sentence. A procedure in the
    # present tense, which names the role that acts (オーナーは…を判断します),
    # is not reported. ユーザー is left out: there it is a user of the kit,
    # who chooses settings.
    ("who decided", re.compile(
        r"(?:(?<!リソース)オーナー|本人)[はが][^。\n]*?"
        r"(?:(?:決め|決定し|選び|判断し|答え|指示し|求め)(?:ました|た(?!い)|ている|ています)"
        r"|選ん(?:だ|でいる|でいます))"),
     FIX_ATTRIBUTION),
]

# The kit's own text names what these words would otherwise report, so they
# are not patterns here: a session of an agent and its subagents (the
# budgets per session, the telemetry of a subagent's thread), the
# providers' billing (a used-up credit balance, a free tier, 課金), and the
# files where an agent keeps its settings, which the setup edits
# (~/.claude/settings.json, ~/.codex/config.toml). A path under the home
# directory that does not start with a dot is the developer's.
STAGE2 = [
    ("home path", re.compile(r"(?<![\w~])~/(?!\.)"), FIX_HOME),
    ("developer's machine", re.compile(r"Docker Desktop", re.I), FIX_MACHINE),
    ("developer's machine", re.compile(r"\b(?:this|my|our|the author's) Mac\b", re.I), FIX_MACHINE),
    ("developer's machine", re.compile(r"MacBook", re.I), FIX_MACHINE),
    ("developer's machine", re.compile(
        r"\b(?:on|in) (?:an? )?(?:arm64 |Apple Silicon |M[1-9] )?Mac\b", re.I), FIX_MACHINE),
    ("developer's machine", re.compile(r"(?:この|手元の) ?Mac"), FIX_MACHINE),
    ("developer's machine", re.compile(r"Rosetta", re.I), FIX_MACHINE),
    ("division of the work", re.compile(r"\bthe leader\b", re.I), FIX_WORK),
    ("division of the work", re.compile(r"\b(?:took|taking) over\b", re.I), FIX_WORK),
    ("division of the work", re.compile(r"\bhanded (?:it )?over\b", re.I), FIX_WORK),
    ("division of the work", re.compile(r"リーダー|引き取"), FIX_WORK),
    ("credits for the work", re.compile(r"granted credits?", re.I), FIX_CREDITS),
    ("credits for the work", re.compile(r"付与のクレジット"), FIX_CREDITS),
]

EMAIL_KIND = "e-mail address"

# Domains that cannot belong to anybody (RFC 2606 and RFC 6761): tests and
# examples use them for made-up addresses.
_RESERVED_DOMAIN = re.compile(
    r"(?:^|\.)(?:example\.(?:com|net|org)|example|invalid|test|localhost)$")


# The trailer that Dependabot puts at the end of the message of each of its
# commits. The address is GitHub's support address, not that of a person.
_DEPENDABOT_TRAILER = re.compile(
    r"^\s*Signed-off-by: dependabot\[bot\] <support@github\.com>\s*$")


def email_allowed(line, match):
    a = match.group(0).lower()
    if "noreply" in a:
        return True
    if _DEPENDABOT_TRAILER.match(line):
        return True
    if _RESERVED_DOMAIN.search(a.rsplit("@", 1)[1]):
        return True
    # The user information of a URL (https://user:pass@host/,
    # ssh://git@host/), not an address; "mailto:" is followed by an address.
    before = line[:match.start()]
    if before.endswith(":") and not before.lower().endswith("mailto:"):
        return True
    if before.endswith("://"):
        return True
    # A remote of git in the form of scp (user@host:path).
    after = line[match.end():match.end() + 2]
    if len(after) == 2 and after[0] == ":" and not after[1].isspace():
        return True
    return False


def scan_line(line, patterns):
    """The kinds found in one line, each with its fix, in the order of the
    patterns, without repeats."""
    found = []
    for kind, pattern, fix in patterns:
        for m in pattern.finditer(line):
            if kind == EMAIL_KIND and email_allowed(line, m):
                continue
            if (kind, fix) not in found:
                found.append((kind, fix))
            break
    return found


def scan_text(text, place, patterns, out):
    for number, line in enumerate(text.splitlines(), 1):
        for kind, fix in scan_line(line, patterns):
            out.append("%s, line %d: %s: %s" % (place, number, kind, fix))


def git(root, *args):
    result = subprocess.run(["git", "-C", root] + list(args),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        sys.stderr.write("git %s failed: %s" % (
            " ".join(args), result.stderr.decode("utf-8", "replace")))
        sys.exit(2)
    return result.stdout


# The header of a hunk, of a diff with one parent ("@@ -1 +1,2 @@") or of the
# diff of a merge, which has one "-" range and one more "@" for each parent.
_HUNK = re.compile(rb"^(@@+) (?:-\d+(?:,\d+)? )+\+(\d+)(?:,\d+)? \1")

_ESCAPES = {b"a": 7, b"b": 8, b"t": 9, b"n": 10, b"v": 11, b"f": 12, b"r": 13,
            b'"': 34, b"\\": 92}


def unquote_path(name):
    """The path of a "+++ " line of a diff, without the prefix "b/". git
    writes a name with a tab, a newline, a quote or a backslash in double
    quotes with C escapes (and, without core.quotePath=false, any byte
    outside ASCII as an octal escape), and adds a tab after a name that has
    a space. Returns None for /dev/null."""
    if name.startswith(b'"') and name.endswith(b'"'):
        body, out, i = name[1:-1], bytearray(), 0
        while i < len(body):
            c = body[i:i + 1]
            if c == b"\\" and i + 1 < len(body):
                n = body[i + 1:i + 2]
                if n in _ESCAPES:
                    out.append(_ESCAPES[n])
                    i += 2
                    continue
                if body[i + 1:i + 4].isdigit():
                    out.append(int(body[i + 1:i + 4], 8) & 0xff)
                    i += 4
                    continue
            out += c
            i += 1
        name = bytes(out)
    elif name.endswith(b"\t"):
        name = name[:-1]
    if not name.startswith(b"b/"):
        return None
    return name[2:].decode("utf-8", "replace")


# Starts the line that names a commit in the output of git log (COMMIT_LINE).
# No other line of that output starts with it: a line of a hunk starts with
# "+", "-", a space or a backslash, and a line of a header with a word.
COMMIT_MARK = b"\x1e"
COMMIT_LINE = "--format=%x1e%H"


def added_lines(diff):
    """Yields (commit, path, line number, text) for each line that a diff
    made with -U0 adds. The commit is None in the output of git diff. In the
    diff of a merge (--cc), a line has one mark for each parent, and it is
    added when no parent has it. A binary file has no added lines."""
    commit = path = None
    number = 0
    parents = 1
    # The header of a file runs from "diff --git" ("diff --cc" in a merge) to
    # its first hunk; only there is a line that starts with "+++ " the name of
    # the file. Inside a hunk, it is an added line whose text starts with "++ ".
    in_header = True
    for raw in diff.split(b"\n"):
        if raw.startswith(COMMIT_MARK):
            commit = raw[1:].decode("ascii")
            in_header, path = True, None
            continue
        if raw.startswith(b"diff --"):
            in_header, path = True, None
            continue
        m = _HUNK.match(raw)
        if m:
            in_header = False
            parents = len(m.group(1)) - 1
            number = int(m.group(2))
            continue
        if in_header:
            if raw.startswith(b"+++ "):
                path = unquote_path(raw[4:])
            continue
        marks = raw[:parents]
        if b"-" in marks or b"\\" in marks:
            continue
        if marks == b"+" * parents and path is not None:
            yield commit, path, number, raw[parents:].decode("utf-8", "replace")
        number += 1


# The options of a diff that added_lines reads, whatever the settings of git
# say: diff.noprefix, for example, takes away the "b/" before a path.
DIFF_OPTIONS = ["--no-color", "--no-ext-diff", "--no-renames", "--no-textconv",
                "-U0", "--src-prefix=a/", "--dst-prefix=b/"]


def scan_added_lines(root, base, head, out):
    """The lines that the head adds since the merge base. Returns the number
    of lines read, and the kind and the text of each line found."""
    merge_base = git(root, "merge-base", base, head).decode().strip()
    diff = git(root, "-c", "core.quotePath=false", "diff", *DIFF_OPTIONS,
               merge_base, head, "--")
    read, found = 0, set()
    for _, path, number, text in added_lines(diff):
        read += 1
        for kind, fix in scan_line(text, STAGE1):
            out.append("%s, line %d: %s: %s" % (path, number, kind, fix))
            found.add((kind, text))
    return read, found


def scan_commit_lines(root, base, head, at_head, out, kept):
    """The lines that each commit of BASE..HEAD adds, without those that
    scan_added_lines reported (at_head). A secret goes to out, and a line of
    another kind to kept. Returns the number of lines read.

    The diff of a merge is --cc, not --remerge-diff: git skips a merge of more
    than two parents with --remerge-diff, and makes each merge again for it."""
    log = git(root, "-c", "core.quotePath=false", "-c", "log.showRoot=true",
              "log", "--cc", *DIFF_OPTIONS, "--no-show-signature", COMMIT_LINE,
              "%s..%s" % (base, head), "--")
    read = 0
    for commit, path, number, text in added_lines(log):
        read += 1
        for kind, _ in scan_line(text, STAGE1):
            if (kind, text) in at_head:
                continue
            place = "%s, line %d in commit %s: %s" % (path, number, commit[:12], kind)
            if kind == SECRET_KIND:
                out.append("%s: %s" % (place, FIX_KEPT_SECRET))
            else:
                kept.append("%s: %s" % (place, FIX_KEPT))
    return read


def scan_commit_messages(root, base, head, out, kept):
    """A secret goes to out, and a line of another kind to kept. Returns the
    number of messages read. A message holds no NUL."""
    log = git(root, "log", "-z", "--no-patch", "--no-show-signature",
              "--format=%H%n%B", "%s..%s" % (base, head), "--")
    messages = [m for m in log.decode("utf-8", "replace").split("\0") if m]
    for message in messages:
        commit, _, text = message.partition("\n")
        for number, line in enumerate(text.splitlines(), 1):
            for kind, _ in scan_line(line, STAGE1 + STAGE2):
                place = "the message of commit %s, line %d: %s" % (commit[:12], number, kind)
                if kind == SECRET_KIND:
                    out.append("%s: %s" % (place, FIX_MESSAGE_SECRET))
                else:
                    kept.append("%s: %s" % (place, FIX_KEPT_MESSAGE))
    return len(messages)


def scan_file(path, place, out):
    with open(path, encoding="utf-8", errors="replace") as f:
        scan_text(f.read(), place, STAGE1 + STAGE2, out)


def scan_event(path, out):
    """The title and the body of the pull request in the event payload of
    GitHub Actions ($GITHUB_EVENT_PATH). They are read from the file, not
    passed through the environment, where Linux limits one string to
    128 KiB, and never become part of a command."""
    with open(path, encoding="utf-8") as f:
        event = json.load(f)
    pr = event.get("pull_request") or {}
    scan_text(pr.get("title") or "", "the title of the pull request",
              STAGE1 + STAGE2, out)
    scan_text(pr.get("body") or "", "the body of the pull request",
              STAGE1 + STAGE2, out)


def scan_all(root, out):
    """Returns the number of files read."""
    read = 0
    names = git(root, "ls-files", "-z").split(b"\0")
    for raw in names:
        if not raw:
            continue
        path = raw.decode("utf-8", "replace")
        full = os.path.join(root, path)
        if os.path.islink(full) or not os.path.isfile(full):
            continue
        with open(full, "rb") as f:
            data = f.read()
        if b"\0" in data[:8192]:
            continue
        scan_text(data.decode("utf-8", "replace"), path, STAGE1, out)
        read += 1
    return read


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Check the text that a pull request publishes "
                    "(\"What public records hold\" in AGENTS.md).")
    parser.add_argument("base", nargs="?", help="the base branch or commit")
    parser.add_argument("head", nargs="?", help="the head commit")
    parser.add_argument("--title-file", help="a file with the title of the pull request")
    parser.add_argument("--body-file", help="a file with the body of the pull request")
    parser.add_argument("--event-file",
                        help="the event payload of GitHub Actions, for the title and the "
                             "body of the pull request")
    parser.add_argument("--all", action="store_true",
                        help="read every tracked file with the patterns of stage 1")
    args = parser.parse_args(argv)

    root = git(os.getcwd(), "rev-parse", "--show-toplevel").decode().strip()
    out = []
    # The lines that only a commit holds, in its message or because a later
    # commit removes them, other than secrets.
    kept = []
    # Whether a commit holds what was found, and not only the title or the
    # description, which an edit changes.
    in_commits = False
    # What was read, for the last line on stderr, which a pull request
    # quotes: it shows whether the title and the description were checked.
    read = []
    if args.all:
        if args.base or args.head:
            parser.error("--all takes no BASE and HEAD")
        read.append("tracked files: %d" % scan_all(root, out))
    else:
        if not (args.base and args.head):
            parser.error("BASE and HEAD are needed (or --all)")
        lines, at_head = scan_added_lines(root, args.base, args.head, out)
        read.append("added lines: %d" % lines)
        read.append("lines of the commits: %d" % scan_commit_lines(
            root, args.base, args.head, at_head, out, kept))
        read.append("commit messages: %d" % scan_commit_messages(
            root, args.base, args.head, out, kept))
        in_commits = bool(out or kept)
    if args.title_file:
        scan_file(args.title_file, "the title of the pull request", out)
    if args.body_file:
        scan_file(args.body_file, "the body of the pull request", out)
    if args.event_file:
        scan_event(args.event_file, out)
    given = lambda f: "read" if f or args.event_file else "not given"
    read.append("title: " + given(args.title_file))
    read.append("description: " + given(args.body_file))

    for line in out + kept:
        print(line)
    if in_commits:
        print(ADVICE, file=sys.stderr)
    if out:
        print("check_public_text: %d finding(s) (%s). Do what each line says; "
              "the rules are in \"What public records hold\" in AGENTS.md."
              % (len(out), ", ".join(read)), file=sys.stderr)
        return 1
    print("check_public_text: no findings%s (%s)" % (
        ", %d line(s) that only a commit holds" % len(kept) if kept else "",
        ", ".join(read)), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
