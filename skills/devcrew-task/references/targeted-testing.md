# Targeted Testing & Resource Policy

Mandatory for every DevCrew agent, coordinator, fallback and resumed task.
Apply only within existing role permissions. DIRECT handles the same duties
inline. A read-only or no-test role gains no permission to run checks.

## Discover project commands

Read applicable instructions, manifests, scripts, Makefiles, dependency locks,
tool configuration and CI definitions. Follow nested commands and defaults
without executing them during discovery. Identify command definitions, selectors,
affected consumers, worker settings, hidden inputs and mandatory gates. No
language adapter or project configuration change is required. Recheck stale
facts and record paths in the existing plan. Never infer a script's behavior
from its name.

## Select and review checks

- Planner: before accepting a new, reused or revised plan, trace changed behavior,
  callers, shared contracts, failure paths and affected dependencies. Map each
  risk and acceptance criterion to relevant unit, integration and regression
  selectors, expected outcomes and exact project commands. Explain exclusions
  and gaps. Separate mandatory local gates from CI jobs. Record scope, reasons,
  worker budget and checks in existing verification fields. The coordinator
  returns incomplete plans for correction before dispatch.
- Executor and test runner: verify actual scope against the plan. Run only the
  selected checks for changed functionality and its dependencies. Check what
  selectors, wrappers, setup and nested scripts really execute, including test
  counts. For LOCAL_FIX rerun only failed and related tests, including a focused
  regression for the finding. If impact is uncertain, expand targeted checks
  with a technical reason. Replan material
  changes before execution.
- Reviewer: independently compare the diff and dependency paths with the
  coverage rationale, exclusions, assertions, logs and observed outcomes.
  Identify missed risks, unjustified runs and missing evidence. Require targeted
  evidence for material gaps before PASS. Report commands, results, errors,
  unverified scope and CI status honestly.

## Full regression and evidence

Use the target project's existing CI for full regression under its own rules.
Report missing or incomplete CI and the resulting coverage gap. Distinguish
CI availability (absent, incomplete, configured or unknown) from a run
(NOT_RUN, PENDING, FAILED, UNAVAILABLE or PASSED). Report PASSED only with
a verified run reference, matching commit SHA and successful full regression
jobs. A pipeline definition, queued run or green lint job is insufficient. Never create or
change CI or project configuration to implement this policy.

Run planned checks and necessary retries autonomously without asking the user
to approve commands. This includes full local runs, implicit discovery and
tools with unknown parallelism. Record the technical justification for broader
coverage. Prefer focused checks when sufficient. Keep the existing sandbox,
role permissions and safeguards for destructive or external effects.

Never weaken acceptance, hide failures or bypass mandatory checks. Freeze only
justified local commands in verification bindings. Preserve every frozen binding
and exact tree, SHA, environment and freshness requirements for candidates,
replacements and acceptance. A mandatory fresh receipt is a reason to run the
bound check at that gate. Never reuse stale evidence. If a required command
conflicts with scope or budget, correct the plan or invocation autonomously.
Report unresolved constraints and continue independent work. Never silently drop, substitute or defer a required local check.

## Local resources

- Default to at most two local workers in total across agents, worktrees,
  tests, static analysis, linters, builds and other expensive checks. Only an
  explicit user override can change this budget. Record the positive integer
  and its scope or expiry, propagate it through handoffs and restore the
  default afterwards. Respect stricter project constraints.
- The coordinator queues one heavy check at a time across agents, even on
  separate resources. Confirm release before the next start. Use supported
  per-command limits, count nested pools together and disable auto-parallelism.
  When limits cannot be guaranteed, record the uncertainty, keep the
  launch serialized and inspect actual resource use where available.
- Do not repeat a check without relevant changes or a documented technical
  reason such as a corrected environment, mandatory freshness or a bounded
  flakiness investigation. Reuse valid evidence where allowed. A new agent,
  retry or review round alone is insufficient.

## Execution Controller

All roles must route every resource-intensive check through the packaged
Execution Controller (`run-check --coverage FILE`, candidate checks and
`flaky-hunt`). Never bypass a refusal through a shell, another agent or an
alternate host. The controller serializes cooperating launches. It cannot
intercept raw shell commands, other users, external services, detached
processes or every worker created by project scripts. Plan first. The ordinary
plan needs `COVERAGE`. Formal plans put the same object in the first
`verification_bindings` entry as `coverage`. Include all five fields:

- `impact` lists owned paths; `dependencies` lists affected consumer paths.
- `rationale` explains the risk, scope, exclusions, evidence for no consumers
  when applicable, CI gaps and any reason for full regression.
- `inputs` names effective configuration and dependency files, including
  ignored ones. Use only repository-relative regular files. If external state
  or hidden inputs limit confidence, record the uncertainty and require
  fresh evidence. An unverified gate stays open.
- `checks` maps each path to exact `argv`, `paths`, `expected` and `kind`
  (`required` for mandatory gates or `additional` for supplemental regressions).
  Every mandatory command must stay required. Validate actual consumers and
  assertions independently; a complete map alone cannot prove sufficiency.

Use `check-plan --project HOST --task-id ID --lifecycle ordinary|phase` after
edits. Keep the approved coverage object unchanged. Declare per-check
`inputs_complete: true` only if paths include all relevant inputs, tests,
dependencies and configuration. Reuse verified results for unaffected paths.
When unsure, repeat affected checks with a documented reason. Preserve exact
tree checks at formal and wave gates. Do not substitute syntax checks for tests.

Use the local check contract in docs/runtime-contract.md and run-control.md.
Project commands may include an `execution` object with scope, control,
basis, selector, config files, tools and limit_flag or limit_env. Inspect
the full chain before declaring CONFIGURED. Use UNKNOWN for opaque chains.
CONFIGURED means requested parameters, never guaranteed concurrency.
ENFORCED means the runner enforces the limit. These classifications describe
the evidence and resource controls. None requires a human reply. Run checks
throughout implementation, repair, replanning and resume. Inspect the actual
logs and counts. Explain the outcome to the user in plain language.
