#!/usr/bin/env python3
"""Profile-driven deploy / rollback / health for the SpecDev pipeline.

Determination is built in: detect_deploy.py writes deploy.profile.json describing
the platform; this turns that profile into concrete actions so the GitHub
workflows stay generic. Rollback is target-aware — platforms with a native
rollback use it; everything else redeploys the previous git release tag
(stateless, no extra bookkeeping).

Usage:
    deploy.py deploy   --env staging    --tag v123 [--dry-run]
    deploy.py rollback --env production            [--dry-run]
    deploy.py health   --url https://...           [--dry-run]
    deploy.py url      --env staging
    deploy.py target                               # 'manual' = nothing to deploy
    deploy.py image                                # container repository, or empty

`deploy --digest sha256:...` deploys that exact image instead of whatever the
release tag points at now (containerapps).
"""
import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

# SpecDev tools use PEP 604 unions (`dict | None`) in annotations, which are
# evaluated at def time and raise TypeError on Python 3.9. macOS ships 3.9.x as
# the system python3, so without this guard every tool dies with an opaque
# "unsupported operand type(s) for |". Checked before the sibling imports below,
# which carry the same annotations. The message is deliberately pure ASCII: this
# runs before the stdout UTF-8 reconfigure, so a non-ASCII character here would
# raise UnicodeEncodeError on a cp1252 console and replace the explanation with
# a traceback.
if sys.version_info < (3, 10):
    raise SystemExit(
        "SpecDev tools require Python 3.10+ (found "
        f"{sys.version_info.major}.{sys.version_info.minor}). "
        "On macOS the system python3 is 3.9.x; install a newer Python or use "
        "a virtualenv. In CI, actions/setup-python with python-version '3.x' "
        "satisfies this."
    )

try:  # UTF-8 stdout/stderr on Windows consoles (cp1252) so output never crashes
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = Path(".")
PROFILE = ROOT / ".specdev" / "deploy.profile.json"


def set_root(root) -> None:
    """Re-root every path this tool touches at a governed unit. Called once
    from main(); a monorepo runs one deploy per unit, each with its own
    profile and its own scripts."""
    global ROOT, PROFILE
    ROOT = Path(root)
    PROFILE = ROOT / ".specdev" / "deploy.profile.json"

# Destination facts each target must have resolved before it may auto-deploy.
REQUIRED = {
    "fly": ["app"],
    "vercel": [],
    "netlify": ["app"],
    "kubernetes": ["app", "namespace", "image"],
    "cloudrun": ["app", "image", "region", "project"],
    "containerapps": ["app", "resource_group", "image"],
    "helm": ["release", "chart", "namespace"],
    "serverless": [],
    "sam": [],
    "script": [],
    "manual": [],
}

DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
PLACEHOLDER_RE = re.compile(r"REPLACE_ME|example\.com|[<>]", re.I)


def is_placeholder(v) -> bool:
    return (not v) or bool(PLACEHOLDER_RE.search(str(v)))

RECIPES = {
    "fly": {
        "deploy": "flyctl deploy --app {app} --image-label {tag} --strategy rolling",
        "native_rollback": "flyctl releases rollback --app {app} --yes",
    },
    "vercel": {
        "deploy": "vercel deploy --prebuilt {prod_flag} --yes --token $VERCEL_TOKEN",
        "native_rollback": "vercel rollback --yes --token $VERCEL_TOKEN",
    },
    "netlify": {
        "deploy": "netlify deploy {prod_flag} --site {app} --message {tag}",
    },
    "serverless": {
        "deploy": "serverless deploy --stage {env}",
    },
    "sam": {
        "deploy": "sam deploy --config-env {env} --no-confirm-changeset --no-fail-on-empty-changeset",
    },
    "helm": {
        "deploy": "helm upgrade --install {release} {chart} --namespace {namespace} --set image.tag={tag} --wait",
        "native_rollback": "helm rollback {release} --namespace {namespace}",
    },
    "kubernetes": {
        "deploy": "kubectl -n {namespace} set image deployment/{app} {app}={image}:{tag} && kubectl -n {namespace} rollout status deployment/{app}",
        "native_rollback": "kubectl -n {namespace} rollout undo deployment/{app}",
    },
    "cloudrun": {
        "deploy": "gcloud run deploy {app} --image {image}:{tag} --region {region} --project {project} --quiet",
    },
    "containerapps": {
        "deploy": "az containerapp update --name {app} --resource-group {resource_group} --image {image_ref} --output none",
    },
    "script": {
        "deploy": "bash .specdev/deploy/deploy.sh {env} {tag}",
        "native_rollback": "bash .specdev/deploy/rollback.sh {env}",
    },
    "manual": {},
}

