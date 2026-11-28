# Prompt: design and build the Sayonyx tender console

Hand this document, whole and unedited, to the team or agent that will build the user interface. It is self-contained: it carries the product boundary, the domain vocabulary, the live API contract with real payloads, the screen inventory, the design laws, and the list of backend gaps the UI must negotiate rather than paper over. The reader is assumed to have no access to the engine repository.

---

## 0. The instruction

You are designing and building **a separate frontend application** that consumes the Sayonyx tender intelligence engine over its HTTP contract. You are not modifying the engine. You are not embedding into it. You are the **second independent implementation** of its public contract — and your success is partly measured by whether you can be built against the published contract alone, by an engineer who never reads the engine source.

Build a console that a supplier's bid manager, a partner's integration engineer, and a platform operator can each live inside all day. Target the quality bar of Linear, Stripe Dashboard, Datadog, and Sentry: dense, fast, keyboard-first, information-honest. Not a CRUD admin panel. Not a dashboard of donut charts.

The single hardest requirement, and the one most frontends get wrong: **this product's value is that it distinguishes what a government published, what the engine derived, what a model interpreted, and what nobody knows.** Most UIs flatten those four into one green badge. If you do that, you have destroyed the product. Every screen below exists to keep them apart.

---

## 1. What the engine is, and why it exists

### The business problem

Indian government procurement is published across 60+ fragmented portals — GeM, NIC GePNIC/CPPP central and state instances, PSU portals, OCDS feeds, institutional notice boards, and commercial aggregators. A distributor who sells, say, electrical components has no reliable way to know which of today's tenders contain a line item they can actually supply. Tender titles are generic ("electrical maintenance works"); the money is buried in row 14 of sheet 2 of a BOQ spreadsheet attachment.

Worse, tenders change. Deadlines extend. Quantities double. A current rating moves from 63 A to 100 A and the SKU that matched yesterday does not match today. Tenders get cancelled. A supplier who misses an amendment bids on specifications that no longer exist, or stops working on an opportunity that is still live.

Today suppliers handle this with manual portal monitoring, generic keyword alerts that are mostly noise, and freelancers paid per tender. The measurable costs are: irrelevant alerts, lost lead time, missed critical amendments, and hours spent re-reading documents to answer one question — *can we supply this, and are we qualified to bid?*

### The product decision

Sayonyx is **not** a tender portal, and **not** a bid-management SaaS. Both categories are occupied (BidAssist, Tender247/BidControl247, Tenderkart, TenderProcure). Sayonyx is the **intelligence layer underneath them**: an ERP-independent, source-traceable, versioned feed of procurement facts plus supplier-specific interpretation, which any host system can consume.

Four architectural decisions are already ratified and are binding on you:

| ADR | Decision | Consequence for the UI |
|---|---|---|
| 0001 | Sayonyx is an **independent product**, not a feature inside one ERP. Success requires a second implementation by an independent integrator. | Your app is a *consumer*, like any partner's ERP. It gets no privileged access, no private endpoints, no shared database. If you need something, it must be added to the public contract for everyone. |
| 0002 | **Direct official sources and paid aggregator feeds are compared, not assumed.** The production mix is undecided and is decided per source and per event class. | Source provenance is a first-class UI dimension. Users must always be able to ask "where did this come from, and did the other route see it too?" |
| 0003 | **Procurement history is preserved independently of partner state.** Releases are versioned and immutable; the ERP owns opportunities and sales notes. | Every record is a *version*. Time travel, diffing and replay are core UI, not an audit afterthought. |
| 0004 | **Ship intelligence through data interfaces first; customer-facing UI was deliberately deferred.** Evidence and explicit uncertainty are part of the delivery contract. | You are that deferred UI, arriving after the contract hardened. Design to the contract as it exists, and file gaps formally (§9) rather than inventing fields. |

### The canonical demonstration

This is the engine's first end-to-end acceptance test and should be the UI's primary demo path:

> A buyer publishes an electrical maintenance tender under a generic works title. Sheet 2 of the BOQ calls for 24 four-pole 63 A breakers. The distributor sees the row, the quantity, the unit, the exact cell reference, and the matching catalogue SKU. The tender also requires installation and an OEM authorization letter — the salesperson sees both conditions *before* accepting the opportunity. The buyer then amends: quantity to 48, rating to 100 A, deadline extended five days. The old SKU suggestion is withdrawn, the new specification is flagged for review, both source versions remain visible, and the salesperson's own notes survive untouched.

Everything in the screen inventory should be checkable against that story.

### The four kinds of statement — the product's spine

