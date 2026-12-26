# Review coverage and findings

Choose checks from the changed behavior and risks, not a mandatory roster of all roles. A small cohesive change can be reviewed inline by the parent with zero subagents, using its diff and targeted test evidence. A review lens is a question to cover, not a required agent. A substantial change benefits from independent bounded correctness/standards and requirements/spec passes. Keep each actual report and explicitly name exclusions; an unavailable environment is unverified, not passed.

## Three mandatory passes

Use the same reviewer for all three code-reading passes, including small reviews and re-reviews. Scale depth to risk. These passes add no agents, commands or test runs. Start with source and existing evidence. Keep mandatory project gates and explicit user limits on execution. Only request a separate targeted check if a material question cannot be resolved by inspection and execution is permitted.

1. **Map the change.** Read the entire declared diff. Compare expected, previous and current behavior for each changed path. Trace the main scenario beyond the diff through real callers, guards, state changes and consumers to the observable result. Identify existing behavior that must survive and what the tests actually assert. Finish the scope even after finding a blocker.
2. **Try to break it.** For each material risk, trace a plausible counterexample through the actual branches. Consider boundaries and invalid inputs, retries, concurrent calls, partial writes and dependency failures, permissions, cache hits, legacy data, mixed versions during rollout and rollback where relevant. Check whether upstream validation, transactions or downstream handling actually prevent harm. Compare against the base to distinguish regressions.
3. **Challenge your conclusions.** Reopen the diff and relevant source before reporting, even when no findings emerged. Match each changed area to a traced outcome or a named gap. Revisit assumptions and look for a concrete input or existing caller that contradicts the tentative verdict. For every suspected defect, check reachability, counterevidence, impact and sibling paths sharing the cause. Remove disproved claims, retain supported ones and reassess release impact. Summarize decisive evidence, never private reasoning or a bare assurance that you double-checked.

## Risk-specific reasoning

- Challenge the design as well as the implementation. A design-prescribed bug remains a bug. Follow substantive requirements back to their sources.
- Where affected, cover consumers, migrations, boundary values and failure behavior. For integrations distinguish observed behavior from documentation and assumptions inside the finding itself.
- For money, authorization, concurrency or idempotency, inspect at least one negative scenario that would expose the relevant invariant failing. Trace it as soon as the main path is understood.
- After rebase or integration, inspect overlapping files, schema and interfaces semantically; absence of Git conflicts is not proof of compatibility.

## Targeted mutation checks

Use when a green test might not distinguish correct from broken behavior, especially a critical guard or a regression fix. Select a criterion, name the change that would violate it, apply that mutation in an exclusively owned scratch checkout, show the actual diff, and run the targeted test. Restore only the mutation, verify restoration, and rerun the test successfully. Never reset a dirty shared checkout. A surviving mutation means investigate the oracle or redundant protection; do not automatically label the whole suite useless. Record criterion, mutation, command, observed failure and restored result. Mutation testing is risk-based, not required for every field or mechanical edit.

The reviewing agents remain read-only. The parent schedules mutation/test execution separately with write ownership and passes its evidence into review. Missing permission to run a needed experiment is a limitation, not approval.

## Finding resolution and later changes

Each actionable finding must be caused by the reviewed change and identify severity, a reachable trigger/path, consequence, precise changed file/line, supporting code or project evidence, verification status and a direction for correction. Speculation is not a bug: label unverified concerns and assumptions separately; label pre-existing issues separately rather than counting them as regressions. Omit style preferences without practical impact. Reject a finding only with a concrete counterexample, inspected code path or observed test, not because an author disagrees. An accepted residual risk must name scope and justification; it cannot turn a confirmed P0/P1 into `rejected`. Such a finding keeps the gate closed.

Fixes after review are new behavioral changes: rerun their acceptance checks and review the delta before refreshing the snapshot. Before handing off or publishing, compare the actual final state to the approved report; commit/rebase changes HEAD even when content stays equal. Keep findings and coverage per round so a later clean report does not silently discard unresolved issues.

## Findings and re-review