CTX_KEYS = ("app", "tag", "env", "url", "prod_flag", "health_path",
            "chart", "namespace", "release", "image", "registry", "region", "project",
            "resource_group")


def load_profile() -> dict:
    if not PROFILE.exists():
        sys.exit(f"ERROR: {PROFILE} missing — run detect_deploy.py first.")
    return json.loads(PROFILE.read_text(encoding="utf-8"))


def read_target() -> str:
    """The configured target, or 'manual' when there is nothing configured.

    'manual' means "no automatic deployment for this repo" — the state
    detect_deploy.py writes for a new product, and the state a repo that never
    deploys stays in. deploy.yml reads this to skip the chain instead of
    failing preflight. A missing profile is the same answer, so this never
    exits nonzero and never reds the gate job.
    """
    if not PROFILE.exists():
        return "manual"
    try:
        return json.loads(PROFILE.read_text(encoding="utf-8")).get("target") or "manual"
    except (json.JSONDecodeError, OSError):
        return "manual"


def ctx(profile: dict, env: str = "", tag: str = "", digest: str = "") -> dict:
    c = {k: "" for k in CTX_KEYS}
    c.update(profile.get("params", {}))
    # Per-environment param overrides (e.g. a distinct app/namespace per env).
    c.update(profile.get("environments", {}).get(env, {}).get("params", {}))
    c["env"], c["tag"] = env, tag
    c["image_ref"] = f"{c['image']}@{digest}" if digest else f"{c['image']}:{tag}"
    c["health_path"] = profile.get("health_path", "/health")
    c["url"] = profile.get("environments", {}).get(env, {}).get("url", "")
    c["prod_flag"] = "--prod" if env == "production" else ""
    return c


def run(cmd: str, dry: bool) -> None:
    print(f"$ {cmd}")
    if not dry:
        subprocess.run(cmd, shell=True, check=True)


RELEASE_TAG_RE = re.compile(r"^(.*?)\d{8}-[0-9a-f]{7}$")


def previous_tag(current: str = "") -> str | None:
    """The release before `current`. With several units in one repo the newest
    tags belong to whichever unit deployed last, so when the caller names the
    release it shipped, only tags with that unit's prefix are considered."""
    try:
        out = subprocess.check_output(
            ["git", "tag", "--sort=-creatordate"], text=True, stderr=subprocess.DEVNULL)
    except Exception:
        return None
    tags = [t for t in out.splitlines() if t.strip()]
    if m := RELEASE_TAG_RE.match(current):
        mine = [t for t in tags if t != current
                and (n := RELEASE_TAG_RE.match(t)) and n[1] == m[1]]
        return mine[0] if mine else None
    return tags[1] if len(tags) > 1 else None  # [0] is the release just shipped


def do_deploy(profile, env, tag, dry, digest=""):
    target = profile["target"]
    tmpl = RECIPES.get(target, {}).get("deploy")
    if not tmpl:
        sys.exit(f"ERROR: target '{target}' has no deploy recipe. Set a concrete "
                 f"target in {PROFILE} or add .specdev/deploy/deploy.sh (target 'script').")
    if digest:
        if "{image_ref}" not in tmpl:
            sys.exit(f"ERROR: target '{target}' cannot deploy by digest; "
                     "refusing to fall back to a movable tag.")
        if not DIGEST_RE.fullmatch(digest):
            sys.exit("ERROR: --digest must look like sha256:<64 hex characters>")
    run(tmpl.format(**ctx(profile, env, tag, digest)), dry)
    print(f"Deployed {digest or tag or '(current)'} to {env}.")


def do_rollback(profile, env, dry, current=""):
    target = profile["target"]
    mode = profile.get("rollback", "manual")

    if mode == "native":
        tmpl = RECIPES.get(target, {}).get("native_rollback")
        if target == "script" and not (ROOT / ".specdev" / "deploy" / "rollback.sh").exists():
            tmpl = None  # fall through to redeploy-previous
        if tmpl:
            run(tmpl.format(**ctx(profile, env)), dry)
            print(f"Native rollback issued for {env}.")
            return

    if mode in ("native", "redeploy-previous-tag"):
        prev = previous_tag(current)
        if not prev:
            sys.exit(f"ERROR: no previous release tag to roll {env} back to — "
                     f"manual intervention required (incident left open).")
        print(f"Rolling {env} back to previous release {prev}.")
        do_deploy(profile, env, prev, dry)
        return

    sys.exit(f"ERROR: rollback strategy '{mode}' is manual — intervene by hand.")