| Kind | Example | Produced by | UI treatment |
|---|---|---|---|
| **Published fact** | BOQ sheet 2, row 3 specifies 24 four-pole 63 A breakers | Source adapter + parser | Neutral/authoritative. Always carries a locator and source digest. Never styled as an opinion. |
| **Derived change** | Quantity increased from 24 → 48 between release 1 and release 2 | Deterministic diff of aligned BOQ rows | Directional, before/after, never a bare new value. Mechanical, not inferential. |
| **Interpretation** | SKU `DEMO-4P63` matches item, poles and amps; OEM authorization required and no evidence supplied | Tenant-scoped assessment, optionally model-assisted | Visibly attributed to a method and version. Always escapable to the evidence. Private to one tenant. |
| **Unknown / abstention** | Notice-only record: no poles, no amps, no match possible | Explicit engine output | A **first-class, well-designed state** — never an empty cell, never a zero, never a dash. The engine abstains deliberately; the UI must make abstention look like a correct answer, not a missing one. |

**Absent, unknown, unreadable and withheld-by-rights are four different things.** The engine keeps them distinct. So must you.

---

## 2. Vocabulary — use these words in the UI, exactly

Do not invent synonyms. Do not call a release a "version update" in one place and a "revision" in another. The glossary is the product's shared language with partners.

| Term | Meaning |
|---|---|
| **Partner** | Organisation licensing Sayonyx for its product or its customers. Holds an API token and a set of granted origins. |
| **Supplier tenant** | One supplier organisation whose catalogue, eligibility evidence and sales decisions are **private**. Lives under exactly one partner. |
| **Issuing buyer** | The public body running the procurement. |
| **Procurement process** | The buyer's activity from invitation through amendments and results. Identified by `(origin, publisher_id)`. A re-tender starts a *related* process, not the same one. |
| **Notice** | A published communication about a process. |
| **Observation** | One sighting of a notice/field through one source at a known time. Mirrors produce several observations of the same underlying event. |
| **Release** | A version of known facts issued by Sayonyx. Immutable. Numbered by `revision`, ordered globally by `cursor`. |
| **Corrigendum** | A buyer-published correction or change. |
| **Lot** | A portion a supplier can bid for separately. |
| **BOQ line** | A quantity/description/spec/priced item in a bill of quantities. Many lines per lot. |
| **Evidence** | The identifiable part of a *specific source edition* supporting a claim — page, cell, JSON path, HTML span — plus the artifact digest. |
| **Catalogue match** | A supplier-specific assessment linking a BOQ line to catalogue items. |
| **Opportunity** | A prospect the supplier has accepted into its own commercial workflow (lives in the ERP, not here). |
| **Raw artifact** | Captured source bytes in original format, governed by their own rights and retention. |
| **Origin** | A specific source instance, e.g. `cppp-eprocure`, `iitk-gem`, `tender-impulse`. |
| **Portal family** | A class of origins sharing a parser and semantics: `gem`, `gepnic`, `ocds`, `notice-board`, `paid-feed`, `synthetic`. |
| **Cursor** | Monotonic global commit-order integer. The resumption primitive for every consumer. |
| **Grant / rights** | Per-origin booleans controlling what may be done with that source's data. |

---

## 3. The live API contract

Base URL in development: `http://127.0.0.1:8765` (loopback-only reference server; production deployment is a FastAPI service with the same paths). All responses `application/json`.

### Authentication

```
Authorization: Bearer <partner-token>
```

The token maps to a `partner_id` and a list of granted `origins`. Every read is filtered to those origins. Tokens are stored only as SHA-256 hashes — a token is displayed exactly once, at creation. Your UI must handle that: show-once, copy-to-clipboard, never a "reveal" affordance that implies retrievability.

Errors:

| Condition | Status | Body |
|---|---|---|
| Missing/invalid Bearer | `401` | `{"error": "Missing or invalid Authorization Bearer token"}` |
| Unknown token | `401` | `{"error": "Invalid partner API token"}` |
| Tenant not owned by this partner | `403` | `{"error": "Tenant not found or belongs to a different partner"}` |
| Unknown tender / no entitled release | `404` | plain HTTP error |
| `after < 0` or `limit` outside 1..500 | `400` | plain HTTP error |

### `GET /v1/changes?after=<cursor>&limit=<1..500>`

The change feed, in commit order. The resumption primitive.

