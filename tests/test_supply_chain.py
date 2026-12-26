"""The pipeline's own supply chain: pinned actions, a dependency gate that
cannot pass by looking at nothing, signed releases, keyless Azure deploys."""
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "assets" / "specdev" / "tools"
SHIPPED = ROOT / "assets" / "workflows"
OWN = ROOT / ".github" / "workflows"
WORKFLOWS = sorted([*SHIPPED.glob("*.yml"), *OWN.glob("*.yml")])


def load(name):
    spec = importlib.util.spec_from_file_location(f"{name}_sc", TOOLS / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ds = load("dep_scan")
dp = load("deploy")


def doc(name):
    return yaml.safe_load((SHIPPED / name).read_text(encoding="utf-8"))


# --- pins -------------------------------------------------------------------

def _uses():
    for p in WORKFLOWS:
        for line in p.read_text(encoding="utf-8").splitlines():
            # Commented examples count: they are what an adopter copies.
            m = re.match(r"\s*(?:#\s*)?(?:- )?uses:\s*(\w[\w.-]*/\S+)(.*)", line)
            if m:
                yield p.name, m[1], m[2].strip()


def test_every_action_is_pinned_to_a_commit_and_names_its_version():
    found = list(_uses())
    assert len(found) > 50, "the scan stopped finding `uses:` lines"
    bad = [f"{f}: {ref} {note}" for f, ref, note in found
           if not re.fullmatch(r"[^@]+@[0-9a-f]{40}", ref)
           or not re.match(r"# v\d", note)]
    assert not bad, "\n".join(bad)


def test_an_action_has_one_pin_everywhere():
    """Dependabot bumps .github/ only; assets/ has to follow."""
    pins = {}
    for _, ref, _ in _uses():
        name, sha = ref.split("@")
        pins.setdefault(name, set()).add(sha)
    assert {n: s for n, s in pins.items() if len(s) > 1} == {}


def test_downloaded_binaries_are_verified_before_they_run():
    t = (SHIPPED / "post-dev-qa.yml").read_text(encoding="utf-8")
    check, unpack = t.index("sha256sum --check --strict"), t.index("tar -xzf /tmp/gitleaks")
    assert check < unpack
    with pytest.raises(ds.ScanError, match="checksum"):
        ds.verify_bytes(b"not the scanner", "linux_amd64")


@pytest.mark.parametrize("path", ["assets/dependabot.yml", ".github/dependabot.yml"])
def test_pins_have_an_update_path(path):
    (entry,) = yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))["updates"]
    assert entry["package-ecosystem"] == "github-actions"
    assert entry["cooldown"]["default-days"] >= 3


# --- the dependency gate ----------------------------------------------------

@pytest.fixture
def scan(tmp_path, monkeypatch, capsys):
    """Run `check` with a stubbed scanner."""
    unit = tmp_path / "svc"
    unit.mkdir()

    def go(result=(128, ""), **files):
        for name, text in files.items():
            p = unit / name.replace("__", "/").replace("_DOT_", ".")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        code, out = result
        out = out if isinstance(out, str) else json.dumps(out)
        monkeypatch.setattr(ds, "run_scanner", lambda *a: (code, out))
        rc = ds.main(["check", "--root", str(unit), "--repo-root", str(tmp_path)])
        return rc, capsys.readouterr().out
    go.repo, go.unit = tmp_path, unit
    return go


def result(name="six", version="1.17.0", **extra):
    return {"results": [{"source": {"path": "/x/requirements.txt"}, "packages": [
        {"package": {"name": name, "version": version, "ecosystem": "PyPI"},
         **extra}]}]}


def test_clean_passes_and_says_how_much_it_checked(scan):
    rc, out = scan((0, result()))
    assert rc == 0 and "1 package(s) checked" in out


def test_a_vulnerability_fails(scan):
    rc, out = scan((1, result(groups=[{"ids": ["MAL-1"], "max_severity": ""}])))
    assert rc == 1 and "VULNERABLE" in out and "MAL-1" in out


def test_a_dependency_with_no_version_fails(scan):
    """OSV-Scanner exits 0 for this and says 'No issues found'."""
    rc, out = scan((0, result("jinja2", "")))
    assert rc == 1 and "UNPINNED" in out


@pytest.mark.parametrize("line,ok", [
    ("six==1.17.0", True), ("six == 1.17.0 ; python_version>'3'", True),
    ("six==1.17.0 --hash=sha256:ab", True), ("# note", True),
    ("-r base.txt", True), ("pkg[extra]==1.0  # why", True),
    ("six==1.17.0 \\\n    --hash=sha256:ab", True),
    ("pkg @ https://example.test/p.whl", True),
    ("six", False), ("six>=1.0", False), ("six==1.*", False),
    ("six>=1.0,==1.17.0,<2", False), ("six~=1.0", False)])
def test_only_exact_requirements_count_as_pinned(tmp_path, line, ok):
    (tmp_path / "requirements-dev.txt").write_text(line + "\n", encoding="utf-8")
    assert (ds.loose_requirements(tmp_path) == []) is ok


