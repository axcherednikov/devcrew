# DevCrew cost policy

For native collaboration-agent waits, use the shared [bounded waiting procedure](../skills/devcrew-task/references/agent-waiting.md). Virtual-time wake counts are simulation only; actual-run observations use the coordinator's existing useful waiting activity, and token telemetry remains `UNKNOWN` without a trustworthy runtime measurement.

The coordinator chooses the least expensive available model expected to finish the
assignment reliably, including the cost of mistakes, retries and review. Use the
current host model inventory (for example `list_agent_models`), its descriptions,
supported efforts, project evidence and the accepted plan. Do not copy model IDs
from examples, assume the newest generation is best, or infer prices from names.
When price data is unavailable, use relative suitability and cost evidence only.
Never claim measured savings without telemetry. `economy` remains the default project
`cost_mode`. Legacy `balanced` and `quality` modes retain the same safety rules.

Apply this policy to **every delegated role**, including specialist agents, brief
checks and replacement contexts. Explicitly pass model, effort and
`fork_turns="none"`. Never inherit the coordinator model by omission. Keep the
user's running coordinator and DIRECT boundary unchanged. Only dispatch when
the owning workflow requires it or the work warrants a separate context.

## Independent assessments

| Assessment | Values and meaning |
|---|---|
| COORDINATION_COMPLEXITY | SIMPLE: one bounded flow. COMPLEX: several agents/projects, dependencies, stages or ambiguous dispatch. |
| DECISION_COMPLEXITY | ROUTINE: applicable precedent and obvious local choice. NORMAL: bounded choice in an existing model. HARD: several connected technical decisions or unresolved transitions/invariants. DEEP: new domain/system model, interdependent rules, states, storage and API, multiple viable architectures and costly foundational mistakes. |
| IMPLEMENTATION_COMPLEXITY | MECHANICAL: explicitly identified simple bounded operation. NORMAL: ordinary implementation of an accepted plan. COMPLEX: algorithm, concurrency implementation, heavy legacy refactor or complex data transformation. |
| REVIEW_COMPLEXITY | ROUTINE: obvious implementation. NORMAL: ordinary nontrivial review. COMPLEX: difficult independent correctness analysis. |
| RISK | LOW: limited, reversible impact. MEDIUM: material behavior/contracts with bounded recovery. HIGH: money, security/auth, tenant isolation, concurrency, critical state transitions or risky data migration. |

Risk determines protective checks and review depth. Risk alone does not require
deeper planning or premium execution. A clear plan can make implementation
simpler, but a short prompt or small diff does not make business logic trivial.

| Work | Class / effort | Selection rule |
|---|---|---|
| Simple / complex coordinator | strong / low or medium | Only for a delegated coordinator |
| ROUTINE / NORMAL / HARD planner | strong / low, medium, high | Skip redundant planning when the workflow permits |
| DEEP planner | deep / high | Linked design decisions with expensive mistakes |
| Explicit low-risk MECHANICAL executor | economy / low | Exact edit, no inference, deterministic check |
| NORMAL executor | standard / medium | Includes substantive tests and local fixes |
| COMPLEX executor | strong / high | Algorithms, concurrency, transformations, difficult legacy work |
| Routine / normal / complex reviewer | strong / medium, high, high | Independent review, always high for HIGH risk |
| Explicit low-risk ROUTINE research | economy / low | Exact lookup, literal comparison or running a specified check |
| NORMAL / HARD / DEEP research | standard / medium, strong / high, deep / high | Assess the inference needed, default to NORMAL |

**Luna is restricted to trivial work** even if a snapshot lists other capabilities.
Economy requires explicit MECHANICAL execution or ROUTINE research and LOW risk.
A higher-risk mechanical edit or lookup uses standard/medium. A missing complexity
never opts into economy. Classify specialist assignments by their actual work:
file enumeration and running an exact test command can be trivial, while interpreting
failures, checking claims, writing tests, summarizing tradeoffs, API analysis and
reviewing designs require independent judgment. Use the research scale for
specialist analysis. A role name alone never justifies deep execution.

For a valid plan with a demonstrated local implementation difficulty, pass
`escalation_reason: "implementation_difficulty"` on the executor request
for strong/high. The CLI equivalent is `--escalation-reason` on
`ordinary issue-dispatch` or `cost-route`. The latter accepts
`--implementation-complexity COMPLEX` for deep execution. The older runtime
field `executor_escalation` is an alias. Conflicting reasons are invalid. A COMPLEX slice with a specific need for deep reasoning can use
`complex_algorithm`, `concurrency_implementation`, `heavy_legacy_refactor` or
`complex_data_transformation` for deep/high. Record concrete evidence, expected
benefit and cost in the coordinator's assessment. Do not require a failed cheap
attempt. Risk, planner depth, retries and repeated failures alone never promote
an executor. Use a fresh route when the workflow permits a new dispatch.