```json
{
  "schema_version": 1,
  "next_cursor": 9,
  "events": [
    {
      "cursor": 9,
      "facts": {
        "tender": "CPWD-2026-BOQ-1",
        "revision": 2,
        "deadline": "2026-12-15T18:00:00+05:30",
        "item": "breaker", "quantity": 48, "poles": 4, "amps": 100,
        "lines": [
          {"line_id": "L1", "item": "breaker",   "quantity": 48, "unit": "nos", "poles": 4, "amps": 100, "cell": "Sheet2!A5:F5"},
          {"line_id": "L3", "item": "contactor", "quantity": 12, "unit": "nos", "poles": 3, "amps": 32,  "cell": "Sheet2!A6:F6"},
          {"line_id": "L3", "item": "contactor", "quantity": 12, "unit": "nos", "poles": 3, "amps": 32,  "cell": "Sheet2!A7:F7"}
        ],
        "eligibility_clauses": [
          {"clause": "oem_authorization_required",
           "value": "Installation and OEM Authorization Certificate required",
           "locator": "Sheet2!D1"}
        ]
      },
      "changes": {
        "deadline": {"from": "2026-12-10T18:00:00+05:30", "to": "2026-12-15T18:00:00+05:30"},
        "quantity": {"from": 24, "to": 48},
        "amps":     {"from": 63, "to": 100},
        "lines": {
          "added":    ["L3"],
          "removed":  ["L2"],
          "modified": {"L1": {"quantity": {"from": 24, "to": 48}, "amps": {"from": 63, "to": 100}}},
          "moved":    {"L1": {"from": "Sheet2!A3:F3", "to": "Sheet2!A5:F5"}},
          "duplicate_line_ids": ["L3"]
        }
      },
      "evidence": {
        "sha256": "b8712d20081663bf932a737b48573d9c97a4702b3a542246a7187e17a7d0803b",
        "locator": "Sheet2!A2:F7",
        "origin": "cppp-eprocure",
        "source": "cppp-eprocure",
        "publisher_id": "CPWD-2026-BOQ-1",
        "source_event_id": "2",
        "artifact_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
      }
    }
  ]
}
```

Notes that change your implementation:

- `facts` is **cumulative and forward-filled** — each release carries the merged state, not just the delta. `changes` carries the delta. Render from `facts`, highlight from `changes`.
- `changes` on revision 1 has `{"from": null, ...}` for every field. That is an *initial observation*, not a change. Detect `revision === 1` and label it **Issued**, never "47 fields changed".
- `lines[].line_id` is **not guaranteed unique** — see `duplicate_line_ids`. Never key a React list on it alone; key on `line_id + cell`.
- `moved` means the same line relocated to a different spreadsheet cell between versions. Surface it quietly; it is noise for the bid manager and signal for the operator.
- Locator formats differ by family and must be rendered as typed references, not strings: `Sheet2!A3:F3` (cell range), `page 1: Bid End Date/Time` (PDF page + field), `$.tender.items[0]` / `$.releases[?(@.id=='…')]` (JSON path), `GePNIC table: Tender ID …`, `Notice Board row: …`, `jina:<url>#<id>`, `firecrawl:<url>`, `CSV record 1`.
- **Pagination defect:** the server reads up to 500 rows, then applies entitlement/origin filters, then truncates to `limit`. A page can therefore return fewer than `limit` rows while more remain. **Never treat a short page as the end of the feed.** Advance on `next_cursor` and stop only when `events` is empty and `next_cursor === after`.

### `GET /v1/snapshot`

Latest entitled release per process plus a consistent high-water mark. The bootstrap primitive: load this, then resume `/v1/changes?after=high_water_cursor`.

```json
{"schema_version": 1, "high_water_cursor": 10, "records": [ /* same event shape */ ]}
```

### `GET /v1/tenders/{publisher_id}` and `GET /v1/tenders/{publisher_id}/releases/{version}`

Single event object. `publisher_id` must be URL-encoded (`GEM%2F2025%2FB%2F6703910`). **Known defect:** lookup is by `publisher_id` alone, so when two origins observe the same tender (a direct GeM capture and a paid-feed record of the same bid number) the endpoint returns whichever has the higher cursor, silently. Your detail view must be built around `(origin, publisher_id)` and treat the single-ID endpoint as a convenience only. File this as gap G-1.

### `GET /v1/assessments?tenant=<tenant_id>&after=<cursor>`

Tenant-private catalogue matches. Cross-tenant access is refused at 403.

