# Sayonyx tender engine

A local Python 3.12 reference implementation of the government tender feed. Start in this directory. The offline path requires Python's standard library. Make is optional.

    make test
    make demo
    python3 -m engine changes --after 1
    python3 -m engine changes --csv
    make serve

Read http://127.0.0.1:8765/v1/changes?after=0 in a second terminal. Records include a commit-order cursor, a release, its original source digest and the changed fields. Repeat the demo to check replay. The default DB is .local/tenders.sqlite. Supply --db PATH before the command to start an independent ledger. The server is a loopback-only development reader for the synthetic public stream.

## What the demo proves

The first synthetic CSV asks for 24 four-pole 63 A breakers. Its amendment requests 48 at 100 A and extends the deadline. The single demo SKU ceases to match. Each source revision commits its evidence bytes and event atomically. Duplicate bytes at the same revision have no effect; conflicting bytes, gaps and ambiguous matches surface explicitly. This first feed accepts one row per tender revision from one synthetic namespace.

## Run the official evidence check

Run make official with curl and Poppler's pdftotext installed. It downloads one historical IIT Kanpur-hosted GeM notice and its matching extension, ingests and replays both through a temporary ledger, and removes temporary files. The verified bid is GEM/2025/B/6703910; the initial deadline of 29 September 2025 at 18:00 is extended to 6 October 2025 at 18:00, interpreted in Asia/Kolkata. The offline fixtures (`fixtures/notice-excerpt.txt` and `fixtures/extension-excerpt.txt`) are factual transcriptions of the page-one headers; restricted source PDFs stay local and ephemeral. When the extension is ingested alone without the prior notice, the earlier deadline remains unknown (`null`). [Original notice PDF](https://www.iitk.ac.in/data/tender/file/GeM-Bidding-8374247-19-09-25.pdf) · [Extension PDF](https://www.iitk.ac.in/data/tender/file/extend-GeM-Bid-Finalization-6703910-30-09-25.pdf)

## Run the model experiment

The default assessment is a deterministic baseline. To try OpenRouter, set OPENROUTER_API_KEY and OPENROUTER_MODEL in your shell and run:

    python3 -m engine assess fixtures/catalogue.json --model

This opt-in path sends the item specification and supplied catalogue to the provider and may incur charges. Use the synthetic catalogue for the first run. Each model nomination must pass the same exact-field validation and unique-match check as the baseline. A model can abstain. The result addresses technical specification fit only. The provider test uses a mocked HTTP response. For assessments and CSV the default page contains up to 100 releases; use the last cursor with --after for subsequent pages.

## Continue in OpenCode

Open this directory in OpenCode and give it this first task:

> Read AGENTS.md and docs/NEXT.md. Run make test and make demo. Implement milestone 1 with the onboard-tender-source skill. Preserve the synthetic replay as a regression test.

The four repository skills are in .opencode/skills/. Project instructions use AGENTS.md. [OpenCode skills](https://opencode.ai/docs/skills/) · [OpenCode project instructions](https://opencode.ai/docs/instructions/)

## Project map

engine/sources.py parses source bytes. engine/ledger.py owns release identity, transactions, and cursors. engine/assess.py owns the baseline and model verifier. engine/__main__.py supplies the CLI and local HTTP entry points. tests/ exercises the contracts. docs/ contains the original plan, vocabulary, decisions and next milestones. The pilot ledger uses SQLite for zero-setup development. PostgreSQL, object storage, source rights, authenticated partner delivery and live polling belong to the commercial rollout.
