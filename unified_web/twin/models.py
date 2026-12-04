"""Strict Pydantic v2 data contracts for the Live Digital Twin (SPEC-20261202-LIVE-DIGITAL-TWIN-V1)."""

from __future__ import annotations

import math
import re
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._:/\- ]{1,128}$")

ALLOWED_FAULT_SCENARIOS: tuple[str, ...] = (
    "normal",
    "pump_cavitation",
    "hx_tube_fouling",
    "overpressure_relief",
    "valve_interlock_violation",
    "cooling_loss",
    "filter_clogging",
)


class DataSourceMode(str, Enum):
    SIMULATED = "SIMULATED"
    LIVE_INGEST = "LIVE_INGEST"
    STALE = "STALE"


class AlarmSeverity(str, Enum):
    OK = "OK"
    DRIFT = "DRIFT"
    WARNING = "WARNING"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


SEVERITY_RANK: dict[AlarmSeverity, int] = {
    AlarmSeverity.OK: 0,
    AlarmSeverity.DRIFT: 1,
    AlarmSeverity.WARNING: 2,
    AlarmSeverity.HIGH: 3,
    AlarmSeverity.CRITICAL: 4,
}


class LimitSource(str, Enum):
    SPANNER_EXACT = "SPANNER_EXACT"
    CLASS_DERIVED = "CLASS_DERIVED"
    OPERATOR_OVERRIDE = "OPERATOR_OVERRIDE"


class TwinSensorRule(BaseModel):
    """Dynamic Tier 1 threshold & interlock rule persisted in Spanner TwinSensorRules."""

    train_id: str = Field(..., min_length=1, max_length=128)
    sensor_id: str = Field(..., min_length=1, max_length=128)
    asset_tag: str = Field(..., min_length=1, max_length=128)
    tag: str = Field(..., min_length=1, max_length=128)
    label: str = Field(..., min_length=1, max_length=256)
    unit: str = Field(default="", max_length=32)
    measurement_kind: str = Field(default="generic", max_length=32)
    nominal: float = Field(..., allow_inf_nan=False)
    lo_lo: float | None = Field(default=None, allow_inf_nan=False)
    lo: float | None = Field(default=None, allow_inf_nan=False)
    hi: float | None = Field(default=None, allow_inf_nan=False)
    hi_hi: float | None = Field(default=None, allow_inf_nan=False)
    relief_setpoint: float | None = Field(default=None, allow_inf_nan=False)
    discrete_expected_state: Literal["OPEN", "CLOSED"] | None = None
    limit_source: LimitSource = LimitSource.CLASS_DERIVED
    source_citation: str = Field(default="", max_length=512)
    updated_by: str = Field(default="system:grounding", max_length=256)
    updated_at: str = Field(default="", max_length=64)


class TwinRuleUpdateRequest(BaseModel):
    """Operator update to a dynamic Spanner TwinSensorRule (zero code redeploy required)."""

    train_id: str = Field(..., min_length=1, max_length=128)
    sensor_id: str = Field(..., min_length=1, max_length=128)
    nominal: float | None = Field(default=None, allow_inf_nan=False)
    lo_lo: float | None = Field(default=None, allow_inf_nan=False)
    lo: float | None = Field(default=None, allow_inf_nan=False)
    hi: float | None = Field(default=None, allow_inf_nan=False)
    hi_hi: float | None = Field(default=None, allow_inf_nan=False)
    relief_setpoint: float | None = Field(default=None, allow_inf_nan=False)
    discrete_expected_state: Literal["OPEN", "CLOSED"] | None = None

    @field_validator("train_id", "sensor_id")
    @classmethod
    def _validate_ids(cls, v: str) -> str:
        cleaned = v.strip()
        if not SAFE_ID_RE.match(cleaned):
            raise ValueError("Identifier contains invalid characters.")
        return cleaned


