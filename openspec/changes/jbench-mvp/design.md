# Design

## Context

Greenfield repository. The complete, approved technical design (revision 2, approved 2026-12-13, including an independent cross-family adversarial review and its disposition) is maintained in a single place to avoid competing sources of truth:

**`docs/superpowers/specs/2026-12-13-jbench-design.md`**

This file only records how the OpenSpec artifacts relate to it. See proposal.md for motivation.

## Goals / Non-Goals

**Goals:**
- Specs in this change state observable behaviour; the design document states how it is achieved.
- Implementation step detail lives in the Superpowers plans under `docs/superpowers/plans/`; `tasks.md` tracks progress at plan-task level and links to them.

**Non-Goals:**
- Restating architecture, data model, integration constraints or test strategy here.

## Decisions

- **Single design source**: architecture, data ownership, reconciliation, action log, trust model, verification register and test strategy are defined only in the design document (sections 4–11). Alternative considered: copying them here — rejected to prevent divergence.
- **Plans per slice**: slices 0–1 are planned in detail now; slices 2–4 get detailed plans after slice 0's command-engine proof of concept confirms or changes the approach (design §4.1). Alternative: plan all slices up front — rejected because slice 0 may invalidate later steps.
- **Verification register**: `docs/verification-register.md` (created in slice 1) is the only place external Jira facts and their verification status are tracked (design §7.1).

## Risks / Trade-offs

- [Specs and design drift] → Spec changes require updating the design document in the same commit; `openspec validate` runs in CI.
- [Many Jira behaviours assumed, no sandbox] → Support claims restricted to verified register entries.
