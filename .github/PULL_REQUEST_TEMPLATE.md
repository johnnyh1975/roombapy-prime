## What and why

<!-- The problem, what you saw, and how this fixes it. Link the issue if there is one. -->

## Tested on

- Robot (model / SKU) and firmware, or tests or simulated robots only:
- Python version:

Coding assistant used (fine either way): yes / no

## Checklist

- [ ] `bash scripts/check_all.sh` passes. If a test also fails on an unchanged `main`, name it here instead of ticking:
- [ ] The new test fails without the change (`AGENTS.md`, rule 1)
- [ ] A fix or a restructuring, not both (rule 12)
- [ ] No private data; placeholders as in rule 9
- [ ] New wire keys name their evidence (rule 7)
- [ ] If the public API or a message changed: a caller's code or the text before and after (`CONTRIBUTING.md`, rule 12)
- [ ] No version bump and no new file in `release-notes/` (rule 15)
