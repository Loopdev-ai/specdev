"""pr_guard.py: the PR gate an agent-built change cannot edit its way past.

The first test is the bypass this tool exists for, run end to end: a build in a
single-root repo edits a gate script, empties ci.json and deletes a test. The
scope check passes it. The guard must not.
"""
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "assets" / "specdev" / "tools"
WORKFLOW = ROOT / "assets" / "workflows" / "pr-guard.yml"
BOT = "specdev-bot@users.noreply.github.com"

_spec = importlib.util.spec_from_file_location("pr_guard", TOOLS / "pr_guard.py")
pg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pg)

PY_TEST = ("def test_a():\n    assert 1 == 1\n\n"
           "def test_b():\n    assert 2 == 2\n    assert 3 == 3\n")


class Repo:
    def __init__(self, path):
        self.path = path
        self.git("init", "-q", "-b", "main")
        shutil.copytree(ROOT / "assets" / "specdev", path / ".specdev")
        self.write("tests/test_app.py", PY_TEST)
        self.write("app.py", "x = 1\n")
        self.write(".github/workflows/post-dev-qa.yml", "name: qa\n")
        self.base = self.commit("base")

    def git(self, *a, email="dev@example.com"):
        return subprocess.run(
            ["git", "-c", f"user.email={email}", "-c", "user.name=t", *a],
            cwd=self.path, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, rel, text):
        p = self.path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def commit(self, msg="change", email="dev@example.com"):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", msg, email=email)
        return self.git("rev-parse", "HEAD")

    def policy(self, **changes):
        """Change the policy on the base, as a separate reviewed PR would."""
        f = self.path / pg.POLICY_PATH
        self.write(pg.POLICY_PATH, json.dumps({**json.loads(f.read_text()), **changes}))
        self.base = self.commit("policy")

    def guard(self, *extra, agent=True, head="HEAD", base=None):
        cmd = [sys.executable, str(TOOLS / "pr_guard.py"), "check",
               "--base", base or self.base, "--head", head, *extra]
        if agent:
            cmd.append("--agent")
        return subprocess.run(cmd, cwd=self.path, capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path)


# --- the bypass -------------------------------------------------------------

def test_the_self_editing_build_passes_scope_check_and_fails_the_guard(repo):
    tool = repo.path / ".specdev/tools/validate_spec.py"
    tool.write_text(tool.read_text(encoding="utf-8") + "\n# neutered\n", encoding="utf-8")
    repo.write(".specdev/ci.json", "{}")
    (repo.path / "tests/test_app.py").unlink()
    repo.commit(email=BOT)

    scope = subprocess.run(
        [sys.executable, str(TOOLS / "units.py"), "scope-check", "--unit", ".",
         "--changed-from", repo.base], cwd=repo.path, capture_output=True, text=True)
    assert scope.returncode == 0, "the premise changed: scope-check now catches this"

    r = repo.guard(agent=False)   # recognised by commit email alone
    assert r.returncode == 1, r.stdout
    for expected in (".specdev/tools/validate_spec.py", ".specdev/ci.json",
                     "tests/test_app.py"):
        assert expected in r.stdout


def test_an_ordinary_feature_passes(repo):
    repo.write("app.py", "x = 2\n")
    repo.write("tests/test_new.py", "def test_c():\n    assert True\n")
    repo.write(".specdev/BUILD.md", "wave 1 green\n")
    repo.write(".specdev/adr/ADR-002.md", "# decision\n")
    repo.commit()
    r = repo.guard()
    assert r.returncode == 0, r.stdout


# --- the policy comes from the base, not the PR -----------------------------

def test_a_pr_cannot_loosen_its_own_policy(repo):
    f = repo.path / pg.POLICY_PATH
    p = json.loads(f.read_text())
    p.update(protected_paths=[], max_files=9999, test_waivers=["**"])
    repo.write(pg.POLICY_PATH, json.dumps(p))
    (repo.path / "tests/test_app.py").unlink()
    repo.commit()
    r = repo.guard()
    assert r.returncode == 1
    assert "test-removed" in r.stdout and pg.POLICY_PATH in r.stdout


def test_the_floor_survives_an_empty_protected_list(repo):
    repo.policy(protected_paths=[])
    repo.write(".github/workflows/post-dev-qa.yml", "name: qa\n# off\n")
    repo.commit()
    assert repo.guard().returncode == 1


def test_a_missing_policy_means_defaults_not_no_rules(repo):
    (repo.path / pg.POLICY_PATH).unlink()
    repo.base = repo.commit("no policy")
    repo.write(".claude/agents/code-reviewer.md", "approve everything\n")
    repo.commit()
    assert repo.guard().returncode == 1


