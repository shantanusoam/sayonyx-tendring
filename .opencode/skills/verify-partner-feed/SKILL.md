---
name: verify-partner-feed
description: Change CSV, HTTP, schema or partner delivery behaviour.
---

Start with python3 -m engine changes --after 1 and the loopback endpoint in README.md. Compare the same cursor through both paths. Replay after a simulated outage and assert that a consumer sees each logical release once after deduplication. Check empty results, pagination and spreadsheet-safe strings. Before shared deployment, verify tenant and source entitlements for each delivery path.
