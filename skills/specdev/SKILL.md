---
name: specdev
description: Spec-driven delivery workflow with GitHub PR gates, automatic deployment, two-phase QA, and a traceability matrix. Use when the user wants to build a new product/feature OR extend an existing one through a gated, auditable pipeline (spec → architecture → TDD build → PR gates → auto-deploy → post-deploy QA → traceability). Trigger on "specdev", "spec-driven", "build with gates", "AI-SDLC", or when a repo contains a .specdev/ directory.
---

# SpecDev — spec-driven delivery pipeline

Drive a feature from idea to verified production through enforced gates. arckit
owns the upstream artifacts (spec + architecture); a superpowers-style
brainstorm → plan → TDD build owns the downstream. GitHub PRs are the gates;
deployment, QA, and traceability are automatic.

## Prerequisites

- The repo must contain `.specdev/` and `.github/workflows/`. If it does not,
  run `/specdev:init` first (copies them from this plugin's assets).
- One feature = one `FEAT-###` = a Spec PR then an Implementation PR.

## Establish the governed unit FIRST

Run `python .specdev/tools/units.py list`.

- **One line, `.`** — a single-unit repo. Every `.specdev/…` path below is
  literal and nothing else in this section applies.
- **Several lines** — a monorepo of governed units. Pick the unit this feature
  belongs to and treat **every `.specdev/<artifact>` path below as
  `<unit>/.specdev/<artifact>`**: spec, components, ADRs, run.json, BUILD.md,
  compliance, traceability. The **tools stay at the repo root**
  (`.specdev/tools/`) regardless — pass `--root <unit>` to each one, and give
  the unit root to the `adr-checker` subagent.

  Branches carry the unit: `spec/<unit>/<name>` and `poc/<unit>/<name>`.

  **Do not modify files outside your unit.** A scope check fails the build if
  you do. Shared, unit-less files (top-level docs, CI config) are permitted but
  should be touched only when the feature genuinely requires it.

  A unit's **effective** classification can exceed what its `org.json` declares:
  if a higher-classified unit depends on yours, yours is governed at that higher
  level. `check_org_adrs.py` prints the escalation and the dependent that caused
  it. Judge against the effective value.

## Then resolve the governance profile

Run `python .specdev/tools/profile.py show --unit <unit>` (omit `--unit` for a
single-root repo). It prints the unit's resolved profile — how much of the
pipeline actually runs. Hold it alongside the spec and the component DAG, and
record it in `BUILD.md`.

The profile is resolved from the unit's **effective** classification, so a
`poc` unit that a `prod` unit depends on resolves to the `prod` profile. You do
not get to infer it from the branch name or from `org.json` — run the tool.

| Key | When false / `charter` |
|---|---|
| `spec_bar` | `charter` → write `.specdev/CHARTER.md`, not `spec.md`; no `REQ-###` IDs |
| `spec_pr` | skip the Spec PR entirely; the charter commits onto the `poc/**` branch |
| `adrs` | do not invoke the `adr` skill; author no ADRs |
| `per_wave_qa` | no `qa-verifier` between waves — one smoke-mode run at the end |
| `coverage_gate` | no coverage threshold |
| `traceability` | no matrix, no `--check-gaps`, no `Refs: REQ-###` trailers |
| `compliance` | no control-framework evidence |
| `prod_promotion` | `deploy-poc` only; never staging→prod |

**The floor is not negotiable and is not in the table.** Whatever the profile
says, these always apply: the unit scope check, the gitleaks secret scan, SAST, the
dependency scan,
`arch_config.py validate`'s `secret_ref` rule, org ADRs that target `poc`, at
least one passing smoke test, and a filled-in `## Findings` section in
`BUILD.md` before a poc build is finished. Credential protection and
containment are not ceremony.

**Pass the profile to every subagent you dispatch.** `component-builder` needs
`spec_bar` to know whether to write REQ-driven tests or a smoke test;
`qa-verifier` needs `per_wave_qa` to know whether it is in smoke mode, and
`coverage_gate`/`traceability` to know which per-wave checks to skip within it.

**A poc is never promoted in place.** When a spike proves out, reverse-map it
with the `spec-explorer` agent and rebuild it as a new `dev`/`prod` unit
through the full pipeline. `org-adr-check` rejects a PR that raises a
poc-built unit's maturity.

## The pipeline (do these in order)

1. **Detect mode.** New product → spec from scratch. Extending an existing one →
   dispatch the **`spec-explorer`** agent to reverse-map the touched code; take
   its returned component map into `.specdev/components.md` (each marked
   `new`/`modified`/`untouched`) and write the spec as a *diff* (fill
   **Current behavior** per requirement). Do not read the codebase survey into
   this thread yourself — that is the explorer's job to summarize.
2. **Brainstorm.** Socratic Q&A to pin users, problem, scope, out-of-scope.
   Don't write the spec until the problem is unambiguous. Record the user's
   request **verbatim** — it becomes the spec's `## Original Request`, the
   one thing the reviewers judge intent against. Never paraphrase it.
   Once a first draft exists, dispatch one `spec-reviewer` in **interrogate
   mode**: at most 5 ranked questions, each with a recommended answer. Put
   them to the user in one batch, while they are still in the conversation
   ("yes" accepts every recommendation) — so the review loop that follows
   rarely has to stop for them.
3. **Spec (Gate 1 artifact).** **(`spec_bar: charter` → write `.specdev/CHARTER.md` instead; skip the rest of this step.)**
   Fill `.specdev/spec.md`: assign `FEAT-###`, one
   `REQ-###` per requirement, each with a testable **Acceptance** line, and a
   concrete **Out of Scope**. Fill `.specdev/components.md` too — every REQ
   owned, a **Contract / Interface** on each owning component, dependencies
   named or marked `(external)`, no cycles: `validate_spec.py --components`
   checks it, and `spec-validate.yml` runs that check on the Spec PR. Use
   `/specdev:new-feature` to start this on a `spec/<feature>` branch.
4. **Architecture.** **(`adrs: false` → skip; still dispatch `adr-checker`, which is floor.)**
   Record every decision by invoking the **`adr`** skill —
   it runs the decision interview, allocates the id, lints the result, and
   proves the ADR does not conflict with an already-accepted one. **Do not
   hand-write a file into `.specdev/adr/`**: a hand-written ADR skips the
   conflict check, which is the whole point of the artifact. Skip the step
   entirely only if the change fits existing architecture.
   **The deployment platform is one of these decisions, not a detection result:**
   - *New product:* there is nothing to detect. Choose the platform using
     `.specdev/deploy-platforms.md` — bias to the simplest option that meets the
     spec's real needs (do not default to Kubernetes). Record it via the
     **`adr`** skill (scope tag `deployment`), then set
     `deploy.profile.json` `target` + `params` and `"locked": true` so
     detection won't override the decision.
     Scaffold whatever platform config the choice needs (Dockerfile, fly.toml,
     manifests, …) so build/deploy have inputs.
   - *Existing product:* `detect_deploy.py` reads the current target; only write
     a platform ADR if you're deliberately migrating.
   - Any platform without a built-in recipe uses the `script` target
     (`.specdev/deploy/deploy.sh`) — the kit is never tied to a fixed list.

   **Org governance check (if `.specdev/org.json` is configured):** dispatch
   the **`adr-checker`** agent now — org ADRs from the architectural repo of
   record that apply to this repo's classification constrain these decisions.
   Resolve a conflict by changing the design, or by a *justified* deviation: a
   local ADR documenting it plus a `superseded-by-local` manifest entry. Never
   proceed silently past a violation, and never read org ADR bodies into this
   thread — that is the checker's job.
5. **Open the Spec PR.** **(`spec_pr: false` → skip this step entirely.)**
   Before opening it, run the **Pre-PR review loop** (below) in the spec
   phase — a fresh `spec-reviewer` every pass until a pass is clean or
   `max_review_iterations` is reached — and then the **`adr-checker`** agent
   must be green (when org governance is configured) — a spec that
   contradicts an applicable org ADR is fixed *before* review, not during.
   If `adr-checker` — or anything else — changes the spec after the last
   review pass, run another spec pass (`review_ledger.py --root <unit> new-run
   --phase spec` first if the run is at its cap): `check --phase spec` fails on
   any spec edit the last pass did not see.
   Commit `.specdev/review.json` with the spec. Then `spec-validate.yml` runs
   `validate_spec.py` and `review_ledger.py check --phase spec`, and
   `org-adr-check.yml` runs `check_org_adrs.py`, as required checks. Get them
   green, get human approval, merge. This locks the contract — do not
   renumber REQs afterward.
6. **Build on `feat/<feature>`** off the merged spec — run **`/specdev:build`**,
   which drives the loop below. You act as a coordinator, not a builder (see
   *Context discipline* and *Parallel dispatch protocol*):
   - Scaffold to match `components.md`; log files in `.specdev/BUILD.md`.
     If `validate_spec.py --components` fails at build start (a spec merged
     before that check existed), propose the components yourself and record
     it — never stop to ask.
   - **MANDATORY: you MUST NOT write component code in the main thread.** Every
     component is built by a **`component-builder`** subagent. The coordinator
     holds only the spec, the component DAG, and returned summaries. Building
     inline is a process violation — it both fills the context window and
     collapses QA independence.
   - Build in dependency waves (parallel within a wave). You hand each builder
     its component row + spec section + acceptance criteria; it enforces TDD and
     `Refs: REQ-###` trailers and returns a summary you record in `BUILD.md`.
   - **Per-wave QA gate (MANDATORY): after EACH wave, dispatch the
     `qa-verifier` agent — do not proceed until it returns green.** **(`per_wave_qa: false` → one smoke-mode `qa-verifier` at the end instead.)**
     QA happens
     every wave, not only before the PR. A red wave goes back to a builder.
   - **Per-wave traceability gate: after each wave, the qa-verifier's
     `gen_traceability.py --check-gaps` must pass** — every `REQ-###` built that
     wave has a linked test before the next wave starts. **(`traceability: false` → skip.)**
   - **Starting a build authorizes subagent dispatch.** This workflow spawns
     subagents by design; the harness default ("don't spawn unless asked") does
     not apply once the user has invoked the SpecDev build — dispatch them.
7. **Open the Implementation PR (Gate 2) — only after the review loop and the
   org-ADR loop are green.** First run the **Pre-PR review loop** (below) in
   the impl phase: fresh `code-reviewer` + `intent-reviewer` every pass,
   test-first fixes by `component-builder`s, `qa-verifier` green, commit —
   until a pass is clean or `max_review_iterations` is reached. Then, with
   org governance configured, run this fully automatic loop (no user prompts
   between iterations): dispatch **`adr-checker`** → on red, dispatch a
   `component-builder` to fix each named violation (or amend the local ADRs
   for a justified deviation — via the **`adr`** skill, so the deviation ADR
   is linted and conflict-checked like any other) → re-run `qa-verifier` →
   re-run `adr-checker` — repeat until green. If that loop changed any code,
   run one more review pass: `review_ledger.py check` fails on code the last
   pass never saw. **Do not open the PR while the checker reports violations
   or `review_ledger.py check --phase impl` fails.** Then `post-dev-qa.yml`
   runs tests, security scan, coverage, and `gen_traceability.py
   --check-gaps` (fails if any REQ has no test), and `org-adr-check.yml`
   deterministically re-proves the manifest against the org index. These are
   required status checks. Get review + green, merge.
8. **Merge is the deploy trigger.** `deploy.yml` builds, tags an immutable
   release, deploys staging, then runs `post-deploy-qa.yml` against staging.
   **Staging QA is the promotion gate** (prod is fully automatic, no human
   gate): pass → auto-promote to prod → prod QA; fail → rollback + incident.
   Deploy/rollback/health are **determined by the profile**, not hard-coded:
   `detect_deploy.py` writes `.specdev/deploy.profile.json`, and `deploy.py`
   executes it. Rollback is target-aware (native where supported, else redeploy
   the previous git release tag).

   **Resolve & verify deployment facts (do this during the build, not at the
   end):** run `detect_deploy.py` — it discovers what it can offline (e.g. k8s
   deployment name/namespace/image from manifests, the Fly app + URL) and marks
   the rest `missing`. These are per-repo facts: `/specdev:init` asks for them
   once. During a build, discover what you can (platform CLI) and record it in
   the profile and in `BUILD.md` → *Deployment Facts*; **do not stop the build
   to ask** for the rest — list each still-`missing`/`REPLACE_ME` fact under
   `PR_BODY.md` → *Deployment facts unresolved*. Then run `deploy.py preflight
   --env staging` and `--env production`. The `preflight` job in `deploy.yml`
   still blocks the merge on anything unresolved, so nothing deploys on a
   guess; the human resolves it at PR review, a stop that happens anyway.
9. **Traceability is automatic.** **(`traceability: false` → skip.)**
   `traceability.yml` regenerates the matrix and
   commits it beside `BUILD.md`. Never hand-edit `.specdev/traceability.md`.

## Context discipline (strict coordinator)

You are a coordinator, not a builder. Keep this thread small so a long feature
never fills the context window:

- **Hold only:** the spec, the component DAG from `components.md`, and a running
  status. Never hold full source files, full test output, or full code surveys.
- **Offload all heavy work to subagents** whose context is discarded — reverse-
  mapping (`spec-explorer`), component builds (`component-builder`), QA
  (`qa-verifier`), org-ADR verification (`adr-checker`), pre-PR review
  (`spec-reviewer`, `code-reviewer`, `intent-reviewer`). Only their short
  summaries and finding JSON return to you.
- **Checkpoint to disk after every phase.** Write decisions, the build log, and
  open items into `.specdev/BUILD.md` so the conversation can be safely
  summarized/compacted without losing the thread. Treat `BUILD.md` as the
  source of truth, not your context. In CI, `specdev-build.yml` pushes that
  file to `specdev/checkpoint/<unit>/<FEAT-###>` whatever the run's outcome —
  so a checkpoint you actually wrote survives a crash, a timeout and a
  circuit-break, and a re-dispatch resumes from it.
- **Read narrowly.** When you must look at a file, read the relevant section,
  not the whole file. If you need broad answers across many files, send an
  explorer subagent and keep its conclusion only.

## Parallel dispatch protocol

Turn `components.md` into a build schedule:

1. Read the **Depends on** column as a dependency DAG.
2. **Wave** = all components whose dependencies are already built. Launch the
   whole wave at once: multiple `component-builder` agents in a single message
   (independent calls run in parallel).
3. Wait for the wave, record each summary in `BUILD.md`, then **dispatch
   `qa-verifier` over the wave's integrated result and require green** before
   forming the next wave from newly-unblocked components. Repeat until done.
4. Each builder gets a minimal contract — its component row, its `REQ-###`
   sections, its acceptance tests — and nothing about sibling components.
5. If a builder reports a cross-component conflict, resolve the contract in
   `components.md` before launching the dependent wave.
6. A wave is **not done** until `qa-verifier` is green and `--check-gaps` passes
   for the REQs built in it. A red verdict goes back to a `component-builder`;
   never start the next wave on red. Run `qa-verifier` once more over the final
   integrated result as the pre-PR dry run.
7. **Commit the wave before forming the next one.** The moment a wave goes
   green, write its ledger row to `BUILD.md` and `git commit` — the wave, not
   the phase, is the unit of durability. A run killed mid-feature then resumes
   at the last GREEN wave rather than at the last phase boundary, and the
   commit is what the CI checkpoint push has to work with. Commit even when
   the feature is nowhere near done: an unfinished build that resumes is worth
   more than a tidy history.

Sequential or trivial single-component work can skip waves, but still goes
through `component-builder` so its detail stays out of this thread.

## Pre-PR review loop (both PRs)

Nothing else reads a PR for correctness or intent before a human does:
`qa-verifier` runs the tests the builder itself wrote, so a bug the builder
never imagined passes green, and `validate_spec.py` checks a spec's shape, not
whether it says what the user asked for. This loop is that reading. It runs
before **every** Spec PR and Implementation PR, it is recorded by
`review_ledger.py`, and it is **asserted** — `build_outcome.py verify` fails a
prod build without it and `spec-validate.yml` fails a Spec PR without it — so
skipping it is a failed build, not a shortcut.

- **When:** the spec phase when the profile's `spec_pr` is true; the impl
  phase in `prod` mode. `poc` has no PR and runs neither.
- **Cap:** `max_review_iterations` passes per run (`ci.json`, default 10).
- **Resume point:** `python .specdev/tools/review_ledger.py --root <unit>
  status --phase <spec|impl>` — the next pass, the open findings, and the
  dismissed list. Never restart at pass 1.

Running `/specdev:new-feature` or `/specdev:build` authorizes dispatching these
reviewers — the harness default ("don't spawn unless asked") does not apply.
Never review inline: the ledger only sees JSON, so it cannot tell.

Each pass:

1. **Dispatch fresh reviewers, in one message.** Impl: commit the fixes first,
   then capture `git rev-parse HEAD` — the commit the reviewers will see. New `Agent` calls
   every pass — never a continuation of an earlier pass's reviewer, whose blind
   spots are exactly what the next pass is for.
   - spec phase: one **`spec-reviewer`**;
   - impl phase: **`code-reviewer`** and **`intent-reviewer`** in parallel,
     with the base branch.
   Give each the unit root and the **dismissed list** from `status`, labelled
   "already adjudicated — do not re-raise without new evidence". Never give a
   reviewer the builders' summaries.
2. **Record the pass.** A `SubagentStop` hook (`review_hook.py`) checks each
   reviewer's closing JSON block as the reviewer stops — a report the ledger
   would refuse is sent back to that reviewer to fix — and saves the valid
   ones. Run `review_ledger.py --root <unit> record --phase <p> --from-hook`
   once per pass: it records exactly one saved report per reviewer of the
   phase and refuses if one is missing (re-dispatch that reviewer). Never
   retype a report. Without the hook (an older install),
   save each block verbatim to a file outside the repo and pass
   `--findings-json <file>` per reviewer instead. The tool assigns
   the finding ids and stamps what was reviewed — never count or number
   findings yourself. Impl: if `record` reports uncommitted changes, they are the reviewers' side
   effects — discard them (`git checkout -- <paths>`), never commit them. Pass the
   captured sha as `--reviewed <sha>`; it refuses if code changed since
   dispatch.
3. **Stop** when `status` says `clean` or `cap-reached`. `stale` means the
   reviewed state changed since the last pass — make sure every finding `status` still lists as
   OPEN is fixed or dismissed, then run the next pass;
   `stale-at-cap` means it changed and the run is spent — run
   `review_ledger.py --root <unit> new-run --phase <p>` first. At the cap do **not**
   fix the last pass's findings — that would ship code no reviewer saw —
   hand them off (below).
4. **Fix every open blocking finding, then go to 1.**
   - Impl: dispatch `component-builder`s in review-fix mode — one per
     affected component, in parallel when their files are disjoint — with the
     findings (id, where, scenario) as the contract. Each reproduces its
     finding with a failing test before fixing it. A `not-reproducible`
     comes back with evidence → `review_ledger.py --root <unit> dismiss
     --phase impl --id <id> --reason "<evidence>"`. You may also dismiss a
     finding that contradicts the spec or an accepted ADR, citing the
     section. Then `qa-verifier` green, then commit.
   - Spec: revise the spec yourself and re-run `validate_spec.py --strict`.
     **Assume and record** every `needs_human` finding that carries a
     `default` (or is `minor`): apply the default to the spec, dismiss the
     finding with reason `assumed: <the reading>`, and list it under
     `**Assumed:**` in `## Open Questions` — the user reviews those at the
     Spec PR, a stop that happens anyway. Only blocking `needs_human`
     findings with no `default` are asked, batched into **one** question per
     pass. A deferral is dismissed ("deferred by the user") and listed in
     `## Open Questions`.
   Ask the user nothing else between passes — the loop is automatic.

**Hand-off at the cap.** Impl: paste `review_ledger.py --root <unit> render
--phase impl` over `PR_BODY.md`'s `## Review loop` and `## Unresolved review
findings` sections (do this on a clean exit too — it records the passes).
Spec: list every open finding id under the spec's `## Open Questions`. Then
tell the user plainly that the PR carries unresolved findings.

**Before announcing either PR ready,** commit `.specdev/review.json` and run
`review_ledger.py --root <unit> check --phase <p>`. It fails when the loop
never ran, when the code (or the spec) changed after the last pass, when the
loop stopped short of the cap with findings open, or when a capped run's open
findings were not handed off. If something changed after the last pass — the
org-ADR loop touched code, or a human edited the spec on an open PR — run
another pass; if the run is already at its cap,
`review_ledger.py --root <unit> new-run --phase <p>` starts a fresh one, and refuses unless the reviewed state really changed.

## Terminal state (when a build is actually over)

A build ends at a **terminal state**, not when you feel finished. CI asserts it
after your turn with `build_outcome.py verify`, in these words:

- the **implementation branch** `specdev/impl/<unit>/<FEAT-###>` carries commits
  beyond the base branch (the workflow pushes it — you must *commit*);
- a **prepared PR body** at `<unit>/.specdev/PR_BODY.md`, filled in;
- a **real checkpoint** at `<unit>/.specdev/BUILD.md`;
- in `prod`, a **review ledger** at `<unit>/.specdev/review.json` whose last
  pass is clean over the branch tip — or at `max_review_iterations` with every
  open finding listed in `PR_BODY.md`.

**The build never opens or merges a PR, in either mode.** A human opens it from
that branch: the build would otherwise need *Allow GitHub Actions to create and
approve pull requests*, a single switch that also lets Actions approve its way
past review, and a bot-authored PR gets none of the required checks in any
case. `poc` deploys from the branch directly rather than merging.

In CI a `Stop` hook (`build_outcome.py stop-hook`) checks this when you end
your turn and sends you back to work while it is unmet and you are still
committing progress — up to `max_stop_blocks` times (`ci.json`).

Ending a turn short of that is a failed build, not a partial success —
including ending cleanly, mid-wave, well inside the turn budget, with later
waves untouched. If a wave's QA is still in flight, the build is not over.

**If you cannot reach it** — blocked builder, denied tool, tripped breaker, a
contract only a human can settle — stop deliberately: write what is done, what
is outstanding and what blocked you into `BUILD.md` — what blocked you under
its `## Stopped` section, which is also what lets the CI Stop hook release
you — commit it, and say so.
Never end a turn short of the terminal state without that record. The CI
checkpoint push makes stopping cheap, which is what makes stopping acceptable —
but it can only push what you committed.

**Running out of budget brings a person in, with the case.** When a CI build
stops for budget — the breaker's cost, wall-clock or tool-call limit, the
continuation attempts or cap used up, the Stop hook's budget spent — short of
the terminal state, `assess_budget.py` gathers the facts and a read-only
**`budget-assessor`** (never you: the agent that spent the budget does not
argue for more) recommends `continue`, `must-only` or `stop`. The facts, the
recommendation and the exact resume command go to `<unit>/.specdev/ASSESSMENT.md`
on the checkpoint ref and to the run summary. **A person decides**; nothing
resumes on its own.

**When you are that resume** (the prompt says so, and `ASSESSMENT.md` is in
the tree): you start from the pushed implementation branch with the budget
the person approved. With scope `must-only`, every `should`/`could` REQ with
no linked test is already marked `- **Deferred:** <reason>` in `spec.md` —
do not build those; list each under `PR_BODY.md` → `## Deferred
requirements` (`build_outcome.py verify` asserts it). Never mark a REQ
deferred yourself, and never a `must` REQ: deferral is the person's decision,
and only `assess_budget.py defer-unbuilt` writes it.

## Guardrails

- Never start the build before the Spec PR is merged.
- Never weaken `post-dev-qa.yml` or staging QA — with automatic prod they are
  the only thing between a merge and production.
- Keep `FEAT-###` / `REQ-###` IDs stable for the life of the feature; the whole
  matrix is keyed on them.
- Never open a Spec or Implementation PR while `adr-checker` reports org-ADR
  violations. The fix loop (builder → QA → re-check) runs automatically; the
  PR itself is the only human gate. Never hand-edit
  `.specdev/adr/org-compliance.json` — only the checker writes it, and the
  `org-adr-check` CI gate will catch a forged or stale entry by content hash.
- Never announce a Spec or Implementation PR ready while `review_ledger.py
  check` fails, and never hand-edit `.specdev/review.json` — only the tool
  writes it. Reviewers never fix; builders never review their own work.
- Rollback is built in (profile-driven), but confirm `.specdev/deploy.profile.json`
  is correct — a wrong target or placeholder URL is the one thing that defeats
  auto-prod safety. Run `detect_deploy.py` and review it during `/specdev:init`.

## Helper commands

- `/specdev:init` — install the kit into the current repo.
- `/specdev:new-feature <name>` — start a `spec/<name>` branch + draft spec.
- `/specdev:build <FEAT-###>` — coordinator build loop: dependency-wave
  `component-builder` dispatch + per-wave `qa-verifier` + per-wave traceability.

## Tools (run locally to preview gate results)

```
python .specdev/tools/validate_spec.py --strict      # Gate 1 check
python .specdev/tools/profile.py show --unit <unit>  # resolve the unit's governance profile
python .specdev/tools/gen_traceability.py            # write the matrix
python .specdev/tools/gen_traceability.py --check-gaps  # Gate 2 test-coverage check
python .specdev/tools/check_org_adrs.py              # org-ADR gate (inert until org.json is configured)
python .specdev/tools/adr.py lint                    # ADR quality gate (mode auto-detected)
python .specdev/tools/adr.py conflicts --file <path> --json  # structural + shortlist check for one ADR
python .specdev/tools/review_ledger.py status --phase impl   # pre-PR review loop: next pass, open + dismissed findings
python .specdev/tools/review_ledger.py check --phase impl    # the review-loop gate (spec: --phase spec)
python .specdev/tools/review_ledger.py stats                 # what the loop cost and found, per phase
python .specdev/tools/assess_budget.py --root <u> facts --feat F  # after a budget stop: the facts a person decides from
python .specdev/tools/loop_stats.py --ref origin/main        # the same across every feature, from git history
```

In a monorepo add `--root <unit>` to each (the tools stay at the repo root;
**`profile.py` is the one exception** — it resolves against the repo-level
registry to honour effective classification, so give it `--unit <u>` instead
of `--root <u>`; `--root` into a unit directory has no registry to resolve
against), and:

```
python .specdev/tools/units.py list                  # the repo's governed units
python .specdev/tools/units.py check                 # registry drift + validation
python .specdev/tools/profile.py show --unit <u>     # one unit's resolved profile
python .specdev/tools/check_org_adrs.py --unit <u>   # one unit's org-ADR gate
python .specdev/tools/adr.py lint --unit <u>         # one unit's ADR quality gate
python .specdev/tools/units.py migrate --unit <path> # single-root -> multi-unit
python .specdev/tools/review_ledger.py --root <u> check --phase impl  # one unit's review-loop gate
```