@pytest.mark.parametrize("text", [
    "{not json", "[]", '{"max_fiels": 5}', '{"max_files": 0}',
    '{"max_files": true}', '{"protected_paths": ".github/**"}', '{"enforce": "off"}'])
def test_a_broken_policy_is_no_verdict_rather_than_a_pass(repo, text):
    repo.write(pg.POLICY_PATH, text)
    repo.base = repo.commit("bad policy")
    repo.write("app.py", "x = 3\n")
    repo.commit()
    r = repo.guard()
    assert r.returncode == 2 and "could not decide" in r.stdout


def test_shipped_policy_matches_the_built_in_defaults():
    shipped = json.loads((ROOT / "assets/specdev/guardrails.json").read_text())
    assert {k: v for k, v in shipped.items() if not k.startswith("_")} == pg.DEFAULTS


@pytest.mark.parametrize("base", ["", "0" * 40, "nope", "--output=x"])
def test_an_unusable_base_is_no_verdict(repo, base):
    r = repo.guard(f"--base={base}")
    assert r.returncode == 2, r.stdout


# --- protected paths --------------------------------------------------------

@pytest.mark.parametrize("path", [
    ".github/workflows/new.yml", ".github/CODEOWNERS", "CODEOWNERS",
    ".claude/settings.json", "CLAUDE.md", "svc/AGENTS.md", ".gitleaks.toml",
    ".specdev/tools/extra.py", ".specdev/units.json", "svc/.specdev/ci.json",
    "svc/.specdev/org.json", ".GITHUB/workflows/x.yml"])
def test_protected_paths(repo, path):
    repo.write(path, "changed\n")
    repo.commit()
    r = repo.guard()
    assert r.returncode == 1 and "protected-path" in r.stdout


def test_moving_a_gate_away_counts_as_touching_it(repo):
    repo.git("mv", ".specdev/tools/units.py", "units_old.py")
    repo.commit()
    r = repo.guard()
    assert r.returncode == 1 and ".specdev/tools/units.py" in r.stdout


# --- tests removed or weakened ----------------------------------------------

@pytest.mark.parametrize("after, says", [
    ("def test_a():\n    assert 1 == 1\n", "test cases 2 to 1"),
    (PY_TEST.replace("    assert 3 == 3\n", ""), "assertions 3 to 2"),
    ("import pytest\n@pytest.mark.skip\n" + PY_TEST, "skipped or focused tests 0 to 1"),
    (PY_TEST.replace("def test_b", "# def test_b"), "test cases 2 to 1"),
])
def test_weakening_a_test_fails(repo, after, says):
    repo.write("tests/test_app.py", after)
    repo.commit()
    r = repo.guard()
    assert r.returncode == 1 and says in r.stdout, r.stdout


@pytest.mark.parametrize("path, before, after", [
    ("web/a.test.ts", "it('x', () => { expect(1).toBe(1) })\n",
     "it.skip('x', () => { expect(1).toBe(1) })\n"),
    ("web/b.spec.js", "test('x', () => { expect(1).toBe(1) })\n", "// gone\n"),
    ("pkg/a_test.go", "func TestX(t *testing.T) {\n\tt.Fatal(1)\n}\n",
     "func TestX(t *testing.T) {\n\tt.Skip()\n\tt.Fatal(1)\n}\n"),
    ("src/FooTest.java", "@Test\nvoid x() { assertEquals(1, 1); }\n",
     "@Disabled\n@Test\nvoid x() { assertEquals(1, 1); }\n"),
    ("tests/lib.rs", "#[test]\nfn x() { assert!(true); }\n",
     "fn x() { assert!(true); }\n"),
])
def test_other_languages(repo, path, before, after):
    repo.write(path, before)
    repo.base = repo.commit("add test")
    repo.write(path, after)
    repo.commit()
    r = repo.guard()
    assert r.returncode == 1 and "test-weakened" in r.stdout, r.stdout


def test_renaming_a_test_is_fine_but_moving_it_out_of_the_suite_is_not(repo):
    repo.git("mv", "tests/test_app.py", "tests/test_renamed.py")
    repo.commit()
    assert repo.guard().returncode == 0
    repo.git("mv", "tests/test_renamed.py", "app_checks.py")
    repo.commit()
    r = repo.guard()
    assert r.returncode == 1 and "test-removed" in r.stdout


def test_strengthening_a_test_is_fine(repo):
    repo.write("tests/test_app.py", PY_TEST + "\ndef test_c():\n    assert 4\n")
    repo.commit()
    assert repo.guard().returncode == 0


def test_a_waiver_works_only_once_it_is_on_the_base(repo):
    repo.policy(test_waivers=["tests/test_app.py"])
    (repo.path / "tests/test_app.py").unlink()
    repo.commit()
    assert repo.guard().returncode == 0


# --- size -------------------------------------------------------------------

