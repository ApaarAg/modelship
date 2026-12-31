# ADR 0004: Shared PostgreSQL Rate Limiting and DB-Backed Job Metrics

- **Status:** Accepted
- **Context:** In-memory rate limits and in-memory worker Prometheus counters diverge across multiple Control Plane or worker replicas.
- **Decision:** Store sliding-window events in `cp_rate_limit_events` guarded by `pg_advisory_xact_lock(hashtext(:key))` (failing closed `HTTP 503` on DB outage), and compute `GET /v1/jobs/metrics` directly from `cp_jobs` and `cp_job_metric_counters`.
- **Alternatives Considered:** Introducing Redis exclusively for rate limiting and metrics aggregation.
- **Consequences:** Multi-replica correctness with zero new infrastructure dependencies, trading higher-QPS Redis speed for PostgreSQL transactional consistency.
