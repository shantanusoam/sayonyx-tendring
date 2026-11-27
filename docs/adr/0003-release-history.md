# 0003 · Preserve procurement history independently of partner state

**Proposed for pilot validation.** An overwrite-only tender row is cheaper to query, but cannot explain a late deadline correction, replay an amendment reliably, or reconstruct why a supplier saw an earlier SKU match.

Persist versioned procurement releases with evidence and source-specific observations. Deliver tenant-scoped match assessments separately. An ERP owns its opportunities and sales notes. Test the extra storage and read complexity with a historical reconstruction, an out-of-order replay and a permission withdrawal before adopting the schema as a public contract.