```json
{
  "tenant_id": "grasp-electricals",
  "next_cursor": 8,
  "events": [{
    "tenant_id": "grasp-electricals",
    "cursor": 8,
    "tender": "CPWD-2026-BOQ-1",
    "revision": 1,
    "status": "spec_match",
    "sku": "DEMO-4P63",
    "checked": {"item": "breaker", "poles": 4, "amps": 63},
    "method": "exact-fields",
    "evidence": { /* same evidence block */ },
    "line_matches": [
      {"line_id": "L1", "cell": "Sheet2!A3:F3", "quantity": 24, "unit": "nos",
       "status": "spec_match",   "sku": "DEMO-4P63", "checked": {"item": "breaker", "poles": 4, "amps": 63}},
      {"line_id": "L2", "cell": "Sheet2!A4:F4", "quantity": 10, "unit": "nos",
       "status": "needs_review", "sku": null,         "checked": {"item": "isolator", "poles": 2, "amps": 40}}
    ],
    "eligibility_checks": [
      {"clause": "oem_authorization_required", "value": "Installation and OEM Authorization Certificate required", "locator": "Sheet2!D1"}
    ]
  }]
}
```

Assessment vocabulary — model it exactly:

- `status`: `spec_match` | `needs_review` | `withdrawn_cancelled`. There is **no** "no match" and **no** confidence score. `needs_review` covers zero matches, several matches (ambiguity), and incomplete specs — and the UI should tell the user *which*, derived from `checked` (any `null` ⇒ incomplete spec).
- `withdrawn_cancelled` is the amendment-impact case: the tender was cancelled, so a prior suggestion is actively withdrawn. This must *look different* from "we never matched it".
- `method`: `exact-fields` (deterministic baseline) | `verified-model-choice` (OpenRouter chat) | `verified-gemini-decision-1` | `verified-jev-decision`. Always display it. The word *verified* matters: every model nomination is re-checked against deterministic exact-field equality and unique-match before it can become `spec_match`.
- `rejected_model_suggestion` appears when a model proposed a SKU that failed verification. **Surface this prominently** — it is the product's trust mechanism made visible. A screen that hides blocked hallucinations wastes the engine's best feature.
- A match is keyed by `(tenant, catalogue_version, line/release, source_release)`. A catalogue change produces new assessments; old ones stay. Show the catalogue version an assessment was computed against.

### `GET /v1/portals`

```json
{
  "families": {"gem": "…", "gepnic": "…", "ocds": "…", "notice-board": "…", "paid-feed": "…", "synthetic": "…"},
  "portals": {
    "cppp-eprocure": {
      "origin": "cppp-eprocure",
      "family": "gepnic",
      "authority": "Central Public Procurement Portal (eProcure GePNIC)",
      "portal_url": "https://eprocure.gov.in/eprocure/app",
      "supported_events": ["notice", "corrigendum", "cancellation", "boq"],
      "rights": {"capture": true, "parse": true, "inference": true, "api_display": true,
                 "raw_export": false, "license": "GODL-India-Verify-Origin", "attribution_required": true},
      "budget": {"max_requests_per_day": 720, "poll_interval_minutes": 20, "working_days_only": false}
    }
  }
}
```

Ten registered origins today — `synthetic-boq`, `iitk-gem`, `gem-official`, `cppp-eprocure`, `bhel-gepnic`, `mahatenders-gepnic`, `up-etender-gepnic`, `assam-ocds`, `iitk-notice-board`, `tender-impulse` — plus wildcard `gepnic-*` for 30+ state instances resolved on demand. Treat the registry as **data, not an enum**: the UI must render an origin it has never seen, from this payload alone, with no code change. That is the "plug in any node" requirement, concretely.

The five rights booleans are a per-origin capability matrix the UI obeys:

| Right | Withdrawn ⇒ |
|---|---|
| `capture` | source cannot be polled; show as suspended in the topology |
| `parse` | bytes may be held but not interpreted |
| `inference` | no model assessment may be offered for this origin |
| `api_display` | records disappear from feed/snapshot/detail entirely — **the UI must handle records vanishing between polls without looking broken** |
| `raw_export` | no download button, no CSV of raw artifact; offer the official lookup link instead |

`attribution_required: true` ⇒ the authority name and `portal_url` must be visible wherever that record is displayed, including exports and print.

### Webhook envelope (signed, for the delivery-topology screen)

```json
{"event_id": "cppp-eprocure:CPWD-2026-BOQ-1:2:b8712d200816",
 "cursor": 9, "origin": "cppp-eprocure", "process_id": "CPWD-2026-BOQ-1",
 "release_version": 2, "change_type": "tender.amended",
 "changed_fields": ["amps", "deadline", "lines", "quantity"]}
```

`change_type` ∈ `tender.issued` | `tender.amended` | `tender.cancelled`. Signature header value is `sha256=<hmac-sha256 hex>` over the exact bytes. Receivers must deduplicate on `event_id`, reject stale (`release_version <=` current), and re-fetch the entitled release rather than trusting the payload.

### Operator functions that exist as CLI only today