def do_health(profile, url, dry):
    target = url.rstrip("/") + profile.get("health_path", "/health")
    run(f'curl --fail --retry 5 --retry-delay 5 --show-error --silent "{target}"', dry)
    print(f"Health check passed: {target}")


PROBES = {
    "fly": "flyctl status --app {app}",
    "kubernetes": "kubectl -n {namespace} get deployment {app}",
    "helm": "helm status {release} --namespace {namespace}",
    "containerapps": "az containerapp show --name {app} --resource-group {resource_group}",
    "vercel": "vercel projects ls",
    "netlify": "netlify status",
}


def run_probe(profile, env, dry) -> bool | None:
    """Best-effort liveness check. Returns True/False, or None if no probe or
    the platform CLI/credentials are unavailable (never fatal)."""
    tmpl = PROBES.get(profile["target"])
    if not tmpl:
        return None
    cmd = tmpl.format(**ctx(profile, env))
    print(f"$ {cmd}")
    if dry:
        return None
    try:
        subprocess.run(cmd, shell=True, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return None  # CLI/creds absent — unverified, not failed


def do_preflight(profile, env, probe, dry) -> int:
    """Verification gate: refuse to deploy until every destination fact is
    resolved (discovered or documented) and well-formed."""
    target = profile["target"]
    problems = []

    if target == "manual":
        problems.append("target is 'manual' — set a concrete target or add .specdev/deploy/deploy.sh")
    # What a deploy would actually use, per-environment overrides included.
    params = {**profile.get("params", {}),
              **profile.get("environments", {}).get(env, {}).get("params", {})}
    for p in REQUIRED.get(target, []):
        v = params.get(p, "")
        if is_placeholder(v):
            problems.append(f"params.{p} is unresolved ({v or 'missing'})")
    url = profile.get("environments", {}).get(env, {}).get("url", "")
    if is_placeholder(url) or not str(url).startswith("https://"):
        problems.append(f"environments.{env}.url is unresolved ({url or 'missing'})")

    if problems:
        print(f"PREFLIGHT FAILED for {env} (target={target}):")
        for p in problems:
            print(f"  - {p}")
        print("Resolve each in .specdev/deploy.profile.json - discover it (re-run "
              "detect_deploy.py) or document it by hand. Auto-deploy is blocked "
              "until this is green.")
        return 1

    probed = run_probe(profile, env, dry) if probe else None
    state = "verified via probe" if probed else (
        "probe unavailable (CLI/creds absent)" if probe else "config-verified")
    if not dry:
        profile.setdefault("verified", {})[env] = {
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "probe": bool(probed),
        }
        PROFILE.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    print(f"PREFLIGHT OK for {env} (target={target}; {state}).")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("deploy", "rollback", "health", "url", "preflight", "target", "image"):
        p = sub.add_parser(name)
        p.add_argument("--root", default=".",
                       help="governed unit root (default: repo root)")
        p.add_argument("--env")
        p.add_argument("--tag", default="")
        p.add_argument("--digest", default="",
                       help="deploy: the exact image digest to ship")
        p.add_argument("--url", default="")
        p.add_argument("--probe", action="store_true",
                       help="preflight: also attempt a live platform probe")
        p.add_argument("--dry-run", action="store_true")

    args = ap.parse_args()
    set_root(args.root)

    # Answerable without a profile — must not exit nonzero (CI reads it).
    if args.cmd == "target":
        print(read_target())
        return 0

    profile = load_profile()

    if args.cmd == "deploy":
        do_deploy(profile, args.env, args.tag, args.dry_run, args.digest)
    elif args.cmd == "rollback":
        do_rollback(profile, args.env, args.dry_run, args.tag)
    elif args.cmd == "health":
        do_health(profile, args.url, args.dry_run)
    elif args.cmd == "url":
        print(profile.get("environments", {}).get(args.env, {}).get("url", ""))
    elif args.cmd == "image":
        print(profile.get("params", {}).get("image", ""))
    elif args.cmd == "preflight":
        return do_preflight(profile, args.env, args.probe, args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
