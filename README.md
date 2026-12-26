# SpecDev (Claude Code plugin)

A reusable spec-driven delivery pipeline. Pairs **arckit**-style spec +
architecture artifacts with a **superpowers**-style brainstorm → plan → TDD
build, gated by **GitHub PRs**, with **fully-automatic deployment**, **two QA
phases**, and a generated **traceability matrix**.

## Install

### Claude Code CLI (terminal)

```
/plugin marketplace add Loopdev-ai/specdev   # or a local clone path
/plugin install specdev@loopdev-specdev
```

### Claude Code VS Code extension

The extension only lists plugins from marketplaces you have added — it ships
with none of this repo's, so **you must add the marketplace by hand first**.
Until you do, the plugin browser shows *"No marketplaces configured. Add one
above to discover plugins."*

1. Open the Claude Code panel and go to **Plugins** ("Install and manage
   plugins") to open the **Manage Plugins** dialog.
2. In the marketplace field — placeholder *"GitHub repo, URL, or path…"* —
   enter the **repo**, not the marketplace name:

   ```
   Loopdev-ai/specdev
   ```

   Press **Add**. A local clone path works here too.
3. Find `specdev` under **Search plugins…**, install it, and pick a scope:
   - **Install for you** — available in all your projects
   - **Install for this project** — shared with all collaborators
   - **Install locally** — only for you, only in this repo
4. Click **Restart** when the *"Restart Claude to apply plugin changes"* notice
   appears. Plugin commands do not load until you do.

> **The source and the marketplace name differ.** You *add* `Loopdev-ai/specdev`
> (the repo) but the marketplace registers itself as `loopdev-specdev` — which is
> why the CLI installs `specdev@loopdev-specdev`. Entering `loopdev-specdev` as
> the source will not resolve.

Alternatively, run **Claude Code: Install Plugin** from the Command Palette and
enter `specdev@Loopdev-ai/specdev` in the `plugin@marketplace` prompt. If the
marketplace is not yet added it offers **Add Marketplace & Continue**, which
does both steps at once.

Then, inside any repo you want to put on the pipeline:

```
/specdev:init                  # lay down .specdev/ + .github/workflows/
/specdev:new-feature my-thing  # start a spec/ branch + draft spec
/specdev:build FEAT-001        # coordinator build: waves + per-wave QA
```

The `specdev` skill auto-activates when you ask to build/extend through the
gated flow or when a repo contains `.specdev/`.

## What you get

| Component | Provides |
|-----------|----------|
| Skill `specdev` | the end-to-end workflow Claude follows (gates, TDD build, traceability rules) as a **strict coordinator** that offloads heavy work to subagents |
| Command `/specdev:init` | scaffolds the kit into the current repo |
| Command `/specdev:new-feature` | brainstorm + draft a spec on a `spec/` branch |
| Command `/specdev:build` | coordinator build loop: wave dispatch + per-wave QA + traceability |
| Agent `component-builder` | TDD-builds one component in isolation; runs in parallel waves |
| Agent `spec-explorer` | reverse-maps an existing codebase for extensions (read-only) |
| Agent `qa-verifier` | local Gate-2 dry run; returns only actionable failures |
| Agent `adr-checker` | verifies the repo against applicable org ADRs; writes the compliance manifest; gates every PR |
| Agent `spec-reviewer` | pre-PR review of the spec against the user's original request; read-only, fresh every pass |
| Agent `code-reviewer` | pre-PR defect review of the implementation diff — every finding with a `file:line` and a failure scenario |
| Agent `intent-reviewer` | pre-PR check that every REQ is delivered end to end and genuinely asserted, and the original request honoured |
| Skill `arch-config` | capture/edit/delete a product's runtime hosting config (10 categories) as per-environment, reference-only records in `.specdev/architecture-config.json` |
| Skill `adr` | interviews, allocates the id, lints, and conflict-checks an architecture decision record (local or org) — the only supported way to write one |
| `governance/` (this repo) | the org's **architectural repo of record**: tier-scoped org ADRs, classification scheme, generated index |
| Assets `.specdev/` | spec, ADR, component-map, BUILD, traceability templates + Python tools |
| Assets `.specdev/compliance/` | optional control-framework layer (ISO 27001/42001, SOC 2, NIST 800-53) — catalogs, crosswalk, SoA/risk/DPIA templates, `gen_compliance.py` |
| Assets workflows | the GitHub Actions below |

## Context & parallelism

The skill runs the orchestrator as a **strict coordinator**: it holds only the
spec, the component dependency DAG, and a running status — never full source or
test output. All heavy work goes to subagents whose context is discarded, so a
long build doesn't fill the window. Components are built in **dependency waves**
(`components.md` "Depends on" column → DAG), with each wave's independent
components dispatched to parallel `component-builder` agents. **After every wave
a separate `qa-verifier` agent gates it** (tests + coverage + secret scan +
traceability gap check) — QA happens every build step, and stays independent of
the agent that wrote the code. Phase state is checkpointed to the `BUILD.md`
wave ledger, the source of truth.

**Before each PR, a bounded review loop.** `qa-verifier` runs the tests the
builder wrote, so it cannot catch a bug the builder never imagined — which is
what a reviewer like Copilot then finds after the PR is open. So before every
Spec PR (when the unit's profile has `spec_pr`) and every prod Implementation
PR — `poc` has no PR and runs neither — the coordinator runs up to
`max_review_iterations` (default 10) review passes, each with **fresh**
read-only reviewers: `spec-reviewer` for the spec; `code-reviewer` (defects,
each with a `file:line` and a failure scenario) and `intent-reviewer` (every
REQ delivered end to end and genuinely asserted, the Original Request
honoured) for the implementation. Blocking findings go back to
`component-builder`s test-first, QA re-runs, and the next pass starts; the
loop ends on a clean pass or at the cap, where the open findings are listed
in the PR body (or the spec's Open Questions) rather than dropped. Every pass
is recorded in `.specdev/review.json` by `review_ledger.py`, and the loop is
**asserted**: a prod build's terminal state and the Spec PR's `spec-validate`
check both fail if it never ran, stopped early, or reviewed code that has
since changed.

**The loop's plumbing is mechanical, and it is measured.** A `SubagentStop`
hook (`review_hook.py`) checks each reviewer's closing JSON as the reviewer
stops — a report the ledger would refuse goes back to that reviewer — and
saves it for `review_ledger.py record --from-hook`, so no report is retyped.
Reviewers run at `effort: xhigh`, builders and QA at `high`.
`review_ledger.py stats` reports what the loop cost and found (passes per
run, findings by kind, dismissals, re-raises); the build outcome record
carries it, and `specdev-escapes.yml` counts what bot and human reviewers
still find on the open Implementation PR. Those two numbers are how any
change to the loop is judged. `specdev-loop-stats.yml` gathers them weekly
across every feature with `loop_stats.py` — loop numbers from the git
history of every `review.json` (which does not expire), escape counts from
the retained artifacts, carried forward once those expire — and commits the
snapshot (`loop-stats.csv`, `.json`, `README.md`) to the `specdev/stats`
branch, whose history is the trend. Run `python .specdev/tools/loop_stats.py
--ref origin/main` locally for the same table.

**It stops for you less.** Spec questions are asked once, up front (a
`spec-reviewer` in *interrogate mode* over the first draft: at most 5,
ranked, each with a recommended answer you can accept with "yes"; common
defaults such as retention or pagination are never asked, only recorded as
assumptions). The Spec PR carries a complete component map, checked by
`validate_spec.py --components`, so a build never stops for one. In the loop, a
question the reviewer can answer with a defensible default is **assumed and
recorded** under the spec's *Open Questions → Assumed*, for you to confirm at
Spec PR review. Deployment facts are asked once at `/specdev:init`; a build
lists any still missing in its PR body instead of stopping, and the
`preflight` job still blocks the merge on them.

**Driving pattern (this is what makes the above actually happen):** drive
multi-feature builds with **`/specdev:build`** — invoking the command is the
authorization to spawn subagents, so the coordinator dispatches instead of
quietly building inline (which fills context and collapses QA independence).
Work in **short sessions**: because durable state lives in the repo (`spec.md`,
the `BUILD.md` wave ledger, traceability, PRs), a fresh session resumes a build
from the first unfinished wave rather than carrying one marathon thread.

## Pipeline

```
SPEC PR  ──gate1: spec-validate──merge─▶
  feat branch ─ scaffold ─ TDD build ─▶
IMPL PR  ──gate2: post-dev-qa (required checks)──merge─▶
  deploy staging ─▶ post-deploy-qa(staging)        ← promotion gate
      ├─ FAIL ─▶ rollback + incident   (prod never reached)
      └─ PASS ─▶ AUTO-PROMOTE ─▶ deploy prod ─▶ post-deploy-qa(prod)
  ─▶ traceability matrix regenerated, committed beside BUILD.md
```

| Workflow | Trigger | Role |
|----------|---------|------|
| `spec-validate.yml` | PR to `spec/**` | Gate 1 — artifact completeness + REQ IDs + the recorded spec review loop |
| `post-dev-qa.yml` | PR to `main` | Gate 2 — tests, dependency scan, security, coverage, trace gaps |
| `pr-guard.yml` | every PR | guardrails run from the base branch: protected paths, removed or weakened tests, PR size |
| `org-adr-check.yml` | every PR | org-ADR gate — applicable org ADRs verified & hash-current |
| `deploy.yml` | push to `main` | build, tag, sign, staging→QA→auto-prod→QA, rollback |
| `post-deploy-qa.yml` | called by deploy | staging promotion gate + prod verification |
| `traceability.yml` | after deploy | regenerate + commit the matrix |
| `specdev-escapes.yml` | review on a `specdev/impl/**` PR | measurement only — counts bot and human review comments left after the pre-PR loop; never posts or fails |
| `specdev-loop-stats.yml` | weekly + manual | measurement only — aggregates every feature's loop stats and escapes into the `specdev/stats` branch |

### Headless builds (`specdev-build.yml`)

The build can be handed off to CI, where the coordinator runs unattended. Three
properties keep an unattended run honest:

- **The job is not green because the process exited.** It ends by asserting the
  terminal state: `specdev/impl/<unit>/<FEAT-###>` carries commits beyond the
  base branch, `.specdev/PR_BODY.md` is filled in, `BUILD.md` is no longer
  the shipped template, and — in prod — the pre-PR review loop recorded a
  clean final pass over the branch tip (or reached its cap with every open
  finding in the PR body). `deploy-poc` is gated on that assertion, so a build
  that produced nothing cannot trigger a deployment.
- **The build never opens or merges a pull request** — in either mode. It
  pushes a branch and prepares the PR body; a human opens the PR. See *The
  switch this pipeline deliberately does not need* below for why that is the
  safer *and* better-attributed contract.
- **A coordinator that stops early gets another attempt.** Ending a turn ends
  a headless run, and prompt wording alone did not prevent it — a run stopped
  at turn 35 of 200 with five waves untouched, and stopped again after 6 turns
  once the prompt was sharpened. So continuation is mechanical: up to
  `max_build_attempts`, as further steps in the same job, and only while the
  terminal state is unreached, spend across all attempts is under
  `continuation_cap_usd`, the circuit breaker has not tripped, and the
  previous attempt actually committed something. That last condition is what
  makes the loop safe — an attempt that achieved nothing does not buy another.
  The cap is a **start gate**, not a ceiling: it bounds whether the next
  attempt begins, not what it spends, so real exposure is "cap plus one
  attempt".
  Within an attempt, a `Stop` hook (`build_outcome.py stop-hook`) does the
  same thing before the turn ends: while the terminal state is unmet and the
  coordinator keeps committing, it sends the coordinator back to work with
  the exact unmet clause, up to `max_stop_blocks` (default 5) per job. A
  filled-in `## Stopped` section in `BUILD.md` is a deliberate stop and lets
  it go; `max_stop_blocks: 0` turns the hook off.
- **Out of budget brings a person in, with the case for continuing.** When a
  build stops for budget (the breaker's cost, wall-clock or tool-call limit;
  the continuation attempts or cap; the Stop hook's budget) short of its
  terminal state, `assess_budget.py` gathers the facts — progress by
  priority, whether the review loop is converging, spend per attempt, a
  rough cost to finish — and a read-only `budget-assessor` agent, never the
  coordinator that spent the money, recommends `continue`, `must-only` or
  `stop` with an extra budget. All of it lands in `<unit>/.specdev/ASSESSMENT.md`
  on the checkpoint ref and in the run summary, with the exact resume
  command. **A person decides**: resuming is a `workflow_dispatch` with
  `resume_budget_usd` (that job's budget) and `scope` (`all` or
  `must-only`). It continues from the pushed implementation branch.
  `must-only` marks every untested `should`/`could` REQ `Deferred` in the
  spec — visible in the PR diff, listed in the PR body (asserted), and
  reported by `--check-gaps` as deferred rather than as a gap — and never a
  `must`. Doing nothing leaves the build stopped. Denial and failure trips
  are not assessed: more money does not fix a broken run. Turn it off with
  `assess_budget_stops: false`; the assessor's own spend is capped by
  `assessment_budget_usd` (default 1).
- **The checkpoint leaves the runner.** `BUILD.md` and `run.json` are pushed to
  `specdev/checkpoint/<unit>/<FEAT-###>` on success, failure, timeout and
  circuit-break alike; the runner's working tree is destroyed at teardown, so
  the push is what makes a run resumable. With `auto_resume` (default on) a
  re-dispatch restores that ref before the agent starts — which makes the
  re-dispatch a continuation of the **same logical build**, not a new one. It
  restores `BUILD.md` wholesale but takes only `started_at` from the
  checkpoint's `run.json`, so this dispatch's own `feat`/`mode` always win, and
  the terminal-state check's provenance window covers every attempt at the
  feature rather than only the current job. Without that, a build that had
  already opened its Implementation PR could never verify again: the PR only
  gets older, so each re-dispatch would reject it for predating the run.
- **A circuit breaker runs inside the agent loop**, as a hook — a post-run
  check cannot refund a run that has already spent the money. Limits live in
  `ci.json`:

| `ci.json` key | Default | Trips when |
|---|---|---|
| `max_permission_denials` | 15 | **floor:** cumulative *harness refusals* reach it |
| `max_denial_rate` | 0.1 | **rate:** refusals exceed this fraction of tool calls |
| `max_consecutive_tool_failures` | 15 | that many tool calls fail in a row |
| `max_cost_usd` | 10 | accumulated spend reaches the ceiling — **best-effort** |
| `max_wall_minutes` | 240 | the run has been going that long |
| `max_tool_calls` | 3000 | that many tool calls have been made |
| `auto_resume` | `true` | — restores the checkpoint ref on re-dispatch |
| `max_review_iterations` | 10 | — review passes per run before a PR is handed off (≥ 1; `0` does not disable it; not a breaker limit) |

The denial limbs are a **conjunction**: a run trips only when refusals clear
the floor *and* exceed the rate. A bare count is scale-dependent — 16 refusals
in 900 tool calls is scattered noise in a long healthy build, while 20 in 40 is
a run that is clearly broken — and lowering the count worsens the first while
raising it delays the second. The floor doubles as the minimum-sample guard the
rate needs, since 2 refusals in the first 5 calls is 40%.

Only **harness refusals** count toward it — a call that was not allowed to
happen. Ordinary tool failures do not: this pipeline is TDD, so a red test run
is the normal first half of every component and prints `Error:`, `Exception`
and `Traceback`. Those feed `max_consecutive_tool_failures`, which is a streak
that resets on the first success, and which stays an absolute bound (a
percentage of a streak is not a meaningful quantity).

`max_cost_usd` is opportunistic: mid-run cost is read best-effort from the
agent transcript, which often does not expose a cumulative figure until its
terminal record. When it cannot be read the run says so — the outcome record
reports *not measured (ceiling was INACTIVE)* rather than `$0` — and
`max_wall_minutes` / `max_tool_calls` are the bounds that actually hold. Keep
`max_wall_minutes` below `max_session_minutes`, or the job timeout fires first.

**The review loop spends inside these limits.** Up to `max_review_iterations`
passes of reviewers, fixers and QA is real work on top of the build itself,
and none of the ceilings above were raised for it. If long features trip
`max_tool_calls`, `max_wall_minutes` or the `continuation_cap_usd` start
gate, raise those (keeping `max_wall_minutes` under `max_session_minutes`) or
lower `max_review_iterations` for the unit — that is your spend decision, not
the kit's. Reviewers declare `effort: xhigh`, so each pass costs more than it
did; the bet is fewer passes, and `review_ledger.py stats` is how you check.
`reviewer_model` (default `inherit`) can put the reviewers on a different
model from the builders; `/specdev:init` applies it only when your `ci.json`
sets it explicitly. A tripped run is never handed off half-reviewed: the ledger
records the last pass, and the terminal-state assertion fails honestly.

**Upgrade tools, workflows, skill and agents together.** From this release a
prod build's terminal state includes the pre-PR review loop, which only the
vendored `.claude/skills/specdev/` and `.claude/agents/` describe. Updating
`.specdev/tools/` without them makes every prod build fail with "the impl
review loop never ran"; re-run `/specdev:init` and accept all four together.

Defaults are loaded from the shipped `ci.json`, so a key you never set still
resolves. Where a value must be a *deliberate, committed* choice rather than an
inherited default — a pinned budget, a model id, anything auditable —
`run_manifest.py ci --get <key> --require-explicit` fails unless this repo's
own `ci.json` sets it (`ci_explicit()` in Python).

On a trip the agent is stopped, the checkpoint is pushed, and the job exits
with a status distinct from a hard failure — the signal to re-dispatch rather
than debug. Every run uploads a build-outcome record (turns, cost, denial
counts and a histogram of denied tools, terminal state reached vs. required)
to the step summary and as an artifact.

The workflow's `--allowedTools` list has a **required floor** documented inline
above it. It is a session-level permission that subagents inherit, so cutting
it below the union of what `.claude/agents/*.md` declare disables the
delegation model rather than hardening it. Containment comes from the scope
check, the no-self-merge rule, the human PR gate, the circuit breaker and the
egress deny list — not from tool-prefix scarcity.

## Deploy determination (built in)

Deploy, rollback, and health are **determined by a profile, not hard-coded**.
`detect_deploy.py` inspects the repo for platform signatures (fly.toml,
vercel.json, k8s/Helm manifests, serverless.yml, SAM, a `.specdev/deploy/`
script, …) and writes `.specdev/deploy.profile.json`. `deploy.py` reads that
profile and runs the right commands, so the workflows stay generic. **Rollback
is target-aware:** native where the platform supports it (Fly/Vercel/Helm/k8s),
otherwise redeploy the previous git release tag — stateless, no per-repo TODO.
Unknown targets are written as `manual`, which means "no automatic deployment"
— the deploy chain skips with a notice rather than guessing at a platform.

**The platform is a decision, not a default.** Detection is only for *existing*
infra. For a **new** product there's nothing to detect — choose the platform as
an architecture decision (`deploy-platforms.md` + `ADR-deployment-platform.md`),
biased to the simplest fit (the kit never defaults to Kubernetes), then set
`target` + `"locked": true` so detection won't override it. Any platform without
a built-in recipe runs through the **`script`** target
(`.specdev/deploy/deploy.sh`), so you're never tied to a fixed list.

**Destination facts are discovered, verified, or documented — never silent
stubs:**

- **Discover** — `detect_deploy.py` pulls facts offline where possible (k8s
  deployment name/namespace/image from manifests, the Fly app + `*.fly.dev`
  URL) and records each in `provenance` as `discovered`/`declared`/`missing`.
- **Verify** — `deploy.py preflight --env <env>` fails if any required fact or
  env URL is still a placeholder; the `preflight` job in `deploy.yml` gates the
  build, so **a merge cannot deploy with an unresolved spec**. `--probe` adds a
  best-effort live platform check. Passing stamps a `verified` timestamp.
  Fail-closed applies to a **real** target: while `target` is still `manual`
  (a new product, or a repo that never deploys) the whole chain skips with a
  notice instead — pick a platform to turn it on.
- **Document** — anything not auto-discoverable is captured as the build happens
  in `BUILD.md` → *Deployment Facts*, with its source, alongside the profile.

## After `/specdev:init` — required wiring

> The four stack-specific `post-dev-qa` gates (lint, unit tests, coverage,
> SAST) ship **failing**, with a message naming what to replace. The dependency
> scan is real as shipped and needs no wiring. That is
> deliberate: a stub that `echo`s exits 0, so an unwired repo would have a QA
> gate reporting green while verifying nothing.

1. Replace the **build/test** `TODO:`s in `.github/workflows/` (deploy/rollback/
   health are already wired to the profile).
2. Review `.specdev/deploy.profile.json`: set real env URLs, fix any
   `REPLACE_ME` params, and add the platform-CLI install/auth step noted in
   `deploy.yml`. A wrong profile is the one thing that defeats auto-prod safety.
3. Branch-protect `main` (require `post-dev-qa` checks + review); require
   `spec-validate` on `spec/**`.
4. Create `staging` and `production` Environments (no reviewer on production).

## Org ADR governance (architectural repo of record)

This repo doubles as the org's **repo of record** for cross-cutting
architecture decisions. Org ADRs live in
[governance/adr/](governance/adr/) with machine-readable frontmatter —
`applies_to` scopes each decision to repo **classifications** defined in
[governance/classification.json](governance/classification.json). The scheme
is **multi-axis**: seeded axes are `maturity` (`poc < dev < prod`, ordered)
and `audience` (`internal`, `customer`); add axes or values freely. Each repo
declares one value per axis, and `applies_to` entries compose — list entries
are OR, `&` is AND, `dev+` means "that rank and above" — so
`[customer & dev+]` binds customer-facing repos at dev maturity or higher and
leaves an internal POC untouched.
`gen_adr_index.py` compiles them into a single-fetch `index.json` (per-ADR
content hash + the classification scheme), and this repo's own `adr-index.yml`
check keeps the index honest.

Product repos are linked back at `/specdev:init`: `.specdev/org.json` records
the governance repo, ref, and the repo's classification, and a marked
`CLAUDE.md` block makes the link hold in every session. Enforcement is
two-layered and pull-based (the governance repo never reaches into product
repos):

- **Authoring time (automated, subagent):** the `adr-checker` agent fetches
  the index, filters to applicable ADRs, judges each ADR's **Conformance**
  section against the repo, and writes the verification manifest
  `.specdev/adr/org-compliance.json`. The pipeline **holds every PR** — Spec
  and Implementation — until the checker is green; red verdicts loop
  `builder-fix → qa-verifier → re-check` automatically with no human prompt.
  Full ADR bodies stay in the checker's context, never the coordinator's.
- **Review time (deterministic CI):** `org-adr-check.yml` runs
  `check_org_adrs.py`, which re-fetches the index at the pinned ref and fails
  if any applicable ADR lacks a manifest entry, an exclusion lacks
  justification, or an entry's content hash no longer matches (the org ADR
  changed upstream → verification is stale). Determinism comes from hashes,
  not model judgment. Inert until `org.json` is configured.

A repo that cannot conform records a local ADR plus a justified
`superseded-by-local` manifest entry — visible to humans at PR review, never
silent.

## Governance profiles (the poc fast path)

Classification does more than scope org ADRs: each `maturity` value in
[governance/classification.json](governance/classification.json) carries a
**profile** declaring how much of the pipeline runs. A `poc` unit writes a
`CHARTER.md` instead of a REQ-level spec, skips the Spec PR, authors no ADRs,
runs one smoke-mode QA at the end instead of per-wave gates, and never
promotes to prod. A `prod` unit runs everything.

The table lives in the **governance repo** and travels inside `adr/index.json`,
so a product repo cannot grant itself a discount — the dial belongs to the org.
Resolve a unit's profile with:

```
python .specdev/tools/profile.py show --unit <unit>
```

Three properties keep the fast path from becoming an escape hatch:

- **Resolution uses *effective* classification.** A `poc` unit that a `prod`
  unit depends on resolves to the **prod** profile. Moving risky code into a
  spike unit buys nothing.
- **It fails closed.** Unconfigured governance, an unreachable index or an
  unparseable value all resolve to full production governance. Undeclared
  governance is never a discount.
- **The floor is non-overridable.** The scope check, gitleaks, SAST, the
  dependency scan,
  `arch_config.py`'s `secret_ref` rule, poc-scoped org ADRs, one passing smoke
  test, and a filled-in `## Findings` section are applied *after* the table and
  cannot be switched off by it. Credential protection is not ceremony.

**A poc is never promoted in place.** It is reverse-mapped with `spec-explorer`
and rebuilt as a new unit; `org-adr-check` rejects a PR that raises a poc-built
unit's maturity.

## Writing ADRs

`/specdev:adr` (skill: `adr`) authors both kinds of decision record — local
`.specdev/adr/ADR-###.md` and org `governance/adr/ADR-####-<slug>.md` — and is
the only supported way to write one. It interviews for the parts an ADR is
actually for (what you rejected, and what the decision costs you), then runs
`.specdev/tools/adr.py`:

| Command | What it decides |
|---------|-----------------|
| `adr.py next-id` | the next free id, per layer |
| `adr.py lint --file F` | structure: two real options, non-empty consequences, a linked REQ, no placeholder text, no frontmatter/prose drift |
| `adr.py conflicts --file F` | hard errors (duplicate ids, broken supersession chains) plus a **shortlist** of accepted ADRs that overlap this one on scope, REQ, or `applies_to` |

The tool narrows; the skill judges. A real contradiction is resolved by
revising the new ADR, superseding the old one, or narrowing scope — never by
writing it anyway.

Local ADRs written this way carry YAML frontmatter *and* the older prose
`**Status:**` / `**Relates to:**` lines, so `gen_traceability.py` and
`validate_spec.py` keep working unchanged; `lint` fails if the two ever drift
apart.

## Compliance (control frameworks)

An optional layer maps your build to control frameworks — **ISO/IEC 27001 &
42001, SOC 2 Type II, NIST 800-53** — as a second traceability axis:
`CONTROL → evidence (REQ / ADR / test / commit / config / gate)`. It lives
entirely in files under `.specdev/compliance/` (catalogs, a cross-framework
crosswalk, SoA/risk-register/SSP/DPIA/AI-risk templates) plus one tool,
`gen_compliance.py` — nothing in the skill.

Controls earn evidence the same way requirements do: an ADR line
`Satisfies controls: A.8.24, CC6.1`, a commit trailer `Controls: A.8.24`, a REQ
`Controls:` tag, or a test naming the control are all discovered automatically.
`gen_compliance.py --check-gaps` (wired in `compliance.yml`) fails if any
*applicable* control lacks evidence or a documented exclusion; for SOC 2 Type II
it also flags evidence older than the configured freshness window. NIST 800-53
imports the official **OSCAL** catalog rather than bundling 1000+ controls. See
[assets/specdev/compliance/README.md](assets/specdev/compliance/README.md).

## Traceability convention

Spec assigns `REQ-###`; ADRs declare `Relates to: REQ-###`; tests reference
their `REQ-###`; commits end with a `Refs: REQ-###` trailer. `gen_traceability.py`
joins these with PR / release / QA-run data into the matrix, and `--check-gaps`
fails Gate 2 if any requirement has no test. The matrix is **cumulative across
the whole product**: it unions REQs from the active `spec.md`, every archived
`specs/*.md`, and an optional `product-requirements.md` catalog — so archiving a
finished feature never drops it from coverage.

## Monorepos: multiple governed units

By default a repository **is** one governed unit and nothing below applies —
single-root repos need no configuration and are entirely unaffected.

A repo holding several projects at different maturities can instead declare each
as its own **governed unit**: a directory containing a `.specdev/`. A spike and a
production service in the same repo are then classified, gated, and built
independently. This exists because the alternative is unsafe in one direction —
classify such a repo `poc` and its production code silently escapes the org ADRs
that should bind it; classify it `prod` and every spike must clear a production
bar or carry an exception, which teaches teams to route around governance.

Convert an existing repo:

```bash
python .specdev/tools/units.py migrate --unit infrastructure
python .specdev/tools/units.py check
```

That moves the unit-scoped artifacts into `infrastructure/.specdev/`, leaves the
repo-scoped ones (`tools/`, `ci.json`) at the root, and writes
`.specdev/units.json`:

```json
{
  "schema_version": 1,
  "governance_repo": "your-org/governance",
  "ref": "main",
  "path": "governance/adr",
  "units": [
    "demos",
    "infrastructure",
    {"path": "soc-automation", "depends_on": ["infrastructure"]}
  ]
}
```

- **The governance link is repo-wide** and lives only in the registry. Each
  unit's `.specdev/org.json` carries just its `classification`. Redeclaring a
  link key on a unit with a different value is a hard error — two units pinning
  different governance refs is a footgun with no upside.
- **`depends_on` drives effective classification.** A unit is governed at the
  level of the highest-classified unit that depends on it, transitively, because
  anything a production system imports is inside the production blast radius.
  Moving risky code into a `poc` unit that a `prod` unit imports therefore does
  **not** escape governance. The reverse does not escalate: a `poc` demo
  importing a `prod` library stays `poc`.
- **Branches carry the unit:** `spec/<unit>/<name>`, `poc/<unit>/<name>`. A
  segment is read as a unit only when it names a registered unit, so existing
  `spec/<name>` branches keep working. A PR touching files outside its named
  unit fails the scope check.
- **Builds run in parallel across units** and serialise only within one.
- **Per-unit artifacts are never merged.** An SoA carries a scope statement, so
  concatenating two units' SoAs yields a document true of neither; the rolled-up
  index links to each unit's file instead.

Branch-protection and CI notes that matter:

- Mark each gate's **summary** job the required status check, not the matrix
  legs. Leg names are dynamic (`check (infrastructure)`), so branch protection
  cannot require them — a newly added unit would otherwise arrive as a silently
  unrequired check. Each gate names its summary job distinctly, so require them
  by those names:

  | workflow | required check |
  |---|---|
  | `spec-validate.yml` | `spec-validate summary` |
  | `post-dev-qa.yml` | `post-dev-qa summary` |
  | `pr-guard.yml` | `pr-guard summary` |
  | `compliance.yml` | `compliance summary` |
  | `org-adr-check.yml` | `org-adr-check summary` |
  | `arch-config-validate.yml` | `arch-config-validate summary` |

  (They were all called `summary` before, which branch protection matches by
  name — so requiring one required all five ambiguously and there was no way to
  require exactly one.)

- **Apply the rules to administrators too** ("Do not allow bypassing the above
  settings", `enforce_admins: true` in the API). A gate the most privileged
  account can skip is a convention. Also require review from Code Owners, once
  `.github/CODEOWNERS` names real owners.

### Guardrails an agent cannot edit

The other gates run from the pull request's own checkout, and in a single-root
repo the scope check allows every path. Without more, a build could edit
`.specdev/tools/`, raise its own limits in `ci.json` or delete a failing test,
and each check would pass on its own terms.

`pr-guard.yml` closes that. It runs the base branch's copy of `pr_guard.py`
against the base branch's `.specdev/guardrails.json`, and reads the pull request
only as a diff, never executing it. An agent-built PR fails when it

- touches a protected path (workflows, gate scripts, `.claude/`, limits,
  classification, code owners, the guardrails themselves),
- deletes a test file, or leaves one with fewer cases or assertions or more
  skips, or
- exceeds `max_files` or `max_lines`. The defaults, 80 files and 3000 lines
  outside lockfiles and `.specdev/`, are starting points. Tune them.

On a PR that is not agent-built the same findings are warnings, unless
`enforce` is `all`. No label or comment waives a finding, because the build's
own token could add one. When a feature legitimately removes a test, a person
merges a `test_waivers` entry first, in its own PR.

It counts tests by pattern. It cannot tell a meaningful assertion from an empty
one, so the review loop and the human reviewer still matter.

**The first PR that installs it is not guarded**, since the base branch does not
have it yet. Review that one by hand.

### Supply chain

- **Actions are pinned to commits.** A tag such as `@v4` can be moved to
  different code. `.github/dependabot.yml` proposes updates weekly, after a
  seven-day wait, for a person to review. The gitleaks and OSV-Scanner binaries
  are checked against a recorded SHA-256 before they run; Dependabot does not
  track those two, so upgrade them by hand.
- **Dependencies are scanned on every implementation PR.** `dep_scan.py` fails on
  a known vulnerable or malicious package, a manifest without a lockfile, and a
  dependency without an exact version. It sends package names and versions to
  osv.dev. To accept a finding, a person adds it to `.specdev/osv-scanner.toml`
  in its own PR. A lookalike package nobody has reported yet will pass, so
  review new dependencies.
- **Releases are signed and checked.** `deploy-unit.yml` signs what it built,
  with its bill of materials, in a job that runs none of the product's code. The
  staging and production jobs refuse a release whose signature does not match
  this repository, workflow and commit, and they deploy the files or image digest
  they verified. Check one yourself with
  `gh attestation verify release.tgz --repo OWNER/REPO --signer-workflow OWNER/REPO/.github/workflows/deploy-unit.yml`.
- **Azure needs no stored key.** The `containerapps` target signs in with a
  short-lived token tied to one GitHub Environment. Setup is in
  `.specdev/deploy-platforms.md`.

Three limits. Private repositories can sign only on GitHub Enterprise Cloud (set
the repository variable `SPECDEV_ATTEST` to `true`); elsewhere they deploy
unsigned with a warning. Platforms that build from source, such as Fly or
Vercel, give the pipeline no artifact to sign. A rollback redeploys the previous
release tag and does not check its signature again.

**Upgrading from 0.8 or earlier:** take the tools and workflows together. A unit
with unlocked or vulnerable dependencies will start failing Gate 2.

### Two things GitHub will not do for a bot

One rule, two symptoms that look unrelated: **events authored by the default
`GITHUB_TOKEN` do not trigger workflows.** GitHub does this to stop workflows
triggering themselves recursively, and it is silent in both directions — no
error, no skipped-run entry, nothing in the log.

1. **A bot-authored PR does not fire `on: pull_request`,** so it receives
   **none** of the required checks above and cannot merge. This is why the
   build no longer opens its own PR: it pushes
   `specdev/impl/<unit>/<FEAT-###>` and prepares `.specdev/PR_BODY.md`, and
   **you** open the PR. A PR you open fires the events normally.

   If you inherit a bot-authored PR from elsewhere, the safe nudge is a human
   action on it: `gh pr close <n> && gh pr reopen <n>`, or push an empty
   commit. Both re-fire the events under a human identity.

2. **A workflow cannot re-dispatch itself.** A `gh workflow run` call from
   inside the workflow it targets is a no-op: it reports success and creates
   nothing. This is why `specdev-build`'s bounded continuation is additional
   *steps in the same job* rather than a fresh run.

**Do not "fix" either one with a PAT or a GitHub App token.** That is a second
identity: the PR is then authored by someone who is not the workflow, so the
human approval the merge gate depends on stops being a non-self-approval. You
would trade a visible inconvenience for the quiet removal of the property the
gate exists to provide.

### The switch this pipeline deliberately does not need

*Allow GitHub Actions to create and approve pull requests* is a **single**
setting governing both verbs. Any design where the build opens its own PR
forces you to enable it — and then Actions can approve pull requests, which
GitHub's own documentation describes as enabling an unreviewed and potentially
malicious PR that bypasses branch protections. Leaving it off, meanwhile, made
the old terminal state unreachable: a completed build with nowhere to put its
result.

SpecDev's terminal state is a **pushed branch plus a prepared PR body**, which
needs only `contents: write`. Leave the switch off, in both modes — `poc`
deploys from the branch rather than merging. The build is additionally denied
`gh pr create`, `gh pr review` and `gh pr merge`: with `pull-requests: write`
in scope a session that can run `gh` could otherwise approve a *human's* open
PR, and a PR awaiting review is usually exactly what is open.


- `org-adr-check` and the nightly `specdev-sweep` are **never** filtered by
  changed paths. The ADR staleness check is driven by the upstream index, not
  the local diff: an org ADR can change with no local commit at all. Filtering
  them would leave a quiet repo looking green while its verifications rot.

Registry validation runs in every gate's `discover` job; run it locally with
`python .specdev/tools/units.py check`. Both drift directions fail — a
`.specdev/` that is not registered, and a registered unit with no `.specdev/`.

## Layout

```
.claude-plugin/
  plugin.json            plugin manifest
  marketplace.json       so it installs via /plugin
commands/
  init.md                /specdev:init
  new-feature.md         /specdev:new-feature
  build.md               /specdev:build (wave dispatch + per-wave QA)
agents/
  component-builder.md   parallel TDD component builds
  spec-explorer.md       read-only reverse-map for extensions
  qa-verifier.md         local Gate-2 dry run
  adr-checker.md         org-ADR verification; gates every PR
  spec-reviewer.md       pre-PR spec review against the original request
  code-reviewer.md       pre-PR defect review of the implementation diff
  intent-reviewer.md     pre-PR check: every REQ delivered and asserted
  budget-assessor.md     after a budget stop: continue / must-only / stop, for a person
hooks/
  hooks.json             SubagentStop -> review_hook.py for interactive sessions (CI wires its own)
skills/
  specdev/SKILL.md       the workflow driver (strict coordinator)
  arch-config/SKILL.md   runtime hosting config capture/edit/delete
governance/
  classification.json    multi-axis classification scheme (maturity, audience; extensible)
  adr/                   org ADRs (repo of record) + generated index.json/INDEX.md
  tools/gen_adr_index.py index compiler + frontmatter validator
.github/workflows/
  adr-index.yml          this repo's gate: valid frontmatter, fresh index
assets/
  specdev/               → copied to .specdev/ in target repos (incl. org.json, architecture-config.json seed, tools/arch_config.py)
    tools/units.py       governed-unit registry: the only module that knows a repo can hold >1 unit
    tools/review_ledger.py pre-PR review loop ledger; asserted by verify + spec-validate; `stats`
    tools/review_hook.py SubagentStop hook: validates + saves each reviewer's report
    tools/loop_stats.py  review-loop stats across every feature, from git history + escapes
    tools/assess_budget.py budget stops: facts, the assessor's verdict, ASSESSMENT.md, must-only deferral
  workflows/             → copied to .github/workflows/ in target repos
    deploy-unit.yml      reusable staging→QA→prod chain for ONE unit; deploy.yml matrixes it
    specdev-sweep.yml    nightly unfiltered all-unit ADR-staleness sweep
```
