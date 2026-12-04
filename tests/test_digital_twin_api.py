"""Unit & Hypothesis Property-Based Tests for Live Digital Twin FastAPI Endpoints (Steps 2 & 3)."""

from __future__ import annotations

import base64
import json

from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from tests.test_digital_twin_engine import _build_synthetic_repo
from unified_web.server import create_unified_app


def _make_client() -> TestClient:
    repo = _build_synthetic_repo(include_edges=True)
    app = create_unified_app(repo=repo)
    return TestClient(app)


def test_healthz_and_models_expose_twin_hydrogen_default() -> None:
    client = _make_client()
    hz = client.get("/healthz")
    assert hz.status_code == 200
    body = hz.json()
    assert body["defaults"]["twin"] == "gemini-4-hydrogen"
    assert body["digital_twin"]["status"] == "ready"
    assert body["digital_twin"]["mode"] == "A+C_HYBRID_SPANNER_TTL"

    mc = client.get("/api/models")
    assert mc.status_code == 200
    mbody = mc.json()
    assert mbody["defaults"]["twin"] == "gemini-4-hydrogen"
    ids = {m["id"] for m in mbody["allowed_models"]}
    assert ids == {"gemini-4-carbon", "gemini-4-hydrogen", "gemini-4-argon", "gemini-4-neon"}


def test_twin_trains_topology_rules_and_degraded_spanner_handling() -> None:
    client = _make_client()
    r_trains = client.get("/api/twin/trains")
    assert r_trains.status_code == 200
    tbody = r_trains.json()
    assert tbody["default_model"] == "gemini-4-hydrogen"
    assert tbody["default_thinking_level"] == "MEDIUM"
    assert tbody["fallback_model"] == "gemini-4-hydrogen"
    assert tbody["fallback_thinking_level"] == "LOW"
    assert any(t["train_id"] == "rhr-loop-a" for t in tbody["trains"])

    r_topo = client.get("/api/twin/topology", params={"train_id": "rhr-loop-a"})
    assert r_topo.status_code == 200
    topo = r_topo.json()
    assert topo["layout_mode"] == "DAG_PID"
    assert len(topo["nodes"]) == 3
    assert len(topo["rules"]) >= 3

    # Unknown train returns 404
    r_404 = client.get("/api/twin/topology", params={"train_id": "NON-EXISTENT-UNIT-999"})
    assert r_404.status_code == 404

    # Plant-wide asset search discovers assets across all Spanner units + attached instruments
    r_srch = client.get("/api/twin/assets/search", params={"q": "BOILER"})
    assert r_srch.status_code == 200
    sbody = r_srch.json()
    assert sbody["count"] >= 1
    assert sbody["assets"][0]["tag"] == "BOILER-MAIN"
    r_srch_inst = client.get("/api/twin/assets/search", params={"q": "TI 608"})
    assert r_srch_inst.status_code == 200
    assert any(a["tag"] == "RH-E-9A" for a in r_srch_inst.json()["assets"])
    r_srch_empty = client.get("/api/twin/assets/search", params={"q": ""})
    assert r_srch_empty.status_code == 200
    assert r_srch_empty.json()["assets"] == []

    # Dynamic rule update persisted in Spanner TwinSensorRules
    sid = topo["rules"][0]["sensor_id"]
    r_put = client.put(
        "/api/twin/rules",
        json={"train_id": "rhr-loop-a", "sensor_id": sid, "hi": 475.0, "hi_hi": 550.0},
    )
    assert r_put.status_code == 200
    assert r_put.json()["limit_source"] == "OPERATOR_OVERRIDE"
    assert r_put.json()["hi"] == 475.0

    # Simulate Spanner outage with cold cache -> explicit 503 UPSTREAM_UNAVAILABLE_DEGRADED
    class _BrokenRepo:
        instance_id = "broken"
        database_id = "broken"
        native_embedding_mode = "client_sdk"
        use_in_memory = False

        def get_twin_physical_graph_snapshot(self):
            raise RuntimeError("Simulated Spanner outage")

    broken_app = create_unified_app(repo=_BrokenRepo())  # type: ignore[arg-type]
    broken_client = TestClient(broken_app)
    r_503 = broken_client.get("/api/twin/topology", params={"train_id": "rhr-loop-a"})
    assert r_503.status_code == 503
    assert r_503.json()["status"] == "UPSTREAM_UNAVAILABLE_DEGRADED"