class TwinSchematicNode(BaseModel):
    entity_id: str
    tag: str
    name: str
    entity_type: str  # EQUIPMENT | PROCESS_BOUNDARY
    equipment_class: str = ""
    symbol_type: str  # HEAT_EXCHANGER | PUMP | VESSEL | FILTER | VALVE | FAN | BREAKER | BOUNDARY | ASSET
    unit: str = ""
    concept_id: str = ""
    has_conflict: bool = False
    x: float
    y: float
    layer: int = 0
    sensor_ids: list[str] = Field(default_factory=list)
    source_citations: list[str] = Field(default_factory=list)


class TwinSchematicEdge(BaseModel):
    edge_id: str
    source_tag: str
    target_tag: str
    stream_id: str = ""
    fluid_service: str = ""
    pressure_note: str = ""
    temperature_note: str = ""
    flow_note: str = ""
    is_recycle: bool = False
    source_concept_id: str = ""


class TwinTrainSummary(BaseModel):
    train_id: str
    display_name: str
    unit_name: str
    seed_tag: str
    is_featured: bool = False
    equipment_count: int = 0
    boundary_count: int = 0
    instrument_count: int = 0
    edge_count: int = 0
    conflict_count: int = 0


class TwinTopologyResponse(BaseModel):
    train_id: str
    display_name: str
    unit_name: str
    seed_tag: str
    layout_mode: Literal["DAG_PID", "ASSET_GRID"] = "DAG_PID"
    nodes: list[TwinSchematicNode] = Field(default_factory=list)
    edges: list[TwinSchematicEdge] = Field(default_factory=list)
    rules: list[TwinSensorRule] = Field(default_factory=list)
    truncated_node_count: int = 0
    coalesced_instrument_aliases: int = 0
    active_control: dict[str, Any] = Field(default_factory=dict)
    active_alarms: list[dict[str, Any]] = Field(default_factory=list)
    storage_status: str = "SPANNER_CONNECTED"
    tier2_mode: str = "SPANNER_ML_PREDICT"
    is_cached_degraded: bool = False
    as_of_timestamp: str = ""


class SensorReading(BaseModel):
    sensor_id: str
    tag: str
    asset_tag: str
    label: str
    value: float = Field(..., allow_inf_nan=False)
    unit: str = ""
    measurement_kind: str = "generic"
    nominal: float
    lo_lo: float | None = None
    lo: float | None = None
    hi: float | None = None
    hi_hi: float | None = None
    ewma: float
    z_score: float
    rate_of_change: float
    envelope_low: float
    envelope_high: float
    severity: AlarmSeverity = AlarmSeverity.OK
    tier1_breach: str = "OK"
    data_source: DataSourceMode = DataSourceMode.SIMULATED
    source_system: str = "in-process-simulator"
    limit_source: LimitSource = LimitSource.CLASS_DERIVED
    source_citation: str = ""
    timestamp: str


class TwinAlarmEvent(BaseModel):
    alarm_id: str
    train_id: str
    data_source: DataSourceMode
    asset_tag: str
    sensor_id: str
    tier: Literal["TIER_1_DETERMINISTIC", "TIER_2_SPANNER_ML_PREDICT", "TIER_2_STATISTICAL"]
    severity: AlarmSeverity
    rule_name: str
    message: str
    current_value: float
    threshold_value: float | None = None
    unit: str = ""
    z_score: float | None = None
    confidence: float | None = None
    correlated_sensors: list[str] = Field(default_factory=list)
    source_citation: str = ""
    source_system: str = "in-process-simulator"
    detected_at: str
    acknowledged: bool = False
    acknowledged_by: str | None = None
    acknowledged_at: str | None = None
    ack_note: str | None = None
    expires_at: str = ""


