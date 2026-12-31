# ADR 0003: Ed25519 Signed Receipts and Server-Side Separation of Duties

- **Status:** Accepted
- **Context:** Client-supplied actor IDs and unsigned model packages allow privilege bypass or silent tampering between training and serving.
- **Decision:** Serialize releases to canonical float-free `ReleaseReceipt` JSON signed with Ed25519 (`TrustPolicy` supporting active/retired/revoked keys), and bind approval/rollback identities strictly from the authenticated server JWT + live DB session (`requested_by != approved_by` in `team` mode).
- **Alternatives Considered:** Unsigned database flags or trusting client-submitted actor headers.
- **Consequences:** Strong cryptographic provenance and tamper-evident release governance, requiring explicit key management (`trust_policy.json`) in production.