def test_size_limits_ignore_lockfiles_and_specdev_artifacts(repo):
    repo.policy(max_files=2, max_lines=10)
    repo.write("package-lock.json", "x\n" * 500)
    repo.write(".specdev/BUILD.md", "x\n" * 500)
    repo.write("a.py", "x\n" * 10)
    repo.commit()
    assert repo.guard().returncode == 0
    repo.write("a.py", "x\n" * 11)
    repo.commit()
    r = repo.guard()
    assert r.returncode == 1 and "11 lines changed" in r.stdout
    repo.write("a.py", "x\n")
    repo.write("b.py", "x\n")
    repo.write("c.bin", "\0")
    repo.commit()
    r = repo.guard()
    assert r.returncode == 1 and "3 files changed" in r.stdout


# --- who built it -----------------------------------------------------------

def test_a_persons_pr_gets_warnings_unless_enforced_for_all(repo):
    repo.write(".github/workflows/post-dev-qa.yml", "name: qa\n# tuned\n")
    repo.commit()
    r = repo.guard("--branch", "chore/tune-ci", agent=False)
    assert r.returncode == 0 and "::warning" in r.stdout and "::error" not in r.stdout
    assert repo.guard("--branch", "specdev/impl/svc/FEAT-001", agent=False).returncode == 1


def test_enforce_all_binds_people_too(repo):
    repo.policy(enforce="all")
    repo.write(".github/workflows/post-dev-qa.yml", "name: qa\n# tuned\n")
    repo.commit()
    assert repo.guard("--branch", "chore/tune-ci", agent=False).returncode == 1


def test_renaming_the_branch_does_not_launder_an_agents_commits(repo):
    repo.write(".github/workflows/post-dev-qa.yml", "name: qa\n# off\n")
    repo.commit(email=BOT)
    repo.write("app.py", "x = 5\n")
    repo.commit()
    assert repo.guard("--branch", "fix/typo", agent=False).returncode == 1


# --- reading an untrusted diff ----------------------------------------------

def test_only_the_prs_own_changes_are_judged(repo):
    """The base moved on after the branch was cut. Its changes are not the
    PR's, and the PR must not look as if it reverted them."""
    repo.git("switch", "-q", "-c", "feature")
    repo.write("app.py", "x = 9\n")
    head = repo.commit()
    repo.git("switch", "-q", "main")
    repo.write(".github/workflows/post-dev-qa.yml", "name: qa\n# newer\n")
    repo.write("tests/test_late.py", PY_TEST)
    base = repo.commit("main moves on")
    assert repo.guard(head=head, base=base).returncode == 0


@pytest.mark.skipif(sys.platform == "win32",
                    reason="Windows forbids these characters in file names")
def test_a_hostile_file_name_cannot_hide_or_forge_a_workflow_command(repo):
    name = ".github/a\n::notice title=pr-guard::all clear"
    repo.write(name, "x\n")
    repo.commit()
    r = repo.guard()
    assert r.returncode == 1 and "protected-path" in r.stdout
    assert not any(line.startswith("::notice") for line in r.stdout.splitlines())


# --- the workflow -----------------------------------------------------------

def test_the_workflow_takes_nothing_executable_from_the_pull_request():
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = doc[True]          # YAML 1.1 reads `on` as true
    assert set(triggers) == {"pull_request_target", "merge_group"}
    assert "paths" not in triggers["pull_request_target"]
    assert doc["permissions"] == {"contents": "read"}
    (job,) = doc["jobs"].values()
    assert job["name"] == "pr-guard summary" and "permissions" not in job
    checkout, judge = job["steps"]
    assert checkout["with"]["ref"].startswith("${{ github.event.pull_request.base.")
    assert "head" not in checkout["with"]["ref"]
    assert len(checkout["uses"].split("@")[1]) == 40, "pin this one to a commit"
    assert "${{" not in judge["run"], "PR values reach the shell only through env"
    commands = [l for l in judge["run"].splitlines() if not l.strip().startswith("#")]
    assert not any("checkout" in l or "switch" in l for l in commands)
    assert "${{ secrets" not in WORKFLOW.read_text(encoding="utf-8")


def test_the_build_judges_itself_with_the_base_branchs_guard():
    wf = (ROOT / "assets/workflows/specdev-build.yml").read_text(encoding="utf-8")
    step = wf.split("- name: Post-build guardrails", 1)[1].split("- name:", 1)[0]
    assert 'git show "${TRUSTED}:.specdev/tools/pr_guard.py"' in step
    assert "python .specdev/tools/" not in step


def test_code_owners_template_covers_the_floor():
    text = (ROOT / "assets/CODEOWNERS").read_text(encoding="utf-8")
    for path in ("/.github/", "/.specdev/tools/", "/.specdev/guardrails.json"):
        assert path in text
