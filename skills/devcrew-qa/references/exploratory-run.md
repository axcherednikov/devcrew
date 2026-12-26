# Exploratory run and replay checklist

Use this reference for one bounded web QA attempt. It records what the agent
must observe; the CLI owns IDs, digests, state, and evidence verification.

## Before the run

- For phase acceptance, record the confirmed brief criterion, exact user
  actions, expected result, phase ID, and requirement IDs before starting QA.
  If separate diagnostic variants are selected, keep the criterion fixed
  across them.
- State the product scope and the user flow in one or two sentences.
- List each in-scope requirement from the task or product contract. Split a
  requirement when its observable outcomes can fail independently. Map each
  outcome to the scenario and check IDs that will demonstrate it. Keep outcomes
  with no suitable check on the list.
- Include a successful path, an applicable negative or edge probe, and the
  desktop and mobile-web viewports.
- Confirm the managed environment is isolated, synthetic, and `READY`.
- Confirm the browser tool can set exact viewport sizes and capture images.
- Keep the run token; it is the unique label for this attempt.

## During the run

- Set the exact viewport before each scenario, not only once per session.
- Capture a before image and an after image for every scenario and viewport.
- Actually inspect the images for clipped text, overlap, missing feedback,
  empty/loading/error states, and inaccessible controls.
- Read the visible result and any object identifier the selected scenario
  expects. Do not infer an unrequested persistence check from a success
  message.
- Record expected versus actual values; do not adjust the expectation after
  seeing the result.

## Report requirement coverage

In the user-facing summary, give each outcome its scenario/check ID, observed
result, and evidence from this attempt. Report `PASS` when observations meet
the expectation. Report `FAIL` with the exact step, expected result, and actual
observation when they do not. For an outcome or required viewport without an
observation, write **unverified** and the concrete reason, even if the CLI
reports `PASS` for all declared scenarios. If only part of a requirement was
checked, report that result and mark the rest separately. Use the same rule
for the selected scope of a replay.

For web phase acceptance, perform only the selected criterion's actions
through the product UI and compare the observed state with its recorded
expectation. Preserve the saved web report for those observations. Read an
object ID or use a backend readback only when the selected criterion or the
declared web `e2e` scenario requires it; the normal web e2e readback contract
still applies. Do not require a separate API report, POST, full-text check, or
restart or reopening when they are absent from the criterion. When restart is
explicit, preserve the first attempt's observations with `web-record` while
its environment is `READY`; keep the source web run ID, environment run ID,
and confirmed cleanup result. Start a new managed environment against the same
product state and retain its distinct run ID and readiness result. If
`web-replay-start` can represent the criterion's post-restart observations
without adding steps or invalidating its expected result, use it with the
source web run ID and new environment run ID, then record a fresh web report.
Include both web run IDs and both environment run IDs as evidence for this
criterion. A stopped source report is historical and cannot prove behavior on
the new process. The replay must satisfy its existing `e2e` readback and
cleanup contract. If the flow cannot be linked across the environments or the
current web workflow cannot satisfy that contract without changing the
criterion, report `unverified` with that specific reason. A normal phase
uses one current attempt when no restart is specified. The broken/fixed pair
with same-ID full-text comparison is specific to the synthetic DraftBox
demonstration or a separately selected diagnostic.

## Replay

- Find the source with `qa web-find` and open it with `qa web-report`; this is
  read-only.
- Select one scenario or one derived defect such as `bad-name:error-message`
  or `create-item:readback`.
- Start a new managed environment and pass its run ID and base URL to
  `qa web-replay-start`. It must not be the source run's environment, its saved
  services must still match their process identity, the base URL must be one of
  its recorded readiness addresses, and no unfinished attempt may already own
  it; a stale `READY` record or a bound environment is rejected.
- Use `--isolated` only when the source run is incomplete and its side effects
  are unknown. Do not repeat a changing action blindly.
- Re-run the actions with the new token, capture new screenshots, and record a
  new backend read. The source report stays untouched.
- Report the source and new run IDs, the selection, cleanup, and any remaining
  blocker. A source `PASS` is historical; only the new evidence can support a
  new `PASS`.
