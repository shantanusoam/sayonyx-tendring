---
name: replay-amendments
description: Change release identity, amendments, database writes or cursor ordering.
---

Read engine/ledger.py. Draw the before and after source revisions. Check a duplicate, a conflicting same-version payload, a late event, a rolled-back write and a resumed consumer. Preserve the old evidence and commit the new evidence and release atomically. Run make test and replay make demo twice.
