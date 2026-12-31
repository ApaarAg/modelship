# ADR 0002: PostgreSQL-Backed Durable Job Queue (`SKIP LOCKED`)

- **Status:** Accepted
- **Context:** In-process `ThreadPoolExecutor` jobs were lost on API restarts and could not coordinate across multiple workers.
- **Decision:** Persist jobs in `cp_background_jobs` and run independent `mship worker run` processes claiming jobs atomically with `SELECT ... FOR UPDATE SKIP LOCKED`, heartbeats, lease expiration recovery, and exponential-backoff retries.
- **Alternatives Considered:** Redis + Celery or RabbitMQ.
- **Consequences:** Zero extra broker infrastructure, transactional consistency with metadata/audit tables, and at-least-once execution (requiring idempotent handlers). Suitable for low-to-moderate heavy ML job volume rather than sub-10ms high-throughput messaging.
