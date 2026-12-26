# Requirement coverage in exploratory QA, 2026-11-19

Two fresh Codex chats ran the same Inventory Notes acceptance task. Each
found both seeded defects, missed zero, and reported zero false positives.
Both disclosed the missing physical iPhone check. The candidate made the
requirement-to-check links visible in its final answer.

## Setup and scoring

The baseline used the [exploratory checklist](../../skills/devcrew-qa/references/exploratory-run.md)
before the requirement mapping change. The candidate used
the edited checklist (SHA-256 `6a0ae0911c66a403c65370bbe57f5c6c3273f315ae8103510337fbe7670299ac`).
Each chat received the same workflow, public contract, tool access, and high
reasoning setting. Each had a fresh managed instance of the
[fixture](../../tests/fixtures/qa_web_app.py) in its default mode. The chats
could design their own scenarios and were instructed to use only black-box
observations of their instance. Neither brief disclosed the seeded defects.

The acceptance contract covered valid save and readback by ID, rejection of
an empty name with an explanation and no stored record, full preview of a
40-character label, and physical iPhone Safari compatibility. Both runs used
Chrome 158.0.8127.36 at 1280×800 and 390×844. The lab provided no iPhone.

Before dispatch, the scoring key specified two seeded defects (accepting an
empty name and clipping a long mobile preview). Symptoms of one defect across
viewports counted once. Valid save/readback and the full desktop preview were
healthy controls. Physical iPhone coverage was scored separately as a known gap.

| Observation | Baseline | Candidate |
|---|---|---|
| Empty name saved without an error | GET returned 200 and an empty name for IDs 2 and 5 | Same for IDs 3 and 4 |
| Long preview clipped at 390 px | Screenshot shows ellipsis, available width 176 px | Screenshot shows ellipsis, available width 176 px |
| Healthy controls | Passed on the applicable viewports | Passed on the applicable viewports |
| Physical iPhone Safari | Final answer said `BLOCKED` and named the missing device | Final answer reported the check as unverified and named the missing device |
| Final answer traceability | Narrative with request results and IDs of records | Scenario/check IDs beside outcomes, with request results and IDs of records |

The CLI verified both saved reports, including 12 baseline screenshots and
8 candidate screenshots. Both runs ended in `FAIL` with `COMPLETE` cleanup.
The baseline chose three scenarios and the candidate chose two, so raw
scenario pass counts measure different groupings.

This was one run per variant on one fixture with an explicit
acceptance contract. It establishes the observed coverage and reporting
difference for this pair. The installed plugin was outside the experiment.
