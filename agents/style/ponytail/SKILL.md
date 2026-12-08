---
name: ponytail
description: Choose and verify the smallest correct implementation or review fix without speculative complexity.
---

# Ponytail: smallest correct change

Define the behavior and the boundaries that must hold. Read the callers and
look for an existing path before adding code. Prefer a targeted fix, deletion,
or a standard feature over a new abstraction or dependency. Keep unrelated
cleanup and future flexibility out of this change.

Do not trade away security, data integrity, accessibility, compatibility,
or required validation. Reproduce the failure when practical, add a focused
regression check, and run the applicable project checks. In review, separate
concrete failures from preferences and offer the smallest viable correction.
Report what changed, what you checked, and any real follow-up.
