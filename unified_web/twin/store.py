"""Spanner-backed finite-TTL Telemetry, Sensor Rules, Control State & Alarm Store.

Implements SPEC-20261202-LIVE-DIGITAL-TWIN-V1:
- `TelemetryStateStore` protocol allows swapping Spanner/Memorystore cleanly in v2.
- Enforces strict `data_source` PK separation (`SIMULATED` vs `LIVE_INGEST`).
- Always persists BOTH `SIMULATED` (5s micro-batched, 24h tick TTL / 7d alarm TTL) and
  `LIVE_INGEST` (100% immediate, 30d tick TTL / 90d alarm TTL) with automatic Spanner TTL GC.
- Surfaces explicit `STORAGE_DEGRADED` status if Spanner writes transiently fail (Rule 13).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from unified_web.twin.models import DataSourceMode, TwinAlarmEvent, TwinSensorRule

logger = logging.getLogger(__name__)


class TelemetryStateStore(Protocol):
    """Protocol abstracting Digital Twin durable persistence for clean v2 extensibility."""

    @property
    def storage_status(self) -> str: ...

    def compute_sample_expires_at(self, data_source: DataSourceMode, recorded_at: datetime) -> datetime: ...
    def compute_alarm_expires_at(self, data_source: DataSourceMode, detected_at: datetime) -> datetime: ...
    def record_simulated_samples(self, train_id: str, rows: list[dict[str, Any]]) -> int: ...
    def record_live_samples(self, rows: list[dict[str, Any]]) -> int: ...
    def flush_pending(self, *, force: bool = False) -> int: ...
    def query_history(
        self,
        *,
        train_id: str,
        sensor_id: str,
        data_source: DataSourceMode,
        window: str,
        limit: int = 240,
    ) -> list[dict[str, Any]]: ...
    def save_alarm(self, alarm: TwinAlarmEvent) -> None: ...
    def list_alarms(
        self,
        *,
        train_id: str,
        data_source: DataSourceMode | None = None,
        include_acknowledged: bool = True,
        limit: int = 100,
    ) -> list[dict[str, Any]]: ...
    def save_control_state(
        self,
        train_id: str,
        *,
        scenario: str,
        intensity: float,
        isolated_tags: list[str],
        updated_by: str,
    ) -> dict[str, Any]: ...
    def load_control_state(self, train_id: str) -> dict[str, Any] | None: ...
    def save_sensor_rule(self, rule: TwinSensorRule) -> None: ...


WINDOW_TO_TIMEDELTA: dict[str, timedelta] = {
    "60s": timedelta(seconds=90),
    "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
}


class SpannerTelemetryStore:
    """Durable finite-TTL Cloud Spanner store (works with both live Spanner & in-memory repo mirror)."""

    def __init__(
        self,
        repo: Any,
        *,
        sim_retention_hours: int | None = None,
        live_retention_days: int | None = None,
        sim_alarm_retention_days: int | None = None,
        live_alarm_retention_days: int | None = None,
        sim_persist_interval_seconds: float | None = None,
        max_pending_rows: int = 500,
    ) -> None:
        self.repo = repo
        self.sim_retention_hours = int(
            sim_retention_hours
            if sim_retention_hours is not None
            else os.getenv("TWIN_SIM_RETENTION_HOURS", "24")
        )
        self.live_retention_days = int(
            live_retention_days
            if live_retention_days is not None
            else os.getenv("TWIN_LIVE_RETENTION_DAYS", "30")
        )
        self.sim_alarm_retention_days = int(
            sim_alarm_retention_days
            if sim_alarm_retention_days is not None
            else os.getenv("TWIN_SIM_ALARM_RETENTION_DAYS", "7")
        )
        self.live_alarm_retention_days = int(
            live_alarm_retention_days
            if live_alarm_retention_days is not None
            else os.getenv("TWIN_LIVE_ALARM_RETENTION_DAYS", "90")
        )
        self.sim_persist_interval_seconds = float(
            sim_persist_interval_seconds
            if sim_persist_interval_seconds is not None
            else os.getenv("TWIN_SIM_PERSIST_INTERVAL_SECONDS", "5")
        )

        self._lock = threading.RLock()
        self._pending_sim_rows: deque[dict[str, Any]] = deque(maxlen=max_pending_rows)
        self._last_sim_capture_by_train: dict[str, float] = {}
        self._last_flush_monotonic: float = 0.0
        self._schema_checked = False
        self._storage_status = "IN_MEMORY_MIRROR" if getattr(repo, "use_in_memory", False) else "SPANNER_CONNECTED"

    @property
    def storage_status(self) -> str:
        return self._storage_status

    def _ensure_schema_once(self) -> None:
        if self._schema_checked:
            return
        with self._lock:
            if self._schema_checked:
                return
            self._schema_checked = True
            if getattr(self.repo, "use_in_memory", False):
                return
            try:
                self.repo.ensure_twin_schema(include_remote_model=True)
            except Exception as exc:
                logger.warning("Spanner Twin DDL ensure_twin_schema warning: %s", exc)

    def compute_sample_expires_at(self, data_source: DataSourceMode, recorded_at: datetime) -> datetime:
        if data_source == DataSourceMode.LIVE_INGEST:
            return recorded_at + timedelta(days=max(1, self.live_retention_days))
        return recorded_at + timedelta(hours=max(1, self.sim_retention_hours))

    def compute_alarm_expires_at(self, data_source: DataSourceMode, detected_at: datetime) -> datetime:
        if data_source == DataSourceMode.LIVE_INGEST:
            return detected_at + timedelta(days=max(1, self.live_alarm_retention_days))
        return detected_at + timedelta(days=max(1, self.sim_alarm_retention_days))

    def record_simulated_samples(self, train_id: str, rows: list[dict[str, Any]]) -> int:
        """Queue simulated ticks unconditionally on the 5s micro-batch cadence (no disable toggle)."""
        if not rows:
            return 0
        now_mono = time.monotonic()
        with self._lock:
            last_cap = self._last_sim_capture_by_train.get(train_id, 0.0)
            if self.sim_persist_interval_seconds > 0 and (now_mono - last_cap) < self.sim_persist_interval_seconds:
                return 0
            self._last_sim_capture_by_train[train_id] = now_mono
            now_dt = datetime.now(timezone.utc)
            exp_dt = self.compute_sample_expires_at(DataSourceMode.SIMULATED, now_dt)
            for r in rows:
                item = dict(r)
                item["data_source"] = DataSourceMode.SIMULATED.value
                item["source_system"] = "in-process-simulator"
                item["ingested_by"] = "system:simulator"
                item.setdefault("recorded_at", now_dt)
                item["expires_at"] = exp_dt
                self._pending_sim_rows.append(item)
        return self.flush_pending(force=True)

    def record_live_samples(self, rows: list[dict[str, Any]]) -> int:
        """Persist 100% of external LIVE_INGEST samples immediately with 30d TTL."""
        if not rows:
            return 0
        self._ensure_schema_once()
        now_dt = datetime.now(timezone.utc)
        prepared: list[dict[str, Any]] = []
        for r in rows:
            rec_raw = r.get("recorded_at")
            if isinstance(rec_raw, datetime):
                rec_dt = rec_raw
            elif rec_raw:
                try:
                    rec_dt = datetime.fromisoformat(str(rec_raw).replace("Z", "+00:00"))
                except Exception:
                    rec_dt = now_dt
            else:
                rec_dt = now_dt
            item = dict(r)
            item["data_source"] = DataSourceMode.LIVE_INGEST.value
            item["recorded_at"] = rec_dt
            item["expires_at"] = self.compute_sample_expires_at(DataSourceMode.LIVE_INGEST, rec_dt)
            prepared.append(item)

        try:
            written = self.repo.write_twin_telemetry_batch(prepared)
            self._storage_status = (
                "IN_MEMORY_MIRROR" if getattr(self.repo, "use_in_memory", False) else "SPANNER_CONNECTED"
            )
            return int(written)
        except Exception as exc:
            logger.warning("Spanner LIVE_INGEST telemetry write degraded: %s", exc)
            self._storage_status = "STORAGE_DEGRADED"
            return 0

    def flush_pending(self, *, force: bool = False) -> int:
        """Flush buffered SIMULATED micro-batch to Spanner without blocking live SSE on failure."""
        with self._lock:
            if not self._pending_sim_rows:
                return 0
            now_mono = time.monotonic()
            if not force and (now_mono - self._last_flush_monotonic) < max(1.0, self.sim_persist_interval_seconds):
                return 0
            batch = list(self._pending_sim_rows)
            self._pending_sim_rows.clear()
            self._last_flush_monotonic = now_mono

        self._ensure_schema_once()
        try:
            written = self.repo.write_twin_telemetry_batch(batch)
            self._storage_status = (
                "IN_MEMORY_MIRROR" if getattr(self.repo, "use_in_memory", False) else "SPANNER_CONNECTED"
            )
            return int(written)
        except Exception as exc:
            logger.warning("Spanner SIMULATED micro-batch flush degraded (%s); live stream unaffected.", exc)
            self._storage_status = "STORAGE_DEGRADED"
            return 0

    def query_history(
        self,
        *,
        train_id: str,
        sensor_id: str,
        data_source: DataSourceMode,
        window: str,
        limit: int = 240,
    ) -> list[dict[str, Any]]:
        delta = WINDOW_TO_TIMEDELTA.get(window, timedelta(minutes=15))
        since_dt = datetime.now(timezone.utc) - delta
        try:
            return self.repo.query_twin_telemetry_history(
                train_id=train_id,
                sensor_id=sensor_id,
                data_source=data_source.value,
                since_dt=since_dt,
                limit=limit,
            )
        except Exception as exc:
            logger.warning("Spanner telemetry history query degraded (%s).", exc)
            self._storage_status = "STORAGE_DEGRADED"
            return []

    def save_alarm(self, alarm: TwinAlarmEvent) -> None:
        self._ensure_schema_once()
        payload = alarm.model_dump(mode="json")
        if not payload.get("expires_at"):
            now_dt = datetime.now(timezone.utc)
            payload["expires_at"] = self.compute_alarm_expires_at(alarm.data_source, now_dt).isoformat()
        try:
            self.repo.upsert_twin_alarm_event(payload)
            self._storage_status = (
                "IN_MEMORY_MIRROR" if getattr(self.repo, "use_in_memory", False) else "SPANNER_CONNECTED"
            )
        except Exception as exc:
            logger.warning("Spanner TwinAlarmEvents write degraded (%s).", exc)
            self._storage_status = "STORAGE_DEGRADED"

    def list_alarms(
        self,
        *,
        train_id: str,
        data_source: DataSourceMode | None = None,
        include_acknowledged: bool = True,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        try:
            return self.repo.list_twin_alarm_events(
                train_id=train_id,
                data_source=data_source.value if data_source else None,
                include_acknowledged=include_acknowledged,
                limit=limit,
            )
        except Exception as exc:
            logger.warning("Spanner TwinAlarmEvents list degraded (%s).", exc)
            self._storage_status = "STORAGE_DEGRADED"
            return []

    def clear_unacknowledged_simulated_alarms(self, train_id: str) -> int:
        """Delete unacknowledged SIMULATED alarm rows in Spanner on scenario switch / Reset Nominal."""
        try:
            if hasattr(self.repo, "delete_unacknowledged_simulated_alarms"):
                return int(self.repo.delete_unacknowledged_simulated_alarms(train_id))
            return 0
        except Exception as exc:
            logger.warning("Spanner TwinAlarmEvents clear simulated degraded (%s).", exc)
            return 0

    def save_control_state(
        self,
        train_id: str,
        *,
        scenario: str,
        intensity: float,
        isolated_tags: list[str],
        updated_by: str,
    ) -> dict[str, Any]:
        self._ensure_schema_once()
        try:
            return self.repo.upsert_twin_control_state(
                train_id,
                scenario=scenario,
                intensity=intensity,
                isolated_tags=isolated_tags,
                updated_by=updated_by,
            )
        except Exception as exc:
            logger.warning("Spanner TwinControlState write degraded (%s).", exc)
            self._storage_status = "STORAGE_DEGRADED"
            return {
                "train_id": train_id,
                "scenario": scenario,
                "intensity": intensity,
                "isolated_tags": list(isolated_tags),
                "updated_by": updated_by,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }

    def load_control_state(self, train_id: str) -> dict[str, Any] | None:
        try:
            return self.repo.get_twin_control_state(train_id)
        except Exception as exc:
            logger.warning("Spanner TwinControlState read degraded (%s).", exc)
            return None

    def save_sensor_rule(self, rule: TwinSensorRule) -> None:
        self._ensure_schema_once()
        try:
            self.repo.upsert_twin_sensor_rules(rule.train_id, [rule.model_dump(mode="json")])
        except Exception as exc:
            logger.warning("Spanner TwinSensorRules write degraded (%s).", exc)
            self._storage_status = "STORAGE_DEGRADED"