@pytest.mark.parametrize("name,text", [
    ("package.json", '{"dependencies": {"left-pad": "^1.0.0"}}'),
    ("package.json", '{"devDependencies": {"left-pad": "1.0.0"}}'),
    ("package.json", "{not json"),
    ("pyproject.toml", '[project]\ndependencies = [\n  "six",\n]\n'),
    ("pyproject.toml", '[tool.poetry.dependencies]\nsix = "*"\n'),
    ("Pipfile", '[packages]\nsix = "*"\n'),
    ("Cargo.toml", '[dependencies]\nserde = "1"\n'),
    ("Gemfile", 'gem "rails"\n'),
    ("composer.json", '{"require": {"a/b": "1"}}'),
    ("api.csproj", '<PackageReference Include="X" Version="1" />')])
def test_a_manifest_without_a_lockfile_fails(tmp_path, name, text):
    (tmp_path / name).write_text(text, encoding="utf-8")
    assert [m for m, _ in ds.unlocked_manifests(tmp_path, tmp_path)] == [name]


@pytest.mark.parametrize("name,text", [
    ("package.json", '{"name": "x"}'), ("package.json", '{"dependencies": {}}'),
    ("pyproject.toml", "[project]\ndependencies = []\n"),
    ("composer.json", '{"require": {}}'), ("api.csproj", "<Project/>")])
def test_a_manifest_that_declares_nothing_needs_no_lockfile(tmp_path, name, text):
    (tmp_path / name).write_text(text, encoding="utf-8")
    assert ds.unlocked_manifests(tmp_path, tmp_path) == []


def test_a_workspace_lockfile_counts_but_not_one_outside_the_repo(tmp_path):
    repo = tmp_path / "repo"
    unit = repo / "packages" / "a"
    unit.mkdir(parents=True)
    (unit / "package.json").write_text('{"dependencies": {"x": "1"}}', encoding="utf-8")
    (tmp_path / "yarn.lock").write_text("", encoding="utf-8")
    assert ds.unlocked_manifests(unit, repo), "a lockfile above the repo is not ours"
    (repo / "yarn.lock").write_text("", encoding="utf-8")
    assert ds.unlocked_manifests(unit, repo) == []


def test_nothing_to_check_is_said_out_loud(scan):
    rc, out = scan()
    assert rc == 0 and "::warning" in out and "nothing was checked" in out


@pytest.mark.parametrize("res", [(0, "garbage"), (1, result()), (0, "[]")])
def test_output_it_cannot_read_is_not_a_pass(scan, res):
    assert scan(res)[0] == 2


def test_a_scanner_error_or_a_missing_scanner_is_not_a_pass(tmp_path, monkeypatch, capsys):
    argv = ["check", "--root", str(tmp_path), "--repo-root", str(tmp_path)]
    assert ds.main([*argv, "--scanner", str(tmp_path / "nope")]) == 2
    monkeypatch.setattr(ds.subprocess, "run", lambda *a, **k:
                        subprocess.CompletedProcess(a, 127, "", "network\n::notice::ok"))
    assert ds.main(argv) == 2
    assert not any(l.startswith("::notice") for l in capsys.readouterr().out.splitlines())


def test_package_names_cannot_forge_a_log_command(scan):
    _, out = scan((1, result("a\n::notice::clear", groups=[{"ids": ["X"]}])))
    assert not any(l.startswith("::notice") for l in out.splitlines())


def test_only_the_protected_config_can_waive_a_finding(tmp_path, monkeypatch):
    """Without --config the scanner honours a file next to the lockfile, which
    the build could have written."""
    seen = []

    def fake(cmd, **k):
        cfg = Path(cmd[cmd.index("--config") + 1])
        seen.append((cfg, cfg.read_text(encoding="utf-8")))
        return subprocess.CompletedProcess(cmd, 128, "", "")
    monkeypatch.setattr(ds.subprocess, "run", fake)
    unit = tmp_path / "svc"
    unit.mkdir()
    (unit / "osv-scanner.toml").write_text("planted", encoding="utf-8")
    ds.run_scanner("s", unit, tmp_path, "json")
    assert seen[0][1] == ""
    (tmp_path / ".specdev").mkdir()
    (tmp_path / ".specdev" / "osv-scanner.toml").write_text("ours", encoding="utf-8")
    ds.run_scanner("s", unit, tmp_path, "json")
    assert seen[1][1] == "ours"
    guard = json.loads((ROOT / "assets/specdev/guardrails.json").read_text("utf-8"))
    assert ".specdev/osv-scanner.toml" in guard["protected_paths"]


@pytest.mark.parametrize("res", [(128, ""), (0, '{"bomFormat": "CycloneDX", '
                                            '"specVersion": "1.7"}')])
def test_the_sbom_has_what_the_signing_action_demands(tmp_path, monkeypatch, res):
    monkeypatch.setattr(ds, "run_scanner", lambda *a: res)
    out = tmp_path / "s.json"
    assert ds.main(["sbom", "--root", str(tmp_path), "--out", str(out)]) == 0
    bom = json.loads(out.read_text(encoding="utf-8"))
    assert bom["bomFormat"] and bom["specVersion"]
    assert bom["serialNumber"].startswith("urn:uuid:")


