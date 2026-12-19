"""Bounded-label Prometheus metrics for durable Control Plane background jobs."""

from __future__ import annotations

import threading
from collections import Counter

from modelship.monitor.metrics import _format_float, _format_labels, _sanitize_label

_ALLOWED_JOB_TYPES = frozenset({"candidate_gate_evaluation", "unknown"})
_ALLOWED_OUTCOMES = frozenset({"enqueued", "succeeded", "failed", "retried"})
_ALLOWED_RECOVERY_OUTCOMES = frozenset({"requeued", "failed"})


def _bound_job_type(job_type: str | None) -> str:
    cleaned = _sanitize_label(job_type, default="unknown")
    return cleaned if cleaned in _ALLOWED_JOB_TYPES else "unknown"


class JobMetricsRegistry:
    """Thread-safe Prometheus metrics accumulator for durable job queue & workers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs_total: Counter[tuple[str, str]] = Counter()
        self._retries_total: Counter[str] = Counter()
        self._lease_recoveries_total: Counter[str] = Counter()
        self._in_flight: int = 0
        self._queue_counts: dict[str, int] = {
            "QUEUED": 0,
            "RUNNING": 0,
            "SUCCEEDED": 0,
            "FAILED": 0,
        }
        self._queue_wait_sum: dict[str, float] = {}
        self._queue_wait_count: dict[str, int] = {}
        self._duration_sum: dict[str, float] = {}
        self._duration_count: dict[str, int] = {}

    def record_enqueued(self, job_type: str) -> None:
        jt = _bound_job_type(job_type)
        with self._lock:
            self._jobs_total[(jt, "enqueued")] += 1

    def record_started(self, job_type: str, *, queue_wait_seconds: float) -> None:
        jt = _bound_job_type(job_type)
        wait = max(0.0, float(queue_wait_seconds))
        with self._lock:
            self._in_flight += 1
            self._queue_wait_sum[jt] = self._queue_wait_sum.get(jt, 0.0) + wait
            self._queue_wait_count[jt] = self._queue_wait_count.get(jt, 0) + 1

    def record_finished(
        self,
        job_type: str,
        *,
        outcome: str,
        duration_seconds: float,
    ) -> None:
        jt = _bound_job_type(job_type)
        out = outcome if outcome in _ALLOWED_OUTCOMES else "failed"
        dur = max(0.0, float(duration_seconds))
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)
            self._jobs_total[(jt, out)] += 1
            if out == "retried":
                self._retries_total[jt] += 1
            self._duration_sum[jt] = self._duration_sum.get(jt, 0.0) + dur
            self._duration_count[jt] = self._duration_count.get(jt, 0) + 1

    def record_lease_recoveries(self, *, requeued: int, failed: int) -> None:
        with self._lock:
            if requeued > 0:
                self._lease_recoveries_total["requeued"] += int(requeued)
            if failed > 0:
                self._lease_recoveries_total["failed"] += int(failed)

    def update_queue_counts(self, counts: dict[str, int]) -> None:
        with self._lock:
            for key in ("QUEUED", "RUNNING", "SUCCEEDED", "FAILED"):
                if key in counts:
                    self._queue_counts[key] = int(counts[key])

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "jobs_total": dict(self._jobs_total),
                "retries_total": dict(self._retries_total),
                "lease_recoveries_total": dict(self._lease_recoveries_total),
                "in_flight": self._in_flight,
                "queue_counts": dict(self._queue_counts),
                "queue_wait_sum": dict(self._queue_wait_sum),
                "queue_wait_count": dict(self._queue_wait_count),
                "duration_sum": dict(self._duration_sum),
                "duration_count": dict(self._duration_count),
            }

    def format_prometheus(self) -> str:
        """Render durable job metrics in Prometheus text exposition format 0.0.4."""
        return format_prometheus_snapshot(self.snapshot())


def format_prometheus_snapshot(snap: dict[str, object]) -> str:
    """Render a job metrics snapshot dictionary in Prometheus text exposition format 0.0.4."""
    lines: list[str] = [
        "# HELP modelship_jobs_total Total durable background job lifecycle events.",
        "# TYPE modelship_jobs_total counter",
    ]
    jobs_total: dict[tuple[str, str], int] = snap["jobs_total"]  # type: ignore[assignment]
    for (jt, out), count in sorted(jobs_total.items()):
        lines.append(
            f"modelship_jobs_total{_format_labels({'job_type': jt, 'outcome': out})} {count}"
        )

    lines.extend(
        [
            "# HELP modelship_jobs_in_flight Number of durable jobs currently executing.",
            "# TYPE modelship_jobs_in_flight gauge",
            f"modelship_jobs_in_flight {snap['in_flight']}",
            "# HELP modelship_job_queue_depth Current durable job counts by status.",
            "# TYPE modelship_job_queue_depth gauge",
        ]
    )
    queue_counts: dict[str, int] = snap["queue_counts"]  # type: ignore[assignment]
    for st, val in sorted(queue_counts.items()):
        lines.append(f"modelship_job_queue_depth{_format_labels({'status': st})} {val}")

    lines.extend(
        [
            "# HELP modelship_job_retries_total Total durable job retry attempts scheduled.",
            "# TYPE modelship_job_retries_total counter",
        ]
    )
    retries_total: dict[str, int] = snap["retries_total"]  # type: ignore[assignment]
    for jt, count in sorted(retries_total.items()):
        lines.append(f"modelship_job_retries_total{_format_labels({'job_type': jt})} {count}")

    lines.extend(
        [
            "# HELP modelship_job_lease_recoveries_total Expired worker leases recovered.",
            "# TYPE modelship_job_lease_recoveries_total counter",
        ]
    )
    recoveries: dict[str, int] = snap["lease_recoveries_total"]  # type: ignore[assignment]
    for out in sorted(_ALLOWED_RECOVERY_OUTCOMES):
        lines.append(
            f"modelship_job_lease_recoveries_total{_format_labels({'outcome': out})} "
            f"{recoveries.get(out, 0)}"
        )

    lines.extend(
        [
            "# HELP modelship_job_queue_wait_seconds Cumulative job wait time before claim.",
            "# TYPE modelship_job_queue_wait_seconds summary",
        ]
    )
    wait_sum: dict[str, float] = snap["queue_wait_sum"]  # type: ignore[assignment]
    wait_cnt: dict[str, int] = snap["queue_wait_count"]  # type: ignore[assignment]
    for jt in sorted(wait_cnt):
        lbl = _format_labels({"job_type": jt})
        lines.append(f"modelship_job_queue_wait_seconds_sum{lbl} {_format_float(wait_sum[jt])}")
        lines.append(f"modelship_job_queue_wait_seconds_count{lbl} {wait_cnt[jt]}")

    lines.extend(
        [
            "# HELP modelship_job_duration_seconds Cumulative job execution duration.",
            "# TYPE modelship_job_duration_seconds summary",
        ]
    )
    dur_sum: dict[str, float] = snap["duration_sum"]  # type: ignore[assignment]
    dur_cnt: dict[str, int] = snap["duration_count"]  # type: ignore[assignment]
    for jt in sorted(dur_cnt):
        lbl = _format_labels({"job_type": jt})
        lines.append(f"modelship_job_duration_seconds_sum{lbl} {_format_float(dur_sum[jt])}")
        lines.append(f"modelship_job_duration_seconds_count{lbl} {dur_cnt[jt]}")

    return "\n".join(lines) + "\n"