`PLAN_INSUFFICIENT` returns to planning. `TASK_TOO_LARGE` calls for decomposition.
`LOCAL_IMPLEMENTATION_DIFFICULTY` stays with the executor role within a valid plan.
A disproved material assumption requires replan. Apply the shared
[loop guard](../skills/devcrew-task/references/loop-guard.md) to repairs.
SYSTEMIC_REPLAN/TECHNICAL_REPLAN selects planner (at least HARD), then returns
the accepted plan to an independently selected executor. The route API accepts
`task_class=REPLAN_REQUEST` only for the technical decision dispatch after the
coordinator classifies the receipt; it does not classify receipts or replace
the shared replan protocol. Local fixes remain with executor and owner choices
remain with the owner.

## Runtime snapshot and route record

The coordinator supplies a fresh snapshot for each dispatch. Python validates the
selection and never probes or launches a model. Include only observed IDs,
supported efforts, defensible capabilities and confirmed role controls. Example
with illustrative IDs:

```json
{
  "models": [
    {"id": "quick", "capabilities": ["economy"], "efforts": ["low"], "cost_rank": 1},
    {"id": "general", "capabilities": ["standard", "strong"], "efforts": ["low", "medium", "high"], "cost_rank": 2},
    {"id": "specialist", "capabilities": ["deep"], "efforts": ["high"], "cost_rank": 3}
  ],
  "preferred_models": {"executor": "general", "reviewer": "general"},
  "explicit_model_effort": true,
  "generic_available": true,
  "roles": {"executor-agent": {"available": true, "supports_overrides": false}}
}
```

Optional `preferred_models` maps `executor`, `reviewer`, `planner`, `coordinator`
or `research` to coordinator choices for this dispatch. An unavailable or ineligible choice blocks the route. Otherwise select
the first supported class, then lower nonnegative `cost_rank`, higher integer
`priority`, then snapshot order. Unranked candidates follow ranked ones.
Legacy `bounded` means economy only. Standard may use strong, economy may use
standard, and deep may use strong with the requested effort. A
different class produces `FALLBACK`. Deep-capable models are excluded from
automatic non-deep selection. An explicit choice can use a deep-capable model for strong work only if it also has strong capability. Never lower effort or silently downgrade review.
No eligible model yields `BLOCKED`. A missing snapshot yields `RUNTIME_REQUIRED`.
Malformed input is a validation error.

Every route records `ROLE`, `TASK_CLASS`, `COORDINATION_COMPLEXITY`,
`DECISION_COMPLEXITY`, `IMPLEMENTATION_COMPLEXITY`, `REVIEW_COMPLEXITY`, `RISK`,
`MODEL_CLASS`, `RESOLVED_MODEL`, `REASONING_EFFORT`, `SELECTION_REASON`.
Irrelevant complexity dimensions are null. Reasons are short facts such as
`routine_decision`, `normal_decision`, `architectural_complexity`,
`deep_system_design`, `systemic_replan`, `high_risk_review`,
`complex_coordination`, `normal_implementation` and
`mechanical_implementation`; never store chain-of-thought. Executor selection
reasons never encode risk- or retry-based model escalation.
Legacy `model`, `effort`, `reason` aliases remain available.

## Dispatch and read-only dry-run

```text
python3 scripts/devcrew_cost.py --runtime RUNTIME.json --request REQUEST.json
```

A request is one object or a list, for example
`{"role":"planner","risk":"high","decision_complexity":"NORMAL"}`.
The command only prints calculated routes; it never spawns agents or runs model
evaluations. Exit 2 indicates invalid input or an unresolved route. The legacy
`devcrew.py cost-route` CLI still accepts project cost mode and old arguments,
but without a runtime snapshot its result is an unresolved policy recommendation.
Use the snapshot-aware command for dispatch preparation.

For specialist assignments outside the planner, executor and reviewer gates, call
`devcrew_context.specialist_spawn("api_check", "Compare the response fields", "api-analyst", runtime, decision_complexity="NORMAL", risk="low")`.
Select the research class by the work and use `preferred_models.research` for a
specific choice. The helper supplies the shipped role contract, selects typed or
generic transport and returns an explicit `spawn` with `fork_turns="none"`.
The host submits that exact payload once and records the observed agent ID and
effective settings with the findings. Check them with `confirm_route`. An
`ADVISORY_ONLY` payload has no lifecycle claim or receipt and cannot satisfy
a planner, writer, or review gate. Preserve role permissions and authorization
requirements. Only explicit user authorization for GitHub PR or GitLab MR publication permits
`publication_authorized=True` for `gitlab-commenter`.

