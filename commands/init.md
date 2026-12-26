---
description: Install the SpecDev pipeline (.specdev/ + GitHub workflows) into the current repository.
---

Install the SpecDev spec-driven delivery kit into the current working directory.
The plugin's templates live at `${CLAUDE_PLUGIN_ROOT}/assets/`.

Do this:

1. Confirm the current directory is the repository root (look for `.git`). If it
   isn't a git repo, tell the user and offer to `git init`, but do not proceed
   silently.
2. Copy `${CLAUDE_PLUGIN_ROOT}/assets/specdev/` → `./.specdev/` (including the
   `adr/` and `tools/` subfolders). **Do not overwrite** an existing `.specdev/`
   file — if one exists, list the conflicts and ask before replacing.

   **Exception — `.specdev/tools/` is shipped code, not user content.** It
   carries no repo-specific edits, so an existing install that keeps its old
   copy silently keeps old bugs. When `.specdev/` already exists, diff
   `tools/` against the plugin's, show what changed, and offer to update it.
   Same for `.github/workflows/` in step 3, and for the vendored
   `.claude/skills/specdev/` and the shipped `.claude/agents/*.md` in step
   3a2. **Offer them as one update, never piecemeal:** a newer tool can
   assert a procedure only the newer skill and agents describe (the pre-PR
   review loop is part of a prod build's terminal state), so new tools with
   an old skill fail every prod build. Everything else under `.specdev/`
   (spec, components, ADRs, `org.json`, `ci.json`, `guardrails.json`,
   `osv-scanner.toml`) is the repo's own and is
   never replaced without being asked.
3. Copy `${CLAUDE_PLUGIN_ROOT}/assets/workflows/*.yml` → `./.github/workflows/`
   (create the directory if needed; same no-overwrite rule).
3b. Copy `${CLAUDE_PLUGIN_ROOT}/assets/gitleaks.toml` → `./.gitleaks.toml` (same
   no-overwrite rule) so the secret-scan gate allowlists test fixtures.
3b2. **Code owners.** Copy `${CLAUDE_PLUGIN_ROOT}/assets/CODEOWNERS` →
   `./.github/CODEOWNERS` (same no-overwrite rule; if the repo already has a
   CODEOWNERS file in any location, offer to add these lines to it instead).
   Ask who owns the pipeline and replace every `@REPLACE_ME`.
3b3. **Action updates.** Copy `${CLAUDE_PLUGIN_ROOT}/assets/dependabot.yml` →
   `./.github/dependabot.yml` (same no-overwrite rule; if one exists, offer to
   add its `github-actions` entry). The workflows pin actions to commits, so
   this is how they receive fixes.
3a2. **Vendor the SpecDev skill + subagents for headless CI.** Copy
   `${CLAUDE_PLUGIN_ROOT}/skills/specdev/` → `./.claude/skills/specdev/` and
   `${CLAUDE_PLUGIN_ROOT}/agents/*.md` → `./.claude/agents/` (create the dirs;
   same no-overwrite rule). This lets `specdev-build.yml` run the build with
   `claude-code-action` — the runner loads the same skill and the
   component-builder / qa-verifier / adr-checker / spec-explorer and
   spec-reviewer / code-reviewer / intent-reviewer subagents from the repo, so
   the coordinator can offload work — including the pre-PR review loop — and
   stay context-bounded.

   **Reviewer model (optional).** Run `python .specdev/tools/run_manifest.py
   ci --get reviewer_model --require-explicit`. Only if it succeeds and
   prints something other than `inherit`, set `model:` in the three vendored
   reviewers (`.claude/agents/spec-reviewer.md`, `code-reviewer.md`,
   `intent-reviewer.md`) to that value — a reviewer on a different model
   from the builder is an experiment an adopter opts into, never a default.
   The agents already declare `effort:` (reviewers `xhigh`, builders and QA
   `high`); leave it.
3c. **Link to the org's architectural repo of record.** Ask the user for:
   - the governance repo (`owner/name` — the org's SpecDev repo holding
     `governance/adr/`), and the `ref` to track (`main`, or a tag to pin);
   - this repo's **classification** — fetch
     `governance/classification.json` from that repo and ask for **one value
     per axis** (e.g. seeded axes: `maturity` = poc | dev | prod, `audience` =
     internal | customer; orgs may define others — fall back to those seeds if
     the file is unreachable). This is a decision, not a detection: it
     determines which org ADRs bind this repo. Write it as an object, e.g.
     `{"maturity": "prod", "audience": "internal"}`, rewriting the template's
     axis keys to match the org's actual axes.
   Fill `.specdev/org.json` with the answers. If the org has no governance
   repo, leave the `REPLACE_ME` values — every org-ADR tool and gate is inert
   until it is configured.
3d. **Point Claude at the source of truth (only if 3c was configured).**
   Append this block to the repo's `CLAUDE.md` (create the file if absent; if
   the markers already exist, replace the block — idempotent):

   ```markdown
   <!-- specdev:org-adr-governance -->
   ## Org architecture governance
   This repo is classified **<axis: value, one per axis — e.g. maturity:
   prod, audience: internal>** and is governed by the org ADRs in
   `<owner/name>` (ref `<ref>`, path `governance/adr/`) — the architectural
   repo of record. Before making or documenting any
   architectural decision, and before opening any Spec or Implementation PR,
   dispatch the specdev `adr-checker` agent to verify the work against the
   applicable org ADRs. Never open a PR while it reports violations; fix
   automatically (builder → QA → re-check) and only stop for a genuine
   conflict that needs a human decision. Deviations require a local ADR plus
   a justified `superseded-by-local` entry — never silence.
   <!-- /specdev:org-adr-governance -->
   ```
