# Working in the Sayonyx engine

Build an ERP-independent tender intelligence feed. Keep extraction, comparison and model assessments inspectable. The current executable contract is described in README.md. The larger plan in docs/Sayonyx-Tender-Engineering-Plan.md describes future capability.

1. Read docs/NEXT.md to identify the next dependency. Consult docs/GLOSSARY.md for procurement vocabulary.
2. Run make test and make demo. Select the relevant skill in .opencode/skills.
3. Keep network acquisition outside pure parsers. Every release must be replayable and traceable. Distinguish publisher claims, derived changes and supplier-specific assessments.
4. Extend existing entry points. Add a regression fixture when a new case changes identity, evidence, delivery or model behaviour.
5. Run tests and exercise the changed command. Describe exactly which source, fixture, provider and delivery path were verified. Keep demo data, credentials and generated state out of commits.
