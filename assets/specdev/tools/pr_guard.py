#!/usr/bin/env python3
"""Pull request guardrails: what an agent-built PR may not do, whatever the
other gates say.

    pr_guard.py check --base <ref> --head <ref> [--policy-ref <ref>]
                      [--branch <name>] [--agent] [--repo-root .]

Three rules, all decided from the diff by code:

  protected-path  the PR edits a file that defines or runs the gates
  test-removed    the PR deletes a test file
  test-weakened   a test file ends with fewer test cases or assertions, or
                  more skips, than it had
  too-large       the PR is bigger than a person can honestly review

WHY THIS EXISTS. The other gates run from the pull request's own checkout, and
`units.py scope-check` allows everything in a single-root repo. So a build
could edit `.specdev/tools/`, empty `ci.json`, or delete a failing test, and
every check would then report green on its own terms.

TWO PROPERTIES KEEP IT HONEST.
  1. The policy comes from the BASE ref (`git show`), never from the working
     tree or the PR. A PR cannot loosen the rules it is judged by.
  2. The pull request is only ever read as git data. Nothing in it is checked
     out, imported or executed, which is what makes it safe to run this under
     `pull_request_target` (see assets/workflows/pr-guard.yml).

There is no label or comment that waives a finding: the build job's token could
write one. A change to a protected file, or a test waiver, goes in its own PR
from a person, and takes effect once it is on the base branch.

LIMITS, stated so nobody relies on more than this. Test weakening is counted by
pattern, not understood: replacing a real assertion with a trivial one passes.
Whether a PR is agent-built is read from its branch name and commit emails; a
person who renames the branch AND rewrites the commits gets warnings instead of
a failure (set `enforce: all` to close that). CODEOWNERS and review still apply.

Exit codes: 0 pass, 1 violations, 2 could not decide (treat as failure).
Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

if sys.version_info < (3, 10):
    sys.exit("SpecDev tools require Python 3.10+")

POLICY_PATH = ".specdev/guardrails.json"

# Not configurable: whatever the policy file says, an agent may not edit the
# guard, its policy, or the workflows that run it.
FLOOR = [".github/**", ".specdev/tools/**", POLICY_PATH]

DEFAULTS = {
    "schema_version": 1,
    "enforce": "agent",
    "agent_branches": ["specdev/impl/**", "poc/**"],
    "agent_emails": ["specdev-bot@users.noreply.github.com"],
    "protected_paths": [
        ".github/**", ".claude/**", "**/CLAUDE.md", "**/AGENTS.md",
        "CODEOWNERS", "docs/CODEOWNERS", ".gitleaks.toml",
        ".specdev/tools/**", POLICY_PATH, ".specdev/units.json",
        ".specdev/osv-scanner.toml",
        "**/.specdev/ci.json", "**/.specdev/org.json",
    ],
    "max_files": 80,
    "max_lines": 3000,
    "size_exclude": [
        "**/.specdev/**", "**/package-lock.json", "**/pnpm-lock.yaml",
        "**/yarn.lock", "**/poetry.lock", "**/uv.lock", "**/Cargo.lock",
        "**/go.sum",
    ],
    "test_waivers": [],
}

TEST_GLOBS = [
    "**/tests/**", "**/test/**", "**/__tests__/**", "**/test_*.py",
    "**/*_test.*", "**/*.test.*", "**/*.spec.*", "**/*Test.java",
    "**/*Tests.java", "**/*Test.kt", "**/*Tests.cs", "**/*_spec.rb",
]

_CASES = re.compile(
    r"^\s*(?:async\s+)?def\s+test\w*\s*\("
    r"|(?<![\w.])(?:it|test)(?:\.each\b[^\n]*?)?\s*\(\s*['\"`]"
    r"|^\s*func\s+Test\w*\s*\("
    r"|^\s*@(?:Test|ParameterizedTest)\b"
    r"|^\s*\[(?:Fact|Theory|Test|TestMethod|TestCase)\b"
    r"|^\s*#\[(?:\w+::)?test\b"
    r"|^\s*it\s+['\"]", re.M)
_ASSERTS = re.compile(
    r"\bassert\w*\b|\bexpect\s*\(|\bAssert\.\w+|\.should\b"
    r"|\bt\.(?:Error|Errorf|Fatal|Fatalf)\s*\(|\brequire\.\w+\s*\(", re.M)
_SKIPS = re.compile(
    r"pytest\.mark\.(?:skip|skipif|xfail)\b|pytest\.(?:skip|xfail)\s*\("
    r"|unittest\.(?:skip\w*|expectedFailure)\b|\bself\.skipTest\s*\("
    r"|\b(?:it|test|describe)\.(?:skip|only|todo|failing)\b"
    r"|(?<![\w.])(?:xit|xtest|xdescribe|fit|fdescribe)\s*\("
    r"|\bt\.Skip\w*\s*\(|@(?:Disabled|Ignore)\b|\[Ignore\b|\bSkip\s*=\s*\""
    r"|#\[ignore\b", re.M)
# Commented-out tests must not count as tests. `#[test]` is Rust, not a comment.
_COMMENT = re.compile(r"^\s*(?://|#(?!\[)).*$", re.M)


class GuardError(Exception):
    """The guard cannot reach a verdict. Never report this as a pass."""


def _git(root, *args) -> bytes:
    p = subprocess.run(["git", *args], cwd=str(root), capture_output=True)
    if p.returncode != 0:
        raise GuardError(f"git {args[0]} failed: "
                         f"{p.stderr.decode('utf-8', 'replace').strip()}")
    return p.stdout


def _commit(root, ref: str, what: str) -> str:
    ref = (ref or "").strip()
    if not ref or set(ref) == {"0"} or ref.startswith("-"):
        raise GuardError(f"no usable {what} ref ('{ref}'). Comparing nothing "
                         "would report success without checking anything.")
    p = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
                       cwd=str(root), capture_output=True, text=True)
    if p.returncode != 0 or not p.stdout.strip():
        raise GuardError(f"{what} ref '{ref}' does not resolve to a commit. A "
                         "shallow clone is the usual cause: use fetch-depth: 0.")
    return p.stdout.strip()


def _glob_re(glob: str) -> re.Pattern:
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out += "(?:.*/)?"; i += 3
        elif glob.startswith("**", i):
            out += ".*"; i += 2
        elif glob[i] == "*":
            out += "[^/]*"; i += 1
        elif glob[i] == "?":
            out += "[^/]"; i += 1
        else:
            out += re.escape(glob[i]); i += 1
    return re.compile(out, re.I | re.S)


def matches(path: str, globs) -> bool:
    return any(_glob_re(g).fullmatch(path) for g in globs)


def load_policy(root, ref: str) -> dict:
    """The policy AS IT STANDS ON `ref`. Absent means the built-in defaults;
    unreadable means no verdict, because a broken policy must not quietly
    become a permissive one."""
    if not _git(root, "ls-tree", ref, "--", POLICY_PATH).strip():
        return dict(DEFAULTS)
    try:
        raw = json.loads(_git(root, "show", f"{ref}:{POLICY_PATH}").decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise GuardError(f"{POLICY_PATH} on the base branch is not valid JSON: {e}")
    if not isinstance(raw, dict):
        raise GuardError(f"{POLICY_PATH} must be a JSON object")
    raw = {k: v for k, v in raw.items() if not k.startswith("_")}
    unknown = sorted(set(raw) - set(DEFAULTS))
    if unknown:
        raise GuardError(f"{POLICY_PATH} has unknown keys {unknown}; a typo here "
                         "would silently drop a rule")
    policy = {**DEFAULTS, **raw}
    for k, default in DEFAULTS.items():
        v = policy[k]
        if isinstance(default, list):
            ok = isinstance(v, list) and all(isinstance(x, str) and x for x in v)
        elif isinstance(default, int):
            ok = isinstance(v, int) and not isinstance(v, bool) and v > 0
        else:
            ok = v in ("agent", "all")
        if not ok:
            raise GuardError(f"{POLICY_PATH}: bad value for '{k}': {v!r}")
    return policy


def _changes(root, base, head) -> list[tuple[str, str | None, str | None]]:
    """(status, old path, new path). NUL-separated, so no file name can be
    quoted or split into something the globs miss."""
    parts = _git(root, "diff", "--name-status", "-M", "-z", "--no-ext-diff",
                 base, head).decode("utf-8", "surrogateescape").split("\0")
    out, i = [], 0
    while i < len(parts) and parts[i]:
        s = parts[i][0]
        if s in "RC":
            out.append((s, parts[i + 1], parts[i + 2])); i += 3
        else:
            p = parts[i + 1]
            out.append((s, None if s == "A" else p, None if s == "D" else p)); i += 2
    return out


def _numstat(root, base, head) -> dict[str, int]:
    """Changed lines per path. Renames off, so moving a file is not free."""
    raw = _git(root, "diff", "--numstat", "--no-renames", "-z", "--no-ext-diff",
               base, head).decode("utf-8", "surrogateescape")
    out = {}
    for rec in raw.split("\0"):
        if rec:
            add, rem, path = rec.split("\t", 2)
            out[path] = 0 if add == "-" else int(add) + int(rem)
    return out


def _strength(root, ref, path) -> tuple[int, int, int]:
    text = _git(root, "show", f"{ref}:{path}").decode("utf-8", "replace")
    text = _COMMENT.sub("", text)
    return (len(_CASES.findall(text)), len(_ASSERTS.findall(text)),
            len(_SKIPS.findall(text)))


def is_agent_built(root, policy, base, head, branch) -> bool:
    if branch and matches(branch, policy["agent_branches"]):
        return True
    emails = _git(root, "log", "--format=%ae%n%ce", f"{base}..{head}") \
        .decode("utf-8", "replace").lower().split()
    return bool(set(emails) & {e.lower() for e in policy["agent_emails"]})


def find_violations(root, policy, base, head) -> list[tuple[str, str, str]]:
    found = []
    protected = policy["protected_paths"] + FLOOR
    is_test = lambda p: p is not None and matches(p, TEST_GLOBS) \
        and not matches(p, ["**/.specdev/**"])
    for status, old, new in _changes(root, base, head):
        # A rename touches both names: moving a gate away disables it.
        touched = {p for p in ((new,) if status == "C" else (old, new)) if p}
        for p in sorted(touched):
            if matches(p, protected):
                found.append(("protected-path", p,
                              "defines or runs a gate. Change it in a separate "
                              "PR from a person"))
        if status in "AC" or not is_test(old) or matches(old, policy["test_waivers"]):
            continue
        if not is_test(new):
            found.append(("test-removed", old, "test file deleted, or moved "
                          "where it no longer counts as a test"))
            continue
        (c0, a0, s0), (c1, a1, s1) = (_strength(root, base, old),
                                      _strength(root, head, new))
        why = []
        if c1 < c0:
            why.append(f"test cases {c0} to {c1}")
        if a1 < a0:
            why.append(f"assertions {a0} to {a1}")
        if s1 > s0:
            why.append(f"skipped or focused tests {s0} to {s1}")
        if why:
            found.append(("test-weakened", new, ", ".join(why)))

    sized = {p: n for p, n in _numstat(root, base, head).items()
             if not matches(p, policy["size_exclude"])}
    if len(sized) > policy["max_files"]:
        found.append(("too-large", "", f"{len(sized)} files changed, limit "
                      f"{policy['max_files']}. Split the feature"))
    if sum(sized.values()) > policy["max_lines"]:
        found.append(("too-large", "", f"{sum(sized.values())} lines changed, "
                      f"limit {policy['max_lines']}. Split the feature"))
    return found


def _escape(s: str, prop=False) -> str:
    """File names come from the PR, so they must not be able to forge a
    workflow command."""
    s = s.encode("utf-8", "replace").decode("utf-8")
    s = s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return s.replace(":", "%3A").replace(",", "%2C") if prop else s


def check(args) -> int:
    root = args.repo_root
    base_tip = _commit(root, args.base, "base")
    head = _commit(root, args.head, "head")
    policy = load_policy(root, _commit(root, args.policy_ref or args.base, "policy"))
    base = _git(root, "merge-base", base_tip, head).decode().strip()
    agent = args.agent or is_agent_built(root, policy, base, head, args.branch)
    blocking = agent or policy["enforce"] == "all"
    found = find_violations(root, policy, base, head)

    level = "error" if blocking else "warning"
    for rule, path, why in found:
        where = f" file={_escape(path, True)}," if path else " "
        print(f"::{level}{where}title={rule}::{_escape(f'{path} {why}'.strip())}")
    kind = "agent-built" if agent else "not agent-built"
    verdict = ("pass" if not found else "FAIL" if blocking else "pass, with warnings")
    print(f"pr-guard: {verdict} ({kind}, {len(found)} finding(s))")

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"## pr-guard\n\nResult: **{verdict}** ({kind})\n\n")
            for rule, path, why in found:
                safe = re.sub(r"[^\w./ @+-]", "?", path)
                f.write(f"- **{rule}** {f'`{safe}` ' if safe else ''}{why}\n")
    return 1 if found and blocking else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="judge the diff between two refs")
    c.add_argument("--base", required=True)
    c.add_argument("--head", required=True)
    c.add_argument("--policy-ref", help="where to read the policy (default: --base)")
    c.add_argument("--branch", default="", help="the PR's head branch name")
    c.add_argument("--agent", action="store_true",
                   help="treat as agent-built whatever the branch or authors say")
    c.add_argument("--repo-root", default=".")
    args = ap.parse_args(argv)
    try:
        return check(args)
    except GuardError as e:
        print(f"::error title=pr-guard could not decide::{_escape(str(e))}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
