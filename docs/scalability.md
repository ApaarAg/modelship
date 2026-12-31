# ModelShip Scalability & Performance Characteristics

This document records verified local performance measurements, current architectural bottlenecks, and a realistic scaling roadmap.

---

## 1. Verified Local Measurements (Not Production Capacity)

Measured locally against Docker Compose (`capstons-control-plane-1` + `capstons-postgres-1`, `n=40`, `8` concurrent threads):

| Endpoint | Errors | Throughput | p50 Latency | p95 Latency | Notes |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `GET /health/ready` | `0` | `191.5 req/s` | `36.9 ms` | `54.9 ms` | Includes `SELECT 1` + schema inspection |
| `GET /v1/deployments` (auth) | `0` | `135.2 req/s` | `51.7 ms` | `87.7 ms` | Includes JWT verify, live DB user/session lookup, rate check |

*(These numbers reflect local Docker Desktop on Windows and are not production SLA guarantees.)*

---

## 2. Current Bottlenecks & Limitations

1. **Local / Shared POSIX Artifact Storage:**
   - `ArtifactStore` reads and writes under `MODELSHIP_CP_ARTIFACTS_DIR`. Multi-replica Control Plane or worker nodes must mount a shared POSIX volume (NFS/EFS) until an object-storage adapter (S3/GCS) is added.
2. **PostgreSQL Advisory-Lock Rate Limiting:**
   - `SlidingWindowRateLimiter` executes `DELETE` + `SELECT COUNT(*)` + `INSERT` per bucket under `pg_advisory_xact_lock(hashtext(:key))`. This is accurate across multiple Control Plane replicas, but high-QPS public traffic would eventually contend on PostgreSQL write IOPS.
3. **Single-Host Serving Orchestration:**
   - `DeploymentService` and `RollbackService` launch local Uvicorn or Docker Compose runtimes rather than scheduling across a multi-node orchestrator.
4. **MLflow SQLite Tracking:**
   - Default `MODELSHIP_MLFLOW_TRACKING_URI` uses local SQLite (`mlflow.db`), which suits single-node experimentation but requires a remote tracking server for distributed training teams.

---

## 3. Scaling Roadmap

```mermaid
flowchart LR
    V1["Current Architecture<br/>PG16 + Shared POSIX Disk +<br/>Multi-Worker SKIP LOCKED"] --> V2["Phase 2: Multi-Node<br/>Object Storage (S3/GCS) +<br/>Remote MLflow + Read Replicas"]
    V2 --> V3["Phase 3: High-Throughput<br/>Redis Rate Limiter +<br/>Autoscaled Serving Replicas"]
```

| Bottleneck | Current Solution | Next Scaling Step |
| :--- | :--- | :--- |
| **Artifacts** | Local/shared `MODELSHIP_CP_ARTIFACTS_DIR` | Object storage adapter (S3/GCS) behind `ArtifactStore` with local read-through cache |
| **Job Queue** | PostgreSQL `cp_background_jobs` (`SKIP LOCKED`) | Sufficient up to hundreds of jobs/min; partition or move to dedicated broker only if needed |
| **Rate Limiting** | `cp_rate_limit_events` + `pg_advisory_xact_lock` | Move hot counters to Redis/Valkey with Lua atomic sliding windows |
| **Inference** | Single-node ONNX Runtime container | Stateless horizontal replicas behind load balancer pulling signed packages from object storage |
