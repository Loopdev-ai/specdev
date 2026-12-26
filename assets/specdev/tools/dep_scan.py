#!/usr/bin/env python3
"""Dependency gate and bill of materials for one governed unit.

    dep_scan.py install --dest <dir>                 # pinned, checksum-verified
    dep_scan.py check   --root <unit> --scanner <path>
    dep_scan.py sbom    --root <unit> --scanner <path> --out sbom.cdx.json

`check` fails when a dependency has a known vulnerability or is a known
malicious package (OSV-Scanner, against osv.dev), and also when it cannot tell:
a manifest with no lockfile, or a dependency with no exact version. OSV-Scanner
alone reports both of those as nothing wrong, which would make this a gate that
is green while verifying nothing.

WHAT LEAVES THE RUNNER: package names and versions, sent to osv.dev. No source.

EXCEPTIONS live in `.specdev/osv-scanner.toml` at the REPO root and nowhere
else. OSV-Scanner would also honour an `osv-scanner.toml` beside any lockfile,
so a build could waive its own finding; passing --config turns that off, and
pr-guard protects the one file that counts.

LIMITS. This knows about packages someone has already reported. A brand new
lookalike package is not in the database, so a new dependency still needs a
person to look at it.

Exit codes: 0 pass, 1 findings, 2 could not decide (treat as failure).
Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import urllib.request
import uuid
from pathlib import Path

if sys.version_info < (3, 10):
    sys.exit("SpecDev tools require Python 3.10+")

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

# To upgrade: change the version and copy the new hashes from the release's
# osv-scanner_SHA256SUMS. Dependabot does not see this pin.
OSV_VERSION = "2.8.1"
OSV_SHA256 = {
    "linux_amd64":
        "57f5f728d1d2e5fe74c38e9e900d3ce707316b206360cfc3a798eb997d183b1f",
}

CONFIG_REL = Path(".specdev") / "osv-scanner.toml"
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__"}

# manifest -> (does it declare dependencies?, lockfiles that would pin them)
_JS_LOCKS = ("package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml",
             "yarn.lock", "bun.lock")
_PY_LOCKS = ("uv.lock", "poetry.lock", "pdm.lock", "pylock.toml",
             "requirements.txt")


class ScanError(Exception):
    """No verdict. Never report this as a pass."""


def _js_declares(text: str) -> bool:
    try:
        doc = json.loads(text)
    except ValueError:
        return True  # unreadable: assume it matters
    return isinstance(doc, dict) and any(
        doc.get(k) for k in ("dependencies", "devDependencies",
                             "optionalDependencies"))


def _has(pattern: str):
    rx = re.compile(pattern, re.M)
    return lambda text: bool(rx.search(text))


LOCK_RULES = {
    "package.json": (_js_declares, _JS_LOCKS),
    "pyproject.toml": (_has(r"^\s*dependencies\s*=\s*\[\s*(?:#.*\s*)*[\"']"
                            r"|^\[tool\.poetry\.(?:group\..+\.)?dependencies\]"),
                       _PY_LOCKS),
    "Pipfile": (_has(r"^\[(?:dev-)?packages\]\s*\n\s*[\w\"'-]"),
                ("Pipfile.lock",)),
    "Cargo.toml": (_has(r"^\[(?:.+\.)?(?:dev-|build-)?dependencies"),
                   ("Cargo.lock",)),
    "Gemfile": (_has(r"^\s*gem\s"), ("Gemfile.lock",)),
    "composer.json": (_has(r"\"require(?:-dev)?\"\s*:\s*\{\s*\""),
                      ("composer.lock",)),
}
_CSPROJ = (_has(r"<PackageReference\b"), ("packages.lock.json",))


def safe(s) -> str:
    """Names come from the pull request; they must not forge log commands."""
    return re.sub(r"[^\w./@+~:-]", "?", str(s))


def unlocked_manifests(root: Path, repo: Path) -> list[tuple[str, tuple]]:
    """Manifests that declare dependencies with no lockfile beside them or in a
    parent directory (workspaces keep one lockfile at the top)."""
    root, repo = root.resolve(), repo.resolve()
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for name in sorted(files):
            rule = LOCK_RULES.get(name) or (
                _CSPROJ if name.endswith(".csproj") else None)
            if not rule:
                continue
            declares, locks = rule
            path = Path(d) / name
            if not declares(path.read_text(encoding="utf-8", errors="replace")):
                continue
            here, found = Path(d), False
            while True:
                found = any((here / lock).is_file() for lock in locks)
                if found or here == repo or here == here.parent:
                    break
                here = here.parent
            if not found:
                out.append((path.relative_to(root).as_posix(), locks))
    return out


def loose_requirements(root: Path) -> list[str]:
    """Lines in requirements*.txt that allow more than one version. The scanner
    checks the lowest version a range allows; the build installs the newest."""
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for name in sorted(files):
            if not re.fullmatch(r"requirements.*\.txt", name):
                continue
            path = Path(d) / name
            text = path.read_text(encoding="utf-8", errors="replace")
            for line in text.replace("\\\n", " ").splitlines():
                req = re.split(r"\s#|\s--|;", line.strip())[0].strip()
                if not req or req[0] in "#-":
                    continue
                if not re.search(r"===?\s*[^\s,*]+$|\s@\s", req):
                    out.append(f"{safe(re.split(r'[<>=!~ ]', req)[0])} in "
                               f"{safe(path.relative_to(root).as_posix())}")
    return out


def run_scanner(scanner: str, root: Path, repo: Path, fmt: str) -> tuple[int, str]:
    config = (repo / CONFIG_REL).resolve()
    with tempfile.TemporaryDirectory() as tmp:
        if not config.is_file():
            # Still passed, so a config planted elsewhere is never picked up.
            config = Path(tmp) / "none.toml"
            config.write_text("", encoding="utf-8")
        try:
            p = subprocess.run(
                [str(scanner), "scan", "source", "--recursive", "--no-ignore",
                 "--all-packages", "--config", str(config), "--format", fmt, "."],
                cwd=str(root), capture_output=True, encoding="utf-8",
                errors="replace")
        except OSError as e:
            raise ScanError(f"cannot run the scanner: {e}")
    if p.returncode not in (0, 1, 128):
        raise ScanError(f"osv-scanner exited {p.returncode}: "
                        f"{safe(p.stderr.strip()[-300:])}")
    return p.returncode, p.stdout


def findings(doc: dict) -> tuple[int, list[str], list[str]]:
    """(packages seen, vulnerable, unpinned)."""
    seen, vulnerable, unpinned = 0, [], []
    for result in doc.get("results") or []:
        src = Path((result.get("source") or {}).get("path", "?")).name
        for entry in result.get("packages") or []:
            pkg = entry.get("package") or {}
            seen += 1
            label = f"{pkg.get('name', '?')}@{pkg.get('version') or '?'}"
            for group in entry.get("groups") or []:
                ids = group.get("ids") or ["?"]
                sev = group.get("max_severity") or "unscored"
                vulnerable.append(
                    f"{safe(label)} in {safe(src)}: {safe(ids[0])} "
                    f"(severity {safe(sev)})")
            if not pkg.get("version") and pkg.get("name") and pkg.get("ecosystem"):
                unpinned.append(f"{safe(pkg['name'])} in {safe(src)}")
    return seen, vulnerable, sorted(set(unpinned))


def check(args) -> int:
    root, repo = Path(args.root), Path(args.repo_root)
    if not root.is_dir():
        raise ScanError(f"unit directory {safe(root)} does not exist")
    code, out = run_scanner(args.scanner, root, repo, "json")
    if code == 128:
        seen, vulnerable, unpinned = 0, [], []
    else:
        try:
            seen, vulnerable, unpinned = findings(json.loads(out))
        except (ValueError, AttributeError, TypeError) as e:
            raise ScanError(f"unreadable scanner output: {e}")
        if code == 1 and not vulnerable:
            raise ScanError("the scanner reported findings this tool cannot read")
    unpinned = sorted(set(unpinned) | set(loose_requirements(root)))
    unlocked = unlocked_manifests(root, repo)

    for line in vulnerable:
        print(f"- VULNERABLE {line}")
    for line in unpinned:
        print(f"- UNPINNED   {line}: pin an exact version (==)")
    for path, locks in unlocked:
        print(f"- UNLOCKED   {safe(path)}: commit a lockfile ({', '.join(locks)})")

    bad = len(vulnerable) + len(unpinned) + len(unlocked)
    if bad:
        print(f"::error title=Dependency scan::{len(vulnerable)} vulnerable, "
              f"{len(unpinned)} unpinned, {len(unlocked)} without a lockfile")
        print("Upgrade or remove the package. To accept a vulnerability, a "
              "person adds it to .specdev/osv-scanner.toml in its own PR, with "
              "a reason and an expiry date.")
        return 1
    if not seen:
        print("::warning title=Dependency scan::No dependencies found in a "
              "format this scan reads, so nothing was checked.")
    print(f"dep-scan: pass ({seen} package(s) checked)")
    return 0


def sbom(args) -> int:
    code, out = run_scanner(args.scanner, Path(args.root), Path(args.repo_root),
                            "cyclonedx-1")
    if code == 128:  # an honest empty list, not a missing file
        doc = {"bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
               "components": []}
    else:
        try:
            doc = json.loads(out)
            assert doc["bomFormat"] == "CycloneDX"
        except (ValueError, KeyError, TypeError, AssertionError):
            raise ScanError("the scanner did not produce a CycloneDX document")
    # The scanner omits this and actions/attest rejects a document without it.
    doc.setdefault("serialNumber", f"urn:uuid:{uuid.uuid4()}")
    Path(args.out).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print(f"dep-scan: wrote {args.out} ({len(doc.get('components') or [])} "
          "component(s))")
    return 0


def verify_bytes(data: bytes, plat: str) -> None:
    got = hashlib.sha256(data).hexdigest()
    if got != OSV_SHA256[plat]:
        raise ScanError(f"checksum mismatch for osv-scanner {OSV_VERSION}: "
                        f"expected {OSV_SHA256[plat]}, got {got}")


def install(args) -> int:
    arch = {"x86_64": "amd64", "AMD64": "amd64"}.get(platform.machine(),
                                                      platform.machine())
    plat = f"{platform.system().lower()}_{arch}"
    if plat not in OSV_SHA256:
        raise ScanError(f"no pinned osv-scanner for {plat}. Install version "
                        f"{OSV_VERSION} yourself and pass --scanner")
    url = ("https://github.com/google/osv-scanner/releases/download/"
           f"v{OSV_VERSION}/osv-scanner_{plat}")
    try:
        with urllib.request.urlopen(url, timeout=120) as r:
            data = r.read()
    except OSError as e:
        raise ScanError(f"download failed: {e}")
    verify_bytes(data, plat)
    dest = Path(args.dest)
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / "osv-scanner"
    out.write_bytes(data)
    out.chmod(0o755)
    print(f"dep-scan: installed osv-scanner {OSV_VERSION} (checksum verified)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("install", help="download the pinned scanner")
    i.add_argument("--dest", required=True)
    for name in ("check", "sbom"):
        p = sub.add_parser(name)
        p.add_argument("--root", default=".", help="governed unit root")
        p.add_argument("--repo-root", default=".")
        p.add_argument("--scanner", default="osv-scanner")
        if name == "sbom":
            p.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    try:
        return {"install": install, "check": check, "sbom": sbom}[args.cmd](args)
    except ScanError as e:
        msg = str(e).replace("%", "%25").replace("\r", " ").replace("\n", " ")
        print(f"::error title=Dependency scan could not decide::{msg}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