`compare <direct-origin> <paid-origin>` returns `{manifest_count, direct_recall, paid_recall, shared_processes[], missed_by_paid[], missed_by_direct[], critical_changes_captured{}, median_lag_seconds{}, rights_summary{}}`. `poll-status` returns the last 20 poll attempts with `published_at`, `observed_at`, `latency_seconds`, `status`. `evaluate` returns `{model_version, total_cases, all_passed_after_verification, verified_matches, abstentions, incorrect_confident_matches_blocked, estimated_cost_usd, outcomes[]}`. `erp-sync` returns `{action: created|updated|stale, opportunity}` per event. Design the screens for these now; they are in the gap register as G-4.

---

## 4. The three users

Design three distinct entry experiences over one information architecture. Do not build one generic dashboard and hope.

**A. The bid manager (supplier tenant).** Daily driver. Opens the console each morning asking: *what is new that I can supply, what changed on something I already committed to, and what will I lose if I ignore it today?* Judges the product on triage speed and on not being lied to. Cares about: BOQ lines matched to their catalogue, deadline pressure, eligibility conditions they cannot meet (OEM letters, turnover, installation scope), and amendments to opportunities already in flight. Measured against a 30% reduction in median time-to-supported-go/no-go.

**B. The integration engineer (partner).** Opens the console a handful of times, with intensity, during integration — then rarely. Asks: *what exactly will my system receive, how do I resume after my consumer was down for 24 hours, and how do I prove tenant isolation to my security reviewer?* Target: first import working within one developer-day using published docs only. Cares about: cursors, snapshot-then-resume, webhook signatures, replay/dedupe behaviour, entitlement filtering, and a sandbox that lets them break things safely.

**C. The platform operator (Sayonyx).** Asks: *is every source healthy, are we inside our rights and request budgets, is the paid feed worth its price against direct capture, and is the model earning its cost?* Cares about: source topology and freshness, budget consumption, rights state and withdrawal propagation, direct-vs-paid recall/lag comparison, model evaluation outcomes and spend, and parser failures with the offending bytes attached.

---

## 5. Screen inventory

Fifteen surfaces. Each lists purpose and the hard parts.

**1. Change feed (home for B, secondary for A).** The engine's spine as a UI: a virtualised, infinite, cursor-anchored stream in commit order. Each row: cursor, origin badge, process ID, revision pill, change-type, changed-field chips, deadline-delta if present. Group consecutive revisions of one process. Hard part: the cursor must be visible and addressable — a URL like `/feed?after=1204` must be shareable and must reproduce exactly what a partner's consumer saw. Include a "resume from cursor" control and a live indicator of distance from `high_water_cursor`.

**2. Triage queue (home for A).** The commercial core. Assessments joined to releases, ranked by actionability, not recency. Columns: process, buyer, matched lines / total lines, best SKU, unmet eligibility count, deadline countdown, source, last change. Default sort should combine deadline proximity with match strength and amendment recency. Bulk keyboard triage: `J`/`K` move, `E` accept into ERP, `X` dismiss with reason, `S` snooze until, `/` focus search. Hard part: `needs_review` is the *majority* state and must be subdivided in the UI (ambiguous / no match / incomplete spec / not yet assessed) even though the API returns one string.

**3. Process detail — the centrepiece.** One `(origin, publisher_id)` with its full release history. Three-pane: left, a vertical release timeline (revision, date, change-type, changed fields); centre, current facts with every value carrying an evidence affordance; right, an evidence inspector. A version selector that swaps the centre pane to any historical release, and a diff mode that shows any two releases side by side with field-level and line-level changes. Hard part: this view must make "what did we know on 19 September, and why did we think it?" answerable in two clicks.

**4. BOQ line table.** Within process detail: the spreadsheet made legible. Line ID, item, quantity, unit, poles, amps, cell reference, match status, SKU. Diff overlay rendering `added` / `removed` / `modified` / `moved` / `duplicate_line_ids` as distinct visual treatments — green/red/amber/subtle-grey/warning respectively, plus iconography and text labels (never colour alone). Duplicate line IDs need a dedicated warning row: this is a real data-quality defect in the source workbook and the user must see that the *buyer's own spreadsheet* is inconsistent.

**5. Evidence inspector.** The trust surface, and the screen that most distinguishes this product. Given a locator, render it typed and in context: for `Sheet2!A3:F3`, a mini spreadsheet grid with the cell range highlighted; for `page 1: Bid End Date/Time`, a page reference with the field name called out; for `$.tender.items[0]`, a JSON path with the subtree. Always show `sha256` (truncated, copyable, with a "this is the exact bytes we parsed" explanation), `artifact_type`, `source_event_id`, capture time, and the authority attribution. If `raw_export` is false, show the official lookup link instead of a download and say plainly why. Hard part: the artifact bytes are not currently exposed over HTTP (gap G-2) — design the full surface, degrade gracefully to metadata-only today.