def test_twin_sse_stream_scenario_what_if_ingest_history_and_alarm_ack() -> None:
    client = _make_client()

    # 1. Stream 2 SSE ticks cleanly
    with client.stream(
        "GET",
        "/api/twin/stream",
        params={"train_id": "rhr-loop-a", "interval_ms": 500, "max_ticks": 2},
    ) as resp:
        assert resp.status_code == 200
        assert resp.headers.get("x-accel-buffering") == "no"
        raw = "".join(resp.iter_text())
    assert "event: tick" in raw
    assert '"data_source_summary": "SIMULATED"' in raw

    # 2. Fault scenario with X-Idempotency-Key deduplication
    r_scen1 = client.post(
        "/api/twin/scenario",
        headers={"X-Idempotency-Key": "scen-idem-1"},
        json={"train_id": "rhr-loop-a", "scenario": "overpressure_relief", "intensity": 0.9},
    )
    assert r_scen1.status_code == 200
    assert r_scen1.json()["scenario"] == "overpressure_relief"
    r_scen2 = client.post(
        "/api/twin/scenario",
        headers={"X-Idempotency-Key": "scen-idem-1"},
        json={"train_id": "rhr-loop-a", "scenario": "normal", "intensity": 0.5},
    )
    assert r_scen2.status_code == 200
    assert r_scen2.json()["scenario"] == "overpressure_relief"

    # 3. What-If Isolation + 2-hop Spanner GQL blast radius
    r_iso = client.post(
        "/api/twin/what-if/isolate",
        json={"train_id": "rhr-loop-a", "asset_tag": "RH-E-9A", "isolated": True},
    )
    assert r_iso.status_code == 200
    iso_body = r_iso.json()
    assert iso_body["isolated"] is True
    assert "RH-E-9A" in iso_body["isolated_tags"]
    assert len(iso_body["on_canvas_impacted"]) >= 1

    # 4. Mode C External Live Ingest (Pub/Sub base64 push envelope) -> 202 Accepted
    inner = {
        "train_id": "rhr-loop-a",
        "source_system": "opcua-gateway-01",
        "samples": [{"asset_tag": "RH-P-8A", "sensor_id": "RH-PI-2425-A", "value": 596.0, "unit": "PSIG"}],
    }
    pubsub_payload = {"message": {"data": base64.b64encode(json.dumps(inner).encode()).decode()}}
    r_ing = client.post("/api/twin/telemetry", json=pubsub_payload)
    assert r_ing.status_code == 202
    ing_body = r_ing.json()
    assert ing_body["accepted_count"] == 1
    assert ing_body["data_source"] == "LIVE_INGEST"
    assert len(ing_body["triggered_alarms"]) >= 1
    alarm_id = ing_body["triggered_alarms"][0]["alarm_id"]

    # 5. Historical trend query isolates LIVE_INGEST cleanly
    r_hist = client.get(
        "/api/twin/history",
        params={
            "train_id": "rhr-loop-a",
            "sensor_id": "RH-PI-2425-A",
            "window": "15m",
            "data_source": "LIVE_INGEST",
        },
    )
    assert r_hist.status_code == 200
    assert r_hist.json()["point_count"] == 1
    assert r_hist.json()["points"][0]["value"] == 596.0

    # 6. Operator ISA-18.2 Alarm Acknowledge
    r_ack = client.post(
        f"/api/twin/alarms/{alarm_id}/ack",
        json={"train_id": "rhr-loop-a", "data_source": "LIVE_INGEST", "ack_note": "Verified on control board"},
    )
    assert r_ack.status_code == 200
    ack_body = r_ack.json()
    assert ack_body["acknowledged"] is True
    assert ack_body["ack_note"] == "Verified on control board"
    assert ack_body["acknowledged_by"]


def test_twin_diagnose_validates_model_and_enforces_saif_dms_cooldown() -> None:
    client = _make_client()
    # Invalid model rejected with 400 (note: consumes cooldown only after check, or check invalid model first)
    r_bad = client.post(
        "/api/twin/diagnose/stream",
        json={"train_id": "rhr-loop-a", "asset_tag": "RH-E-9A", "model": "gpt-99-invalid"},
    )
    assert r_bad.status_code == 400

    # Second immediate call within 10s hits SAIF DMS 429 cooldown!
    r_cd = client.post(
        "/api/twin/diagnose/stream",
        json={"train_id": "rhr-loop-a", "asset_tag": "RH-E-9A", "model": "gemini-4-hydrogen"},
    )
    assert r_cd.status_code == 429
    assert "cooldown" in r_cd.json()["detail"].lower()


# =============================================================================
# Hypothesis Property-Based Tests (API Input Fuzzing & Idempotency)
# =============================================================================


@settings(max_examples=25, deadline=None)
@given(
    bad_scenario=st.text(min_size=1, max_size=40).filter(
        lambda s: s.strip().lower()
        not in {
            "normal",
            "pump_cavitation",
            "hx_tube_fouling",
            "overpressure_relief",
            "valve_interlock_violation",
            "cooling_loss",
            "filter_clogging",
        }
    ),
    bad_intensity=st.one_of(
        st.floats(max_value=0.19, allow_nan=False, allow_infinity=False),
        st.floats(min_value=1.01, max_value=100.0, allow_nan=False, allow_infinity=False),
    ),
)
def test_pbt_invalid_scenario_inputs_always_return_4xx_never_500(
    bad_scenario: str,
    bad_intensity: float,
) -> None:
    client = _make_client()
    r = client.post(
        "/api/twin/scenario",
        json={"train_id": "rhr-loop-a", "scenario": bad_scenario, "intensity": bad_intensity},
    )
    assert 400 <= r.status_code < 500
    assert "Traceback" not in r.text