- Group symptoms of the same cause and return the complete set found in scope. Stop expanding when the affected paths are covered or a material evidence gap is explicit.
- For each finding, explain in plain language what breaks, the trigger, the affected behavior, the supporting file and line or observed check, why the impact warrants its priority, and the smallest fix direction. A traced reachable path can establish a defect without running a test. State the actual verification status. Report uncertain but material risks separately with the missing evidence. Drop style preferences with no practical consequence.
- Use P0 for critical exposure or irreversible harm with immediate or widespread impact, P1 for serious failure of an important workflow or safety invariant under a realistic trigger, P2 for a concrete but bounded regression, and P3 for a minor practical impact. Explain the priority from reachability, impact and recovery. Decide separately whether it blocks acceptance, based on the affected requirement or invariant. Neither disagreement nor lack of a runtime reproduction weakens a finding already established by evidence.
- In ordinary and formal phase machine reports, put blocking findings in `FINDINGS` and evidence-backed optional improvements in `ADVISORIES`. Each advisory has `SUMMARY` and a nonempty `EVIDENCE` array of references. `PASS` allows advisories and requires empty `FINDINGS`. `FAIL` still requires at least one blocking finding and the existing recovery classification. Keep material coverage limitations visible and apply the lifecycle's acceptance rules.
- On re-review, use `PRIOR_REVIEWS` or the previous reports as leads only. Reconcile every earlier blocker and advisory with the current code, recording resolved, still present, disproved or unverified with evidence. Trace the repair delta, affected scenarios and possible new regressions. For a newly found issue, compare with the earlier candidate. Explicitly label a previous miss, a regression introduced by the repair, or unknown origin when evidence is unavailable. Explain what exposed it and recheck analogous paths before reporting. Disclose missing history.

## Release verdict

Use the requested report language or the user’s language. Start the human report with **one** verdict for the exact reviewed candidate, a short reason and blocker count. Apply these rules in order.

1. **Not ready for release / К выкладке не готово** — a confirmed release blocker exists. Name what must change before rollout. Other evidence gaps cannot hide a known blocker.
2. **Insufficient evidence for a release decision / Недостаточно данных для решения о выкладке** — no confirmed blocker, but a critical scenario, mandatory release check or necessary part of the release is unverified. Name the missing evidence and what would settle the decision. Lack of a test run alone does not force this verdict when inspection is sufficient.
3. **Ready with risks / Можно выкладывать с рисками** — only bounded, understood residual risks remain. Explain who is affected, why deferral is reasonable and how to recover or mitigate.
4. **Ready for release / Готово к выкладке** — important paths are supported by evidence, with no known release blocker, material gap or residual risk. State the scope of this conclusion.

Use short sections **Release blockers / Блокирует выкладку** and **Non-blockers / Не блокирует выкладку**. Say explicitly when a group is empty. Explain the release decision for each finding. Confirmed P0/P1 always block. For P2 weigh the affected requirement, realistic impact, workaround and recovery. P3 normally does not block. A low priority never waives a mandatory requirement. Keep uncertain concerns separate from confirmed defects.

Include **Verified / Что проверено** with target/base, specific scenarios and decisive code references, including a failure or regression path considered during self-check where applicable. Distinguish reading code, supplied results and checks actually run. Say «Tests were not run / Тесты не запускались» when applicable. Under **Unverified / Что осталось неподтверждённым** give limits and exclusions even on a clean review.

Return this summary separately from strict machine reports. Preserve their exact schemas and acceptance rules. Never infer release readiness from `PASS`, a single accepted phase or absence of findings. For partial work name the reviewed scope and withhold a positive verdict on the whole release. A verdict grants no deployment authority.

## Evidence for behavior and negative claims

For each important assertion, identify the possible defect, input condition, real execution trigger and observable violation before choosing a check. A negative conclusion requires a positive witness that the relevant branch/state was reached for the same run and object. Distinguish command acceptance from reached state: an invoked command without a completed result does not prove its effect. Empty, stale, foreign, missing or truncated observations cannot establish absence of a defect. Fixtures establish starting conditions; the reviewed production path must create the observed result.

For complex paths, cover a small matrix of material outcomes, including mixed success/failure, stale identity and missing observations where applicable. Do not require a full Cartesian product or treat every untested combination as a proven bug. Preserve findings established by static traces; reproduction is useful evidence but is not required for every finding. Use the existing targeted mutation checks when risk justifies proving that a test distinguishes correct behavior from a plausible regression. Mutation checks remain risk-based, not a blanket obligation.
