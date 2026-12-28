# Sample Architecture Proposal: Multi-Region API Token Migration

## Objective
Migrate session authentication for a customer-facing API from opaque stateful Redis sessions to short-lived signed JWT access tokens (15-minute TTL) paired with rotating refresh tokens stored in PostgreSQL.

## Current Baseline
- Single-region Redis cluster handles ~18,000 auth lookups/second at p99 = 4 ms.
- Immediate token revocation takes < 1 second via `DEL session:<id>`.
- Planned expansion to a second cloud region introduces ~65 ms cross-region RTT for every synchronous Redis lookup.

## Proposed Design
1. **Access Tokens (Stateless JWT, EdDSA):** Signed by a central KMS-backed key rotated every 30 days; public JWKS cached at API gateways for 10 minutes.
2. **Refresh Tokens (Stateful PostgreSQL):** Single-use rotating refresh tokens with reuse detection (revoking the entire token family if a spent token is replayed).
3. **Emergency Revocation:** Maintain a lightweight deny-list bloom/set pushed via pub-sub to regional gateways for high-severity account lockouts.
4. **Rollout Plan (4 Weeks):**
   - Week 1: Deploy dual-validation middleware (accept both legacy Redis sessions and JWTs).
   - Week 2: Issue JWTs for 10% canary traffic; monitor p99 latency, 401 spikes, and refresh contention.
   - Week 3: Ramp to 100% issuance; keep Redis fallback active.
   - Week 4: Retire synchronous Redis lookup path after 7 days of zero fallback hits.

## Known Constraints & Open Questions
- Must preserve immediate (< 60s) account suspension for compromised credentials.
- Mobile clients frequently experience flaky networks and concurrent background refresh calls (risk of false-positive reuse revocation).
- Zero planned downtime; rollback must complete in under 5 minutes if error budgets burn.
- Engineering capacity: 2 backend engineers, 1 SRE, no dedicated security team review scheduled yet.