class TwinTickPayload(BaseModel):
    train_id: str
    tick_seq: int
    timestamp: str
    data_source_summary: DataSourceMode
    active_scenario: str
    scenario_intensity: float
    isolated_tags: list[str] = Field(default_factory=list)
    storage_status: str = "SPANNER_CONNECTED"
    tier2_mode: str = "SPANNER_ML_PREDICT"
    subscriber_count: int = 1
    assets: dict[str, dict[str, Any]] = Field(default_factory=dict)
    edges: dict[str, dict[str, Any]] = Field(default_factory=dict)
    sensors: list[SensorReading] = Field(default_factory=list)
    alarms: list[TwinAlarmEvent] = Field(default_factory=list)
    ml_verdict: dict[str, Any] | None = None


class FaultScenarioRequest(BaseModel):
    train_id: str = Field(..., min_length=1, max_length=128)
    scenario: str = Field(default="normal", max_length=64)
    intensity: float = Field(default=0.75, ge=0.2, le=1.0, allow_inf_nan=False)

    @field_validator("train_id")
    @classmethod
    def _validate_train(cls, v: str) -> str:
        cleaned = v.strip()
        if not SAFE_ID_RE.match(cleaned):
            raise ValueError("Invalid train_id.")
        return cleaned

    @field_validator("scenario")
    @classmethod
    def _validate_scenario(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if cleaned not in ALLOWED_FAULT_SCENARIOS:
            raise ValueError(
                f"Unsupported scenario '{cleaned}'. Allowed: {', '.join(ALLOWED_FAULT_SCENARIOS)}."
            )
        return cleaned


class WhatIfIsolationRequest(BaseModel):
    train_id: str = Field(..., min_length=1, max_length=128)
    asset_tag: str = Field(..., min_length=1, max_length=128)
    isolated: bool | None = None

    @field_validator("train_id", "asset_tag")
    @classmethod
    def _validate_fields(cls, v: str) -> str:
        cleaned = v.strip()
        if not SAFE_ID_RE.match(cleaned):
            raise ValueError("Invalid identifier.")
        return cleaned


class LiveTelemetrySample(BaseModel):
    asset_tag: str = Field(..., min_length=1, max_length=128)
    sensor_id: str = Field(..., min_length=1, max_length=128)
    value: float = Field(..., allow_inf_nan=False)
    unit: str = Field(default="", max_length=32)
    timestamp: str | None = Field(default=None, max_length=64)

    @field_validator("asset_tag", "sensor_id")
    @classmethod
    def _validate_tag(cls, v: str) -> str:
        cleaned = v.strip()
        if not SAFE_ID_RE.match(cleaned):
            raise ValueError("Invalid asset_tag or sensor_id.")
        return cleaned

    @field_validator("value")
    @classmethod
    def _finite_value(cls, v: float) -> float:
        if not math.isfinite(v):
            raise ValueError("Telemetry value must be finite.")
        return float(v)


class LiveTelemetryIngestRequest(BaseModel):
    train_id: str = Field(..., min_length=1, max_length=128)
    source_system: str = Field(default="external-scada", min_length=1, max_length=128)
    samples: list[LiveTelemetrySample] = Field(..., min_length=1, max_length=200)

    @field_validator("train_id")
    @classmethod
    def _validate_train(cls, v: str) -> str:
        cleaned = v.strip()
        if not SAFE_ID_RE.match(cleaned):
            raise ValueError("Invalid train_id.")
        return cleaned


class AlarmAckRequest(BaseModel):
    train_id: str = Field(..., min_length=1, max_length=128)
    data_source: DataSourceMode = DataSourceMode.SIMULATED
    ack_note: str = Field(default="", max_length=500)


class TwinDiagnoseRequest(BaseModel):
    train_id: str = Field(..., min_length=1, max_length=128)
    asset_tag: str = Field(default="", max_length=128)
    alarm_id: str = Field(default="", max_length=128)
    model: str | None = Field(default=None, max_length=64)
    question: str = Field(default="", max_length=1000)

    @field_validator("train_id")
    @classmethod
    def _validate_train(cls, v: str) -> str:
        cleaned = v.strip()
        if not SAFE_ID_RE.match(cleaned):
            raise ValueError("Invalid train_id.")
        return cleaned