Use `devcrew_context.routed_spawn` for formal planning,
`reviewer_spawn` for review, or `prepare_handoff` for a replacement. The builders issue assignments without starting an agent. Follow the
[agent launch protocol](runtime-contract.md#agent-launch-protocol). Only a fresh
`SPAWN_ONCE` from `dispatch claim` permits one host call with the returned
arguments, including explicit model, effort and `fork_turns="none"`.
Use `routed_task_spawn` for a formal executor and `ordinary issue-dispatch` for ordinary lifecycle roles. Every returned
message contains the route record. The builders validate the route against the
current snapshot, preventing stale or manually substituted model settings.

In AGENT EXECUTION, `HOST_PROJECT_ROOT` owns project integration, sync,
routing, and check evidence. `TASK_WORKTREE_ROOT` is the explicit execution
root in the exact generic or typed executor contract. It equals PROJECT_ROOT
by default; only an explicit user request permits a separate worktree. Task
worktrees do not need copied role files or a separate sync before dispatch.

Record the observed host outcome with `dispatch observe`. After interruption,
use `dispatch recover`. Reconcile uncertain outcomes before retrying. A definite
capacity rejection requires new evidence that capacity is available. It cannot
justify a model downgrade or a duplicate launch.

For a legacy formal assignment only, report the observed result through the
[legacy capacity contract](runtime-contract.md#legacy-agent-capacity-postflight). A confirmed exact thread-limit
rejection blocks the current role. It does not trigger model/effort escalation,
another-role fallback, automatic retry, or task-worktree mutation. Manual
resume rechecks the saved route against the issued payload and permits one
explicit host spawn attempt. A stale executor class or reviewer effort requires
a fresh route when the workflow allows a new assignment.

Shipped TOMLs contain role contracts without model or effort pins. Sync removes managed defaults and preserves local overrides. Start a fresh session after migration. Explicit spawn routing takes
precedence only if the runtime confirms override support. A matching pinned
role is usable; a conflicting or unavailable typed role requires a generic
spawn with the exact supplied `role_contract` and explicit model/effort. If
that is unavailable, report `AGENT_RUNTIME_REQUIRED`. Never silently preserve
a conflicting role default. Local overrides cannot replace the selected route. No role TOML is migrated by routing.

A prepared payload has `ROUTE_APPLIED=false`, even when parameters are explicit.
After dispatch, `confirm_route(selection, observation)` compares runtime's
effective `model` and `reasoning_effort`: exact agreement yields `CONFIRMED`
and `ROUTE_APPLIED=true`; differing values yield `MISMATCH`; missing evidence
stays `UNCONFIRMED`. Stop dependent work on a mismatch; retain unavailable
confirmation as a runtime limitation. A constructed payload is not proof of an
actual launch. This Python helper has no desktop spawn API or live model eval.

Use one executor at a time and one fresh reviewer after the candidate settles.
The parent computes simple READY state and runs deterministic verification. A
review FAIL is classified by root cause: local findings go to the executor;
systemic technical causes go through the conditional internal decision-agent;
owner/product choices go to the owner. This conditional decision call uses the independently selected planner route
and adds no work to a normal implementation path with an adequate plan.
The mandatory loop guard overrides these continuation routes. Repeated FAIL alone does not require an owner question. Continue confirmed
technical corrections only with evidence of progress, a bounded next action,
expected result/check and proportionate cost. Repeated actions without new
discriminating evidence, oscillation or unresolved repeated disputes return
`LOOP_DETECTED`: stop dependent automatic work and report the technical blocker.
Ask the owner only for a concrete owner choice, missing data/access or material
work/cost authorization. Existing allowance guardrails still apply; never invent
measured usage. Changing model/effort or rewording a finding is not progress. A PASS
belongs to the captured HEAD and worktree fingerprint: unchanged state goes
straight to commit after the pre-commit deterministic checks. If state changes,
review the changed semantic diff; a mechanical formatting or metadata fix with
no semantic change needs only affected deterministic checks and a recorded
comparison of the semantic diff.

Apply the [Targeted Testing & Resource Policy](../skills/devcrew-task/references/targeted-testing.md) throughout implementation, review and repair. Share one worker budget across agents and serialize heavy checks. Reuse valid evidence where allowed. Record reasons for repeats and expansions. Require fresh successful records for all ordered bindings on the exact tree.

Store full command logs in `run-check` evidence. Use `check-summary --record`
for command, exit code, final line, failure tail and paths; inspect further
only when needed. The reviewer gets the task contract, relevant ADR sections,
final diff, implementation summary, and compact verification evidence. The
executor gets one task and referenced paths, not the run history, full brief,
unrelated ADRs or logs. Shared policy stays in this file; dynamic task data
stays in the dispatch package. This may help prompt caching, but the runtime
does not expose cache hits.

When context telemetry is unavailable, do not infer token thresholds. A long
multi-stage executor may finish a logical stage and hand off with TASK_ID,
GOAL, DONE, REMAINING, FILES_CHANGED, TESTS, FAILURES, DECISIONS and NEXT_ACTION.
Use `fork_turns: "none"` for the replacement. Do not split small tasks merely
to rotate agents. Save a compact per-task routing report with task, risk,
executor/reviewer model and effort, executor count/handoffs, review cycles,
full-suite and targeted-run counts, strong-model reasons, and token telemetry
availability. The helper `devcrew_cost.task_report` defines the report shape.

The desktop spawn schema exposes model/effort and `fork_turns`; custom roles
may override selected values. It does not expose per-agent token use, context
size/limit, scoped tool grants, or a Fast Mode switch to this skill. Keep
autopilot cost-oriented and do not claim to disable Fast Mode or scope tools.
