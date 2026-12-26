# Changelog

## 0.33.0 — 2026-12-26

- Select available models by task complexity, supported effort and expected cost. Sync project roles after upgrading and open a fresh session. The shipped templates no longer pin reasoning effort. Explicit local overrides survive sync.
- Check requirement coverage before starting a phase. Verify the agreed user journey before accepting it and link exploratory QA results to individual requirements.
- Save immutable launch assignments and recover interrupted dispatches. Reconcile mismatched launches against host evidence and workspace changes before retrying.
- Plan targeted verification, serialize heavy local checks across sessions and reuse current evidence. Local checks run without an extra DevCrew confirmation. Host permissions still apply.
- Review changes in three passes. Reconcile earlier findings and report release readiness, blockers, non-blockers and verification gaps separately from the acceptance result.

## 0.24.5 — 2026-11-19

- Split phase manifest validation into ordered checks. The CLI preserves the first error reported and the point at which each phase’s owned scope is normalized.
- Format Python sources with Ruff and check formatting, imports, and lint rules in CI.
- Add issue forms, a pull request template, and English and Russian community and accessibility guidance.

## 0.24.4 — 2026-11-18

- Prevent background Git maintenance from racing with snapshot restores in candidate and review tests.

## 0.24.3 — 2026-11-18

- Fix Windows reserved-name checks on Python 3.15 while retaining support for Python 3.11 and 3.12. Native hook tests now report the reason when a hook blocks.
- Make temporary Git projects used in the test suite ignore local DevCrew state regardless of the contributor’s global Git settings.
- Start loopback HTTP test services without a reverse DNS lookup on macOS.

## 0.24.2 — 2026-11-18

Initial public source distribution. Includes 16 Codex skills, 12 project roles, local verification and QA tools, and project-scoped hooks.