4. **Determine the deploy target:** run `python .specdev/tools/detect_deploy.py`.
   It writes `.specdev/deploy.profile.json`. For an **existing** repo it detects
   the current platform; show the target, rollback strategy, and any
   `REPLACE_ME`/placeholder values to confirm. For a **new** product nothing is
   detected (target `manual`) — that is expected: the platform is an architecture
   decision. Point the user to `.specdev/deploy-platforms.md`, help them
   pick the simplest fit (not Kubernetes by default), record the decision via
   the **`/specdev:adr`** skill (scope tag `deployment`), then set
   `target` + `params` + `"locked": true`.

   **Ask for the deployment facts now, once.** For every fact the profile
   still marks `missing` or `REPLACE_ME`, and every placeholder URL, ask the
   user in one batch, write the answers into `deploy.profile.json`, and run
   `python .specdev/tools/deploy.py preflight --env staging` and
   `--env production`. These are per-repo facts: builds no longer stop to
   ask for them — a build lists any still missing in its PR body, and the
   `preflight` job blocks the merge until they are filled.
4b. **Single governed unit by default.** A freshly initialized repo is ONE
   governed unit rooted at the repo root — there is no `units.json` and none is
   needed. If the repo actually holds several projects at different maturities
   (some throwaway, some touching real systems), tell the user they can convert
   later with `python .specdev/tools/units.py migrate --unit <path>`, which
   splits the layout into per-unit `.specdev/` directories and writes the
   registry. Do NOT hand-create `.specdev/units.json` — an invalid registry
   fails `units.py check`, and every gate's discover job runs that check.
5. Do **not** commit. Leave the new files for the user to review.
6. Verify the tools run: `python .specdev/tools/validate_spec.py` and
   `python .specdev/tools/gen_traceability.py` should execute (Gate 1 will fail
   on the placeholder spec — that's expected). Also
   `python .specdev/tools/deploy.py url --env staging` should print the URL.

If the user wants control-framework compliance (ISO 27001/42001, SOC 2, NIST
800-53), point them at `.specdev/compliance/` (installed in step 2): set the
in-scope `frameworks` in `compliance.config.json`, run
`python .specdev/tools/gen_compliance.py --scaffold` to seed
`control-mapping.json`, and mark `compliance.yml` a required check. It's inert
until configured, so leave it alone if compliance isn't in scope.

Then print this post-install checklist:

- **Wire the four `post-dev-qa` gates — they ship RED on purpose.** Lint, unit
  tests, coverage, and SAST exit 1 with an actionable message
  until you replace them with your stack's commands. A stub that `echo`s exits
  0, which would mean a QA gate reporting green while verifying nothing — and
  with automatic prod, that gate is most of what stands between a merge and
  production. The dependency scan is already real: commit lockfiles and pin
  exact versions or it fails. Also replace the build `TODO:`s (deploy/rollback/health are
  already wired to the profile).
- Fill real URLs and any `REPLACE_ME` params in `.specdev/deploy.profile.json`,
  and add the platform-CLI install/auth step noted in `deploy.yml`.
- Branch protection on `main`: require the `post-dev-qa` **`summary`** check +
  PR review. Require the `summary` job, never the matrix legs — leg names are
  dynamic, so branch protection cannot require them and a newly added governed
  unit would arrive as a silently unrequired check.
- Require the **`pr-guard summary`** check on `main`. It runs from the base
  branch, so it starts working on the first PR AFTER the one that installs it.
  Tune the size limits in `.specdev/guardrails.json`.
- Branch protection on `main`: also require review from Code Owners, and do not
  allow administrators to bypass the rules.
- Require the `spec-validate` **`summary`** check on `spec/**` branches.
- If org governance was configured (3c): mark the `org-adr-check` **`summary`**
  job a required status check; if the governance repo is private, add a read-only PAT as the
  `GOVERNANCE_TOKEN` secret (the workflow already reads it).
- Create `staging` and `production` Environments (no required reviewer on
  production — promotion is automatic).
- Secret scanning uses the MIT-licensed gitleaks **binary**, not
  `gitleaks/gitleaks-action` (which needs a paid licence for organizations and
  fails closed before scanning anything). Tune `.gitleaks.toml` for your repo.
- CI handoff (specdev-build): add the `ANTHROPIC_API_KEY` repo/org secret — the
  build fails fast with a clear message if it is missing. Review the
  `--allowedTools` list in `specdev-build.yml` and tighten `Bash` to your
  stack's commands. Merge
  a Spec PR (`spec/**`) to hand a prod build to the runner; push a `poc/**`
  branch for a hands-off poc build. Tune `.specdev/ci.json` (`runner`,
  `max_session_minutes`) — set `runner` to a self-hosted label for long builds.
- Release signing works out of the box on public repositories. On a private one it
  needs GitHub Enterprise Cloud: set the repository variable `SPECDEV_ATTEST` to
  `true`. Otherwise releases deploy unsigned, with a warning.
- Deploying to Azure Container Apps (`containerapps`): follow the keyless setup in
  `.specdev/deploy-platforms.md`. Do not create an Azure client secret.
- Create a `poc` GitHub Environment (isolated from staging/production) and fill
  `environments.poc.url` in `.specdev/deploy.profile.json`; poc builds deploy
  only there and never promote to prod.
- A unit classified `maturity: poc` uses `.specdev/CHARTER.md` as its Gate 1
  artifact instead of `spec.md`, and runs the reduced pipeline its profile
  declares. Check what you get with
  `python .specdev/tools/profile.py show --unit <unit>`.
- Architecture/runtime hosting config: capture values with the `arch-config`
  skill (writes `.specdev/architecture-config.json`); make `arch-config-validate`
  a required status check if you use it.

Finish by summarizing what was installed and what the user must configure.
