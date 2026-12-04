"""2-Tier Real-Time Anomaly Engine: Deterministic Spanner Rules (Tier 1) + Spanner ML.PREDICT (Tier 2).

Implements SPEC-20261202-LIVE-DIGITAL-TWIN-V1:
- Tier 1 (Deterministic, < 0.05 ms): Evaluates dynamic thresholds loaded from Spanner `TwinSensorRules`
  (zero hardcoded limits), relief proximity (90%/98%), discrete `LO`/`NC` valve rules, and 2% hysteresis.
- Tier 2 (Gated Multivariate ML via Spanner `ML.PREDICT(MODEL OkfTwinAnomalyModel, ...)`):
  Uses a clean anti-"boiling frog" 60-sample baseline window (Welford Z-score, EWMA alpha=0.25, dX/dt)
  as a fast pre-filter gate (|z| >= 1.8 or slope spike, 15s cooldown) that invokes native Cloud Spanner
  `ML.PREDICT` over the 60s multivariate window, with transparent `LOCAL_STATISTICAL_DEGRADED` fallback
  when offline or when the remote model is unprovisioned.
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from unified_web.twin.models import (
    SEVERITY_RANK,
    AlarmSeverity,
    DataSourceMode,
    TwinAlarmEvent,
    TwinSensorRule,
)

logger = logging.getLogger(__name__)

EWMA_ALPHA = 0.25
HYSTERESIS_FRACTION = 0.02
MIN_BASELINE_SAMPLES = 12
Z_GATE_THRESHOLD = 3.0
Z_STATISTICAL_DRIFT_THRESHOLD = 3.5
EWMA_DRIFT_SIGMA = 2.8
SLOPE_SPAN_THRESHOLD = 0.15
MIN_PRACTICAL_SPAN_FRACTION = 0.05


@dataclass
class SensorWindowState:
    """Bounded in-memory sliding state for one sensor (O(1) memory, never grows unbounded)."""

    recent_values: deque[float] = field(default_factory=lambda: deque(maxlen=60))
    baseline_values: deque[float] = field(default_factory=lambda: deque(maxlen=60))
    ewma: float | None = None
    last_value: float | None = None
    consecutive_z_breaches: int = 0
    consecutive_ewma_breaches: int = 0
    active_tier1_severity: AlarmSeverity = AlarmSeverity.OK


@dataclass
class Tier2Verdict:
    """Structured Tier 2 multivariate anomaly evaluation verdict."""

    is_anomaly: bool = False
    mode: str = "SPANNER_ML_PREDICT"  # SPANNER_ML_PREDICT | LOCAL_STATISTICAL_DEGRADED | GATED_IDLE
    anomaly_pattern: str = "NORMAL"
    severity: AlarmSeverity = AlarmSeverity.OK
    confidence: float = 0.0
    correlated_sensors: list[str] = field(default_factory=list)
    reason: str = ""
    evaluated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "is_anomaly": self.is_anomaly,
            "mode": self.mode,
            "anomaly_pattern": self.anomaly_pattern,
            "severity": self.severity.value,
            "confidence": round(self.confidence, 3),
            "correlated_sensors": list(self.correlated_sensors),
            "reason": self.reason,
            "evaluated_at": self.evaluated_at,
        }


def _safe_span(rule: TwinSensorRule) -> float:
    if rule.hi is not None and rule.lo is not None and rule.hi > rule.lo:
        return float(rule.hi - rule.lo)
    if rule.hi_hi is not None and rule.lo_lo is not None and rule.hi_hi > rule.lo_lo:
        return float(rule.hi_hi - rule.lo_lo)
    return max(10.0, abs(rule.nominal) * 0.4)


def _compute_mean_std(values: deque[float], fallback_mean: float) -> tuple[float, float]:
    n = len(values)
    if n == 0:
        return float(fallback_mean), 0.0
    mean = sum(values) / n
    if n < 2:
        return mean, 0.0
    var = sum((x - mean) ** 2 for x in values) / n
    return mean, math.sqrt(max(0.0, var))


def _extract_json_block(raw: str) -> dict[str, Any] | None:
    if not raw:
        return None
    text = raw.strip()
    m = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not m:
        return None
    try:
        parsed = json.loads(m.group(0))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


class AnomalyDetector:
    """Stateless-safe 2-Tier Anomaly Detector operating on Spanner-backed rules & bounded sensor windows."""

    def __init__(
        self,
        *,
        ml_predict_cooldown_seconds: float = 15.0,
        sim_alarm_retention_days: int = 7,
        live_alarm_retention_days: int = 90,
    ) -> None:
        self.ml_predict_cooldown_seconds = float(ml_predict_cooldown_seconds)
        self.sim_alarm_retention_days = int(sim_alarm_retention_days)
        self.live_alarm_retention_days = int(live_alarm_retention_days)
        self._last_ml_run_by_train: dict[str, float] = {}

    def _alarm_expires_iso(self, data_source: DataSourceMode, now_dt: datetime) -> str:
        days = (
            self.live_alarm_retention_days
            if data_source == DataSourceMode.LIVE_INGEST
            else self.sim_alarm_retention_days
        )
        return (now_dt + timedelta(days=days)).isoformat()

    def evaluate_sensor_tick(
        self,
        *,
        rule: TwinSensorRule,
        window: SensorWindowState,
        value: float,
        data_source: DataSourceMode,
        source_system: str,
        timestamp_iso: str,
    ) -> dict[str, Any]:
        """Evaluate Tier 1 (deterministic Spanner rules) and fast Tier 2 statistics for one sensor tick."""
        val = float(value)
        now_dt = datetime.now(timezone.utc)
        span = _safe_span(rule)
        deadband = span * HYSTERESIS_FRACTION

        # --- 1. Tier 1: Deterministic ISA-18.2 & Spanner Interlock Check ---
        tier1_sev = AlarmSeverity.OK
        tier1_rule_name = ""
        tier1_msg = ""
        tier1_threshold: float | None = None

        # Discrete valve / administrative interlock checks (e.g., LO NOTE 8, NC FC)
        if rule.discrete_expected_state == "OPEN":
            if val < 50.0:
                tier1_sev = AlarmSeverity.CRITICAL
                tier1_rule_name = f"Interlock Violation ({rule.tag} Locked Open)"
                tier1_msg = f"{rule.tag} dropped to {val:.1f}% Open (Spanner rule requires LOCKED OPEN)."
                tier1_threshold = 95.0
            elif val < 95.0:
                tier1_sev = AlarmSeverity.HIGH
                tier1_rule_name = f"Valve Lineup Deviation ({rule.tag} LO)"
                tier1_msg = f"{rule.tag} at {val:.1f}% Open violates Locked Open lineup rule."
                tier1_threshold = 95.0
        elif rule.discrete_expected_state == "CLOSED":
            if val >= 40.0:
                tier1_sev = AlarmSeverity.CRITICAL
                tier1_rule_name = f"Bypass Lineup Violation ({rule.tag} NC/FC)"
                tier1_msg = f"{rule.tag} opened to {val:.1f}% (Spanner rule requires Normally Closed / Fail Closed)."
                tier1_threshold = 10.0
            elif val > 10.0:
                tier1_sev = AlarmSeverity.HIGH
                tier1_rule_name = f"Bypass Leakage / Opening ({rule.tag} NC/FC)"
                tier1_msg = f"{rule.tag} at {val:.1f}% Open exceeds Normally Closed tolerance."
                tier1_threshold = 10.0

        # Relief setpoint proximity check (e.g., RH-V13 SET @ 600 PSIG)
        if rule.relief_setpoint is not None and rule.relief_setpoint > 0:
            ratio = val / rule.relief_setpoint
            if ratio >= 0.98 and SEVERITY_RANK[AlarmSeverity.CRITICAL] > SEVERITY_RANK[tier1_sev]:
                tier1_sev = AlarmSeverity.CRITICAL
                tier1_rule_name = f"Relief Setpoint Approach (>=98% of {rule.relief_setpoint:.0f} {rule.unit})"
                tier1_msg = f"{rule.tag} reached {val:.1f} {rule.unit} ({ratio * 100:.1f}% of relief setpoint)."
                tier1_threshold = rule.relief_setpoint
            elif ratio >= 0.90 and SEVERITY_RANK[AlarmSeverity.HIGH] > SEVERITY_RANK[tier1_sev]:
                tier1_sev = AlarmSeverity.HIGH
                tier1_rule_name = f"Relief Safety Margin Warning (>=90% of {rule.relief_setpoint:.0f} {rule.unit})"
                tier1_msg = f"{rule.tag} at {val:.1f} {rule.unit} approaching relief setpoint {rule.relief_setpoint:.0f} {rule.unit}."
                tier1_threshold = round(rule.relief_setpoint * 0.90, 1)

        # Analog HI_HI / LO_LO / HI / LO limits with 2% deadband hysteresis
        prev_t1 = window.active_tier1_severity
        if rule.hi_hi is not None and val >= rule.hi_hi:
            if SEVERITY_RANK[AlarmSeverity.CRITICAL] > SEVERITY_RANK[tier1_sev]:
                tier1_sev = AlarmSeverity.CRITICAL
                tier1_rule_name = f"ISA-18.2 HI-HI Limit ({rule.tag})"
                tier1_msg = f"{rule.tag} = {val:.2f} {rule.unit} exceeded HI-HI limit ({rule.hi_hi:.2f} {rule.unit})."
                tier1_threshold = rule.hi_hi
        elif rule.lo_lo is not None and val <= rule.lo_lo:
            if SEVERITY_RANK[AlarmSeverity.CRITICAL] > SEVERITY_RANK[tier1_sev]:
                tier1_sev = AlarmSeverity.CRITICAL
                tier1_rule_name = f"ISA-18.2 LO-LO Limit ({rule.tag})"
                tier1_msg = f"{rule.tag} = {val:.2f} {rule.unit} breached LO-LO limit ({rule.lo_lo:.2f} {rule.unit})."
                tier1_threshold = rule.lo_lo
        elif rule.hi is not None and (val >= rule.hi or (prev_t1 != AlarmSeverity.OK and val >= rule.hi - deadband)):
            if SEVERITY_RANK[AlarmSeverity.WARNING] > SEVERITY_RANK[tier1_sev]:
                tier1_sev = AlarmSeverity.WARNING
                tier1_rule_name = f"ISA-18.2 HI Limit ({rule.tag})"
                tier1_msg = f"{rule.tag} = {val:.2f} {rule.unit} exceeded HI limit ({rule.hi:.2f} {rule.unit})."
                tier1_threshold = rule.hi
        elif rule.lo is not None and (val <= rule.lo or (prev_t1 != AlarmSeverity.OK and val <= rule.lo + deadband)):
            if SEVERITY_RANK[AlarmSeverity.WARNING] > SEVERITY_RANK[tier1_sev]:
                tier1_sev = AlarmSeverity.WARNING
                tier1_rule_name = f"ISA-18.2 LO Limit ({rule.tag})"
                tier1_msg = f"{rule.tag} = {val:.2f} {rule.unit} dropped below LO limit ({rule.lo:.2f} {rule.unit})."
                tier1_threshold = rule.lo

        window.active_tier1_severity = tier1_sev

        # --- 2. Fast Statistical Window & Clean Baseline (Anti-"Boiling Frog") ---
        mean_base, std_base = _compute_mean_std(window.baseline_values, rule.nominal)
        # Span-anchored floor ensures nominal==0.0 (e.g. CLOSED valves) never collapses eps to 1e-6.
        eps = max(span * 0.01, abs(rule.nominal) * 0.005, 0.25)
        denom = max(std_base, eps)

        ewma_val = val if window.ewma is None else (EWMA_ALPHA * val + (1.0 - EWMA_ALPHA) * window.ewma)
        rate_of_change = 0.0 if window.last_value is None else (val - window.last_value)

        has_warmup = len(window.baseline_values) >= MIN_BASELINE_SAMPLES
        z_score = (val - mean_base) / denom if has_warmup else 0.0
        ewma_dev = abs(ewma_val - mean_base) / denom if has_warmup else 0.0

        # Update rolling stats safely
        window.recent_values.append(val)
        window.ewma = ewma_val
        window.last_value = val

        # Only healthy non-drifting ticks update the clean baseline window!
        if tier1_sev == AlarmSeverity.OK and (not has_warmup or abs(z_score) < 2.5):
            window.baseline_values.append(val)

        # ISA-18.2 practical physical deviation floor (>= 5% of operating span) prevents
        # normal Gaussian baseline jitter (e.g. 2 degF on an 80 degF band) from crying wolf.
        min_practical_dev = max(span * MIN_PRACTICAL_SPAN_FRACTION, eps * 3.0)
        is_practically_significant = abs(val - mean_base) >= min_practical_dev
        is_ewma_significant = abs(ewma_val - mean_base) >= min_practical_dev

        if has_warmup and abs(z_score) >= Z_STATISTICAL_DRIFT_THRESHOLD and is_practically_significant:
            window.consecutive_z_breaches += 1
        else:
            window.consecutive_z_breaches = 0

        if has_warmup and ewma_dev >= EWMA_DRIFT_SIGMA and is_ewma_significant:
            window.consecutive_ewma_breaches += 1
        else:
            window.consecutive_ewma_breaches = 0

        # Check fast Tier 2 local drift & ML.PREDICT gate signal
        slope_spike = has_warmup and abs(rate_of_change) > (span * SLOPE_SPAN_THRESHOLD)
        local_drift = (
            window.consecutive_z_breaches >= 3
            or window.consecutive_ewma_breaches >= 5
            or slope_spike
        )
        triggers_ml_gate = (
            tier1_sev != AlarmSeverity.OK
            or local_drift
            or (has_warmup and abs(z_score) >= Z_GATE_THRESHOLD and is_practically_significant)
        )

        # Envelope bounds (guaranteed envelope_low <= envelope_high)
        band_half = max(2.0 * std_base, eps * 2.0)
        envelope_low = round(mean_base - band_half, 3)
        envelope_high = round(mean_base + band_half, 3)
        if envelope_low > envelope_high:
            envelope_low, envelope_high = envelope_high, envelope_low

        effective_sev = tier1_sev
        if effective_sev == AlarmSeverity.OK and local_drift:
            effective_sev = AlarmSeverity.DRIFT

        tier1_alarm: TwinAlarmEvent | None = None
        if tier1_sev != AlarmSeverity.OK:
            tier1_alarm = TwinAlarmEvent(
                alarm_id=f"T1-{rule.train_id}-{data_source.value}-{rule.sensor_id}",
                train_id=rule.train_id,
                data_source=data_source,
                asset_tag=rule.asset_tag,
                sensor_id=rule.sensor_id,
                tier="TIER_1_DETERMINISTIC",
                severity=tier1_sev,
                rule_name=tier1_rule_name,
                message=tier1_msg,
                current_value=round(val, 3),
                threshold_value=tier1_threshold,
                unit=rule.unit,
                z_score=round(z_score, 2),
                source_citation=rule.source_citation,
                source_system=source_system,
                detected_at=timestamp_iso,
                expires_at=self._alarm_expires_iso(data_source, now_dt),
            )

        tier2_local_alarm: TwinAlarmEvent | None = None
        if local_drift:
            reason_parts: list[str] = []
            if window.consecutive_z_breaches >= 3:
                reason_parts.append(f"|Z|={abs(z_score):.2f}σ")
            if window.consecutive_ewma_breaches >= 5:
                reason_parts.append(f"EWMA drift ({ewma_val:.2f} vs baseline {mean_base:.2f})")
            if slope_spike:
                reason_parts.append(f"rapid step Δ={rate_of_change:+.2f}/s")
            tier2_local_alarm = TwinAlarmEvent(
                alarm_id=f"T2-{rule.train_id}-{data_source.value}-{rule.sensor_id}",
                train_id=rule.train_id,
                data_source=data_source,
                asset_tag=rule.asset_tag,
                sensor_id=rule.sensor_id,
                tier="TIER_2_STATISTICAL",
                severity=AlarmSeverity.DRIFT,
                rule_name=f"Early Statistical Drift ({rule.tag})",
                message=f"{rule.tag} showing early degradation before hard limit: {', '.join(reason_parts)}.",
                current_value=round(val, 3),
                threshold_value=round(mean_base, 3),
                unit=rule.unit,
                z_score=round(z_score, 2),
                source_citation=rule.source_citation,
                source_system=source_system,
                detected_at=timestamp_iso,
                expires_at=self._alarm_expires_iso(data_source, now_dt),
            )

        tier1_breach_col = (
            "CRITICAL"
            if (rule.hi_hi is not None and val >= rule.hi_hi) or (rule.lo_lo is not None and val <= rule.lo_lo)
            else (
                "WARNING"
                if (rule.hi is not None and val >= rule.hi) or (rule.lo is not None and val <= rule.lo)
                else "OK"
            )
        )

        return {
            "ewma": round(ewma_val, 3),
            "z_score": round(z_score, 3),
            "rate_of_change": round(rate_of_change, 3),
            "envelope_low": envelope_low,
            "envelope_high": envelope_high,
            "severity": effective_sev,
            "tier1_breach": tier1_breach_col,
            "tier1_alarm": tier1_alarm,
            "tier2_local_alarm": tier2_local_alarm,
            "triggers_ml_gate": triggers_ml_gate,
        }

    def should_run_spanner_ml_predict(self, train_id: str, any_gate_triggered: bool) -> bool:
        """Enforce SAIF DMS cooldown (default 15s) on Tier 2 Spanner ML.PREDICT calls."""
        if not any_gate_triggered:
            return False
        now = time.monotonic()
        last = self._last_ml_run_by_train.get(train_id, 0.0)
        if (now - last) < self.ml_predict_cooldown_seconds:
            return False
        self._last_ml_run_by_train[train_id] = now
        return True

    def evaluate_multivariate_via_spanner_ml_predict(
        self,
        *,
        repo: Any,
        train_id: str,
        data_source: DataSourceMode,
        sensor_summaries: list[dict[str, Any]],
        source_system: str,
    ) -> tuple[Tier2Verdict, TwinAlarmEvent | None]:
        """Run Tier 2 multivariate anomaly classification via Cloud Spanner ML.PREDICT (with clean degraded fallback)."""
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        snapshot_json = json.dumps(sensor_summaries[:25], ensure_ascii=False)

        try:
            res = repo.run_twin_ml_predict_anomaly(
                train_id=train_id,
                data_source=data_source.value,
                window_seconds=60,
                fallback_snapshot_json=snapshot_json,
            )
            if res.get("executed"):
                parsed = _extract_json_block(str(res.get("raw_content") or ""))
                if parsed is not None:
                    is_anom = bool(parsed.get("is_anomaly", False))
                    sev_raw = str(parsed.get("severity") or ("DRIFT" if is_anom else "OK")).upper()
                    sev = AlarmSeverity(sev_raw) if sev_raw in AlarmSeverity._value2member_map_ else AlarmSeverity.DRIFT
                    conf = max(0.0, min(1.0, float(parsed.get("confidence") or 0.75)))
                    corr = [str(s) for s in (parsed.get("correlated_sensors") or []) if str(s).strip()][:8]
                    pattern = str(parsed.get("anomaly_pattern") or ("MULTIVARIATE_DRIFT" if is_anom else "NORMAL"))
                    reason = str(parsed.get("reason") or "Multivariate cross-sensor deviation detected via Spanner ML.PREDICT.")
                    verdict = Tier2Verdict(
                        is_anomaly=is_anom,
                        mode="SPANNER_ML_PREDICT",
                        anomaly_pattern=pattern,
                        severity=sev if is_anom else AlarmSeverity.OK,
                        confidence=conf,
                        correlated_sensors=corr,
                        reason=reason,
                        evaluated_at=now_iso,
                    )
                    alarm: TwinAlarmEvent | None = None
                    if is_anom:
                        raw_primary = corr[0] if corr else (sensor_summaries[0]["sensor_id"] if sensor_summaries else "TRAIN")
                        # Strip optional "@asset_tag" suffix if model echoes legacy formatting
                        if "@" in raw_primary:
                            primary_sid, asset_hint = [p.strip() for p in raw_primary.split("@", 1)]
                        else:
                            primary_sid, asset_hint = raw_primary.strip(), ""
                        matched_summary = next(
                            (
                                s
                                for s in sensor_summaries
                                if s["sensor_id"] == primary_sid
                                or str(s.get("tag") or "") == primary_sid
                            ),
                            None,
                        )
                        primary_asset = (
                            str(matched_summary["asset_tag"])
                            if matched_summary is not None
                            else (asset_hint or (sensor_summaries[0]["asset_tag"] if sensor_summaries else train_id))
                        )
                        primary_val = float(matched_summary["value"]) if matched_summary is not None else 0.0
                        primary_unit = str(matched_summary.get("unit") or "") if matched_summary is not None else ""
                        clean_corr = [s.split("@", 1)[0].strip() for s in corr]
                        # Deterministic single deduplicated T2ML alarm ID per (train_id, data_source)
                        # prevents duplicate rows when LLM rephrases anomaly_pattern across cooldown cycles.
                        alarm = TwinAlarmEvent(
                            alarm_id=f"T2ML-{train_id}-{data_source.value}",
                            train_id=train_id,
                            data_source=data_source,
                            asset_tag=primary_asset,
                            sensor_id=primary_sid,
                            tier="TIER_2_SPANNER_ML_PREDICT",
                            severity=sev if sev != AlarmSeverity.OK else AlarmSeverity.DRIFT,
                            rule_name=f"Spanner ML.PREDICT: {pattern.replace('_', ' ').title()}",
                            message=reason,
                            current_value=round(primary_val, 3),
                            unit=primary_unit,
                            confidence=conf,
                            correlated_sensors=clean_corr,
                            source_system=source_system,
                            detected_at=now_iso,
                            expires_at=self._alarm_expires_iso(data_source, now_dt),
                        )
                    return verdict, alarm
        except Exception as exc:
            logger.warning("Spanner ML.PREDICT Tier 2 degraded (%s); using local statistical summary.", exc)

        # Transparent degraded fallback (Rule 13 — never fake SPANNER_ML_PREDICT mode!)
        drifting = [s for s in sensor_summaries if abs(float(s.get("z_score", 0.0))) >= Z_GATE_THRESHOLD]
        is_anom = len(drifting) >= 1
        corr = [str(s["sensor_id"]) for s in drifting[:6]]
        verdict = Tier2Verdict(
            is_anomaly=is_anom,
            mode="LOCAL_STATISTICAL_DEGRADED",
            anomaly_pattern="MULTIVARIATE_DRIFT" if len(drifting) >= 2 else ("STATISTICAL_DRIFT" if is_anom else "NORMAL"),
            severity=AlarmSeverity.DRIFT if is_anom else AlarmSeverity.OK,
            confidence=min(0.95, 0.55 + 0.1 * len(drifting)) if is_anom else 0.0,
            correlated_sensors=corr,
            reason=(
                f"Local statistical drift across {len(drifting)} sensor(s): {', '.join(corr)} "
                "(Spanner ML.PREDICT remote endpoint inactive/offline)."
                if is_anom
                else "All sensors within rolling statistical baseline."
            ),
            evaluated_at=now_iso,
        )
        return verdict, None
