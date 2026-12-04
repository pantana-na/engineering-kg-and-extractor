#!/usr/bin/env python3
"""Standalone Mode C External Telemetry Publisher CLI (SPEC-20261202-LIVE-DIGITAL-TWIN-V1).

Simulates an external SCADA / OPC-UA / MQTT edge gateway pushing live sensor batches
into `POST /api/twin/telemetry` (demonstrating live handoff from `SIMULATED` -> `LIVE_INGEST`).

Usage:
  python3 scripts/simulate_plant_telemetry.py \
      --url http://localhost:8080 \
      --train-id rhr-loop-a \
      --scenario overpressure_relief \
      --duration 60
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone


def _fetch_json(url: str, headers: dict[str, str]) -> dict:
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _post_json(url: str, payload: dict, headers: dict[str, str]) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={**headers, "Content-Type": "application/json", "X-Idempotency-Key": str(uuid.uuid4())},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Push external Mode C LIVE_INGEST telemetry to OKF Digital Twin.")
    parser.add_argument("--url", default="http://localhost:8080", help="Workbench base URL")
    parser.add_argument("--train-id", default="rhr-loop-a", help="Target Digital Twin train_id")
    parser.add_argument("--source-system", default="kepware-opcua-gateway-01", help="External gateway identifier")
    parser.add_argument(
        "--scenario",
        default="normal",
        choices=["normal", "overpressure_relief", "hx_tube_fouling", "pump_cavitation"],
        help="Optional fault drift profile to inject in external feed",
    )
    parser.add_argument("--duration", type=int, default=60, help="Run duration in seconds")
    parser.add_argument("--interval", type=float, default=1.0, help="Publish interval in seconds")
    parser.add_argument("--bearer-token", default="", help="Optional OIDC / IAP Bearer token")
    args = parser.parse_args()

    base = args.url.rstrip("/")
    headers: dict[str, str] = {}
    if args.bearer_token:
        headers["Authorization"] = f"Bearer {args.bearer_token}"

    topo = _fetch_json(f"{base}/api/twin/topology?train_id={args.train_id}", headers)
    rules = topo.get("rules") or []
    if not rules:
        print(f"No sensors discovered for train_id={args.train_id}", file=sys.stderr)
        return 1

    print(
        f"[Mode C Publisher] Streaming {len(rules)} Spanner-grounded sensors for '{args.train_id}' "
        f"as '{args.source_system}' ({args.scenario}) for {args.duration}s -> {base}/api/twin/telemetry"
    )
    started = time.monotonic()
    step = 0
    while (time.monotonic() - started) < args.duration:
        step += 1
        ramp = min(1.0, step / 20.0)
        now_iso = datetime.now(timezone.utc).isoformat()
        samples = []
        for r in rules:
            nom = float(r["nominal"])
            kind = str(r.get("measurement_kind") or "generic")
            val = nom + math.sin(step * 0.4 + len(r["sensor_id"])) * max(0.15, abs(nom) * 0.006)
            if args.scenario == "overpressure_relief" and kind == "pressure":
                cap = float(r.get("relief_setpoint") or r.get("hi_hi") or nom * 1.6)
                val = nom + (cap - nom) * 0.96 * ramp
            elif args.scenario == "hx_tube_fouling" and kind == "temperature":
                val = nom + 52.0 * ramp
            elif args.scenario == "pump_cavitation":
                if kind == "flow":
                    val = nom * (1.0 - 0.38 * ramp)
                elif kind == "vibration":
                    val = nom + 4.8 * ramp
                elif kind == "suction_pressure":
                    val = max(10.0, nom - 22.0 * ramp + math.sin(step * 1.5) * 6.0)
            samples.append(
                {
                    "asset_tag": r["asset_tag"],
                    "sensor_id": r["sensor_id"],
                    "value": round(val, 3),
                    "unit": r.get("unit") or "",
                    "timestamp": now_iso,
                }
            )
        try:
            res = _post_json(
                f"{base}/api/twin/telemetry",
                {"train_id": args.train_id, "source_system": args.source_system, "samples": samples},
                headers,
            )
            print(
                f"  tick={step:03d} accepted={res.get('accepted_count')} "
                f"persisted={res.get('persisted_count')} alarms={len(res.get('triggered_alarms') or [])}"
            )
        except urllib.error.HTTPError as exc:
            print(f"  HTTP error {exc.code}: {exc.read().decode('utf-8', errors='ignore')}", file=sys.stderr)
            return 2
        time.sleep(max(0.5, args.interval))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