**6. Amendment impact.** Triggered by any release where `revision > 1` and the change touches `deadline`, `status`, `lines`, `amps`, or `quantity` (the engine's own critical-field set). A focused modal/page: what changed, which of *your* previously matched lines are affected, which SKU suggestions are withdrawn, what the new deadline leaves you, and what you must re-check. This screen is the product's reason to exist — give it the strongest design effort in the application.

**7. Source topology (node graph).** The "plug in any node" view. A graph of source nodes grouped by portal family, each node showing authority, origin ID, supported event types, rights chips, budget consumption against `max_requests_per_day`, poll interval, working-days-only flag, last observation time, and freshness/health. Edges flow left to right through the six pipeline stages — **Discover → Capture → Parse → Resolve → Match → Deliver** — so a stall is locatable at a stage, not just at a source. Rendered entirely from `/v1/portals` plus poll status: a brand-new origin appears with no code change. Node states: healthy, stale, blocked, budget-exhausted, rights-withdrawn, parser-failing.

**8. Delivery topology (consumer nodes).** The mirror image: which consumers are attached and how far behind each one is. Per consumer — API poller, signed webhook endpoint, CSV export, ERPNext connector, this console — show the type, last cursor acknowledged, lag behind high-water, delivery failures, dead-lettered events, and dedupe statistics. Replay and reconcile actions belong here.

**9. Rights and entitlements.** The capability matrix as an interactive grid: origins × the five rights + licence + attribution. Shows the *effective* consequence of each cell in plain language, and simulates withdrawal: "revoke `api_display` on `bhel-gepnic` → 14 records leave every partner feed; 3 tenants lose 7 assessments." Withdrawal must be a deliberate, reversible, logged action with a preview.

**10. Partner and token administration.** Create partners, grant origins, issue tokens (show-once), revoke. Per partner: granted origins, tenants beneath it, request volume, current cursor position.

**11. Tenant workspace and catalogue.** Per supplier tenant: catalogue upload with version history, a diff between catalogue versions, and — critically — "re-assess from cursor N with catalogue v2" showing what changes. The catalogue is the input that most affects output quality; treat it as a first-class versioned object, not a file upload.

**12. Direct-vs-paid comparison.** The ADR-0002 screen. Given two origins over a matched cohort: recall each way, processes missed by each, critical changes captured, median lag with p50/p95 and weekday/weekend split, rights summary, and cost per unique eligible opportunity. Must distinguish the adjudicated manifest denominator from the union of both feeds — counting only the union hides misses shared by both routes, and the UI must say so where the number is displayed.

**13. Model evaluation and spend.** Provider leaderboard across `exact-fields`, `verified-model-choice`, `verified-gemini-decision-1`, `verified-jev-decision`: cases passed, verified matches, abstentions, **incorrect confident matches blocked**, estimated cost. Per-case outcome table. The headline metric is *blocked hallucinations*, not accuracy — design the layout so that number is the largest thing on the screen.

**14. Integration sandbox.** For persona B. Live request builder against their own token, runnable cursor walkthrough (snapshot → resume → amendment → replay), webhook signature verifier (paste payload + signature + secret, get pass/fail with the computed HMAC), and chaos controls: simulate a 24-hour outage, duplicate delivery, out-of-order events, rights withdrawal mid-stream. Copyable cURL and language snippets for every request the UI itself makes — the console should be readable as living documentation of the contract.

**15. Exports.** CSV/JSONL with explicit schema version, row count, digest and expiry. **Mandatory:** spreadsheet-injection safety — any cell value beginning `=`, `+`, `-` or `@` must be prefixed with an apostrophe, matching the engine's own CSV behaviour. Exports must carry attribution for every origin with `attribution_required`, and must exclude origins lacking `raw_export` where raw content is involved.

### The bid workspace question — decide this explicitly

The user brief says "complete tendering". ADR 0001 says the host ERP keeps ownership of tasks, commercial approvals and quotations, and BidControl247 already occupies the full bid-workspace category.

**Recommended resolution, and the one to build against:** ship the intelligence console (screens 1–15) as the core product, and add a **detachable bid workspace module** — go/no-go decision record, document checklist, EMD/bank-guarantee tracker, submission calendar, internal assignment — behind a per-partner feature flag that defaults **off** when a host ERP is connected and **on** for direct suppliers with no ERP. The module must write only to Sayonyx-owned fields and must never become a precondition for using the feed. Any team that cannot keep that boundary will couple the product to one workflow and forfeit ADR 0001.

---

## 6. Design laws

Ten rules. Violating any one of them breaks the product, not just the aesthetics.

1. **Never render a fact without a path to its evidence.** Every displayed value is one interaction from its locator, digest and source edition. No exceptions for "obvious" fields.
2. **Four distinct visual registers** for published fact / derived change / interpretation / unknown. Establish them in the type and colour system before designing any screen, and never let a component mix them silently.
3. **Abstention is a designed state, not an empty one.** `needs_review` with `sku: null` means the engine deliberately declined. Render it as a confident, legible outcome with the reason — not a blank cell, not "—", not a zero.
4. **Never invent, infer, round or fill.** No "approximately", no interpolated prior values, no defaulting a missing quantity to 1. If the engine does not know it, the UI does not know it.
5. **Provenance is always visible.** Origin, authority and capture time on every record, in every view, including compact rows and exports.
6. **Versions are addressable.** Every release has a URL. Diffing any two releases of a process is always two clicks away.
7. **Rights are enforced in the UI, not just the API.** No download button where `raw_export` is false. No model-assessment affordance where `inference` is false. Attribution rendered where required. The UI must never offer an action the grant forbids.
8. **Tenant isolation is visible.** When viewing tenant-scoped data, the tenant is unmistakably indicated. Switching tenants is a deliberate, confirmed act. A 403 is rendered as a correct, expected boundary — never as a generic error toast.
9. **Degradation is designed.** Records vanishing after rights withdrawal, a stale cursor, a partial page, a conflicting-bytes ingest failure, an unreachable source, an expired artifact link — each has a specific, composed state. Generic spinners and red toasts are not acceptable for any of them.
10. **Colour never carries meaning alone.** WCAG 2.2 AA minimum; every status also has an icon and a text label. Full keyboard operation, visible focus, screen-reader-correct live regions for feed updates, and honoured `prefers-reduced-motion`.

### Visual direction

Dense professional tooling, not consumer SaaS. High information density with disciplined whitespace — the bid manager scans 200 rows before breakfast. Tabular numerals everywhere numbers align. A monospace face for identifiers, cursors, digests and locators; a clean grotesque for prose. Dark and light themes, both first-class (operators run dark, procurement officers often print). Motion only where it explains causality — a new feed row arriving, a diff expanding, a node changing state — never decorative. Restraint over expressiveness: the product's visual identity is *credibility*.

### Indian procurement context — non-negotiable specifics

- **All times IST (`+05:30`)**, rendered with the offset visible. Deadlines are legally operative moments; never show a bare local time and never silently convert.
- **Deadline countdown** is the most load-bearing number in the product. Treat crossing into <24h and <2h as distinct visual states.
- **INR** with Indian digit grouping (`₹12,34,567`) and lakh/crore where a procurement officer would use them. EMD amounts appear as `emd_inr`.
- **Hindi/English mixed content** must render correctly; do not assume ASCII. Devanagari-capable font stack, and never truncate mid-grapheme.
- **Working-day semantics.** Several origins are `working_days_only`. Freshness, lag and "no updates" states must account for weekends or they will read as outages every Saturday.
- Tender identifier formats to render as typed, copyable entities: `GEM/2025/B/6703910`, `2026_CPWD_810001_1`, `ocds-assam-2026-PWD-0042`, `IITK/EE/2026-27/18`.

### Recommended stack

React 19 + TypeScript strict, Vite, TanStack Router (URL state is the application state — cursors, versions, filters and tenant all live in the URL), TanStack Query (cursor pagination maps directly to infinite queries), TanStack Virtual (feed and BOQ tables), Tailwind v4 + Radix primitives or shadcn/ui as a base to be heavily restyled, Zod schemas generated from the contract and validated at the boundary, MSW for contract-faithful mocking, Playwright for the canonical-demonstration flow end to end. Deliberately **no** global client-side store: server state belongs to TanStack Query, UI state to URL and local component state.

Ship a `DESIGN.md` recording tokens, the four registers, status taxonomy, and locator rendering rules, derived from what you actually built.

---

## 7. Build order

1. **Contract client + Zod schemas + MSW mocks.** Nothing else starts until the payload shapes are typed and faked faithfully, including every error and every degraded state.
2. **Change feed + process detail + evidence inspector.** The spine. Proves the four registers work.
3. **Triage queue + amendment impact.** The commercial value. Proves persona A.
4. **Source topology + rights matrix.** Proves "any node, no code change".
5. **Partner/tenant admin + integration sandbox.** Proves persona B.
6. **Comparison, evaluation, delivery topology, exports.** Proves persona C.
7. **Optional bid workspace module**, flagged off by default.

---

## 8. Acceptance tests

The build is done when each of these passes against the live engine, not a mock.

1. **The canonical demonstration**, end to end: ingest the two BOQ versions, land in the triage queue, open the matched line, follow the locator to `Sheet2!A3:F3`, read both eligibility conditions, receive the amendment, see quantity 24→48 and 63→100 A with the SKU suggestion withdrawn, and reach a recorded go/no-go — all without leaving the application or seeing a raw JSON blob.
2. **Cold resume.** Clear all local state, load `/v1/snapshot`, resume from `high_water_cursor`, and show a UI state identical to one built by replaying the feed from cursor 0.
3. **Replay idempotency.** Deliver the same event twice; exactly one logical release is displayed, with no duplicate row and no flicker.
4. **Rights withdrawal.** Revoke `api_display` on an origin mid-session; affected records leave every view with a composed explanation, not an error. Restore it; they return.
5. **Tenant isolation.** Request another partner's tenant; the 403 renders as a designed boundary state, and no tenant-private value is ever visible in a network response for the wrong token.
6. **Abstention legibility.** Show a notice-only record with no poles/amps to someone who has not used the product. They must correctly explain, unprompted, why there is no SKU.
7. **Blocked hallucination.** Run an assessment where a model nominates a SKU that fails verification; `rejected_model_suggestion` is visible and understandable on the assessment surface.
8. **Short page.** Serve a page with fewer rows than `limit` while more remain; the UI continues paginating correctly and does not declare the feed exhausted.
9. **Duplicate line IDs.** Render the amended BOQ containing duplicate `L3`; the defect is flagged, nothing crashes, nothing is silently deduplicated.
10. **The clean-room test — the one that matters most.** An engineer who has read only the published contract and this document, with no access to the engine source, builds a working integration using the sandbox inside one developer-day. ADR 0001 is satisfied only if this passes.

---

## 9. Contract gap register

These are real limits of the engine today. **Do not work around them by inventing client-side data.** Design the full surface, degrade honestly, and file each gap against the backend.

| ID | Gap | UI consequence | Asked of the backend |
|---|---|---|---|
| G-1 | `/v1/tenders/{publisher_id}` ignores origin; colliding IDs across origins resolve to the highest cursor | Detail view must be keyed `(origin, publisher_id)`; the single-ID route is a convenience only | `GET /v1/tenders/{origin}/{publisher_id}` and an `origin` query parameter |
| G-2 | No artifact/document endpoint; bytes are stored but not served | Evidence inspector shows metadata and official lookup links, not rendered source | `GET /v1/artifacts/{sha256}` honouring `raw_export`, with range support |
| G-3 | Read-only API: no reviewer decisions, go/no-go, dismissals, snoozes or notes | Triage decisions have nowhere to persist | `POST /v1/decisions` keyed by tenant + release + line |
| G-4 | `compare`, `poll-status`, `evaluate`, `erp-sync`, partner/tenant creation and `revoke` are CLI-only | Operator screens cannot be live | HTTP equivalents under `/v1/ops/*` |
| G-5 | No server-side search, filter, sort or faceting on the feed | Client-side only; will not survive production volume | Query parameters for origin, family, buyer, deadline window, status, free text |
| G-6 | Fields are narrow: matching uses only `item`, `poles`, `amps`; no lots, no award data, no attachments list | Match explanations are thin; lot-level views cannot be built | Extended spec fields, lot entity, attachment manifest |
| G-7 | Pagination filters after fetching, so pages under-deliver | Never treat a short page as the end | Filter before limiting; return an explicit `has_more` |
| G-8 | No streaming — no SSE or WebSocket | Polling only; choose an interval that respects source `poll_interval_minutes` and shows "last synced" honestly | SSE on `/v1/changes` |
| G-9 | Dev server is loopback-only, single-threaded, no CORS, no rate limiting | Local development needs a proxy; do not design around a browser calling it directly in production | Production FastAPI deployment with CORS and auth headers |
| G-10 | `schema_version` is `1` everywhere with no negotiation mechanism | Validate and fail loudly on an unexpected version rather than rendering partially | Version negotiation policy and deprecation window |

---

## 10. Explicitly out of scope

No bid submission to any government portal. No CAPTCHA solving or any bot-detection bypass — removed from the product backlog on purpose. No scraping from the browser; all acquisition is server-side and budgeted. No storage or display of raw artifacts where `raw_export` is false. No cross-tenant aggregate analytics. No presentation of a model suggestion as a match unless the engine marked it verified. No invented confidence percentages — the engine does not produce them, and fabricating one would misrepresent a product whose entire thesis is calibrated honesty.