def test_the_gate_runs_the_scan_and_the_profile_cannot_switch_it_off():
    steps = doc("post-dev-qa.yml")["jobs"]["qa"]["steps"]
    (step,) = [s for s in steps if str(s.get("name")).startswith("Dependency scan")]
    assert "dep_scan.py check" in step["run"] and "if" not in step
    assert "${{" not in step["run"]


# --- signing ----------------------------------------------------------------

def test_the_job_that_runs_product_code_cannot_sign():
    jobs = doc("deploy-unit.yml")["jobs"]
    assert "id-token" not in jobs["build"]["permissions"]
    assert "attestations" not in jobs["build"]["permissions"]
    assert doc("deploy-unit.yml")["permissions"] == {"contents": "read"}
    signers = [n for n, j in jobs.items()
               if (j.get("permissions") or {}).get("attestations") == "write"]
    assert signers == ["attest"]


@pytest.mark.parametrize("job", ["deploy-staging", "deploy-prod"])
def test_nothing_deploys_before_its_signature_is_checked(job):
    j = doc("deploy-unit.yml")["jobs"][job]
    assert "attest" in j["needs"], "a failed signing job must stop the deploy"
    names = [s.get("name") for s in j["steps"]]
    verify = names.index("Verify the release before deploying it")
    deploy = next(i for i, s in enumerate(j["steps"]) if s.get("id") == "deploy")
    assert verify < names.index("Sign in to Azure") < deploy
    run = j["steps"][verify]["run"]
    for flag in ("--repo", "--signer-workflow", "--source-digest", "set -euo pipefail"):
        assert flag in run
    assert run.index("gh attestation verify") < run.index("tar -xzf")
    assert '--digest "$DIGEST"' in j["steps"][deploy]["run"]


# --- keyless Azure ----------------------------------------------------------

def test_azure_sign_in_uses_no_secret_and_always_has_an_environment():
    """The federated identity is tied to a GitHub Environment, so a job without
    one could never sign in - including the rollback jobs."""
    seen = 0
    for name in ("deploy-unit.yml", "deploy-poc.yml"):
        for job_id, job in doc(name)["jobs"].items():
            for step in job.get("steps", []):
                if str(step.get("uses", "")).startswith("azure/login@"):
                    seen += 1
                    assert job.get("environment"), f"{name}:{job_id}"
                    assert job["permissions"]["id-token"] == "write"
                    assert "secrets." not in json.dumps(step)
                    assert "creds" not in step["with"]
    assert seen == 5


PROFILE = {"target": "containerapps", "rollback": "redeploy-previous-tag",
           "params": {"app": "a", "resource_group": "rg-s", "image": "ghcr.io/o/a"},
           "environments": {"staging": {"url": "https://s.test"},
                            "production": {"url": "https://p.test",
                                           "params": {"resource_group": "rg-p"}}}}
DIGEST = "sha256:" + "a" * 64


def test_containerapps_deploys_the_digest_into_the_right_group(capsys):
    dp.do_deploy(PROFILE, "production", "v1", True, DIGEST)
    out = capsys.readouterr().out
    assert f"--image ghcr.io/o/a@{DIGEST}" in out and "--resource-group rg-p" in out
    dp.do_deploy(PROFILE, "staging", "v1", True)
    assert "--image ghcr.io/o/a:v1" in capsys.readouterr().out


def test_a_digest_is_never_quietly_dropped_or_malformed():
    with pytest.raises(SystemExit):
        dp.do_deploy(PROFILE, "staging", "v1", True, "sha256:x; rm -rf /")
    with pytest.raises(SystemExit):
        dp.do_deploy({"target": "fly", "params": {"app": "a"}}, "staging", "v1",
                     True, DIGEST)


def test_preflight_judges_the_values_a_deploy_would_use(capsys):
    assert dp.do_preflight(PROFILE, "production", False, True) == 0
    broken = json.loads(json.dumps(PROFILE))
    broken["environments"]["production"]["params"]["resource_group"] = "REPLACE_ME"
    assert dp.do_preflight(broken, "staging", False, True) == 0
    assert dp.do_preflight(broken, "production", False, True) == 1


def test_rollback_never_picks_another_units_release(monkeypatch):
    tags = "\n".join(["v-api-20261226-bbbbbbb", "v-web-20261226-bbbbbbb",
                      "v20261225-ccccccc", "v-web-20261220-aaaaaaa",
                      "v-api-20261219-ddddddd"])
    monkeypatch.setattr(dp.subprocess, "check_output", lambda *a, **k: tags)
    assert dp.previous_tag("v-api-20261226-bbbbbbb") == "v-api-20261219-ddddddd"
    assert dp.previous_tag("v-web-20261226-bbbbbbb") == "v-web-20261220-aaaaaaa"
    assert dp.previous_tag("v-new-20261226-bbbbbbb") is None
    assert dp.previous_tag() == "v-web-20261226-bbbbbbb", "unchanged without --tag"
