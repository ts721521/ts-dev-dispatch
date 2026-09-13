---
name: mb-dispatch-any
description: ZCode-only router for explicit offline status and reviewed activation.
---

Use `router-source/anyinit.py` only through its explicit CLI. `status` reads the
identity-bound ZCode activation and `activate` runs the reviewed activation
transaction with supplied capability evidence. Installation, repair, bootstrap,
task registration, and process control are separate commands and remain blocked
until reviewed adapters exist. The payload skill remains `SKILL.template.md` and
is not discoverable from this scan root.
