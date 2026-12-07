#!/usr/bin/env python3
"""
Quickstart Example: Emit Incident Trace to Langfuse Cloud
=========================================================
A standalone script that demonstrates sending an AIOps LLM diagnosis trace
directly to Langfuse Cloud using OpenTelemetry (POST /api/public/otel/v1/traces).

Prerequisites:
    export LANGFUSE_SECRET_KEY="sk-lf-..."
    export LANGFUSE_PUBLIC_KEY="pk-lf-..."
    export LANGFUSE_BASE_URL="https://us.cloud.langfuse.com"

Run:
    python3 examples/emit_incident_trace.py
"""

import os
import sys
import time

# Add src to Python path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from langfuse_tracer import LangfuseTracer

def main():
    print("=" * 70)
    print("Langfuse AIOps Quickstart: Emitting Incident Trace")
    print("=" * 70)

    secret_key = os.environ.get("LANGFUSE_SECRET_KEY")
    public_key = os.environ.get("LANGFUSE_PUBLIC_KEY")
    base_url = os.environ.get("LANGFUSE_BASE_URL", "https://us.cloud.langfuse.com")

    if not secret_key:
        print("\n[ERROR] LANGFUSE_SECRET_KEY is not set.")
        print("Set it using: export LANGFUSE_SECRET_KEY=\"sk-lf-...\"")
        sys.exit(1)

    print(f"\nTarget Host : {base_url}")
    print(f"Public Key  : {public_key or '(Optional)'}")
    print("Connecting and sending OpenTelemetry trace...\n")

    tracer = LangfuseTracer(secret_key=secret_key, public_key=public_key, base_url=base_url)

    sample_prompt = (
        "INCIDENT REPORT: [LEVEL 1 - OPS ALERT]\n"
        "Target Table: Table_Transactions\n"
        "Breach Condition: Zero records received (Count = 0)\n"
        "Consecutive Breaching Hours: 1 hour(s)\n\n"
        "HOURLY INGESTION TREND:\n"
        "  - 15:00 UTC: 0 records\n"
        "  - 14:00 UTC: 1,420 records\n"
        "  - 13:00 UTC: 1,395 records\n\n"
        "ERROR LOGS:\n"
        "  [1] [ERROR] HikariPool-1 - Connection request timed out after 30000ms.\n"
        "  [2] [FATAL] Database connection pool exhausted. Active: 100, Idle: 0, Waiting: 85."
    )

    sample_diagnosis = (
        "SUMMARY: Ingestion into Table_Transactions collapsed from ~1,400 records/hr to 0 starting 15:00 UTC.\n\n"
        "LIKELY CAUSES:\n"
        "1. Database connection pool exhaustion (HikariPool timeout with 85 threads waiting).\n"
        "2. Upstream transaction queue consumer hang due to long-running write transaction locks.\n\n"
        "IMMEDIATE TRIAGE:\n"
        "1. Inspect active database queries and lock waits via pg_stat_activity.\n"
        "2. Verify database connection pool capacity and restart stalled ingestion workers."
    )

    start_sec = time.time() - 1.45
    end_sec = time.time()

    trace_id = tracer.trace_incident(
        table_name="Table_Transactions",
        severity="LEVEL 1 - OPS ALERT",
        consecutive_hours=1,
        prompt=sample_prompt,
        completion=sample_diagnosis,
        model="claude-3-7-sonnet-20250219",
        start_time_sec=start_sec,
        end_time_sec=end_sec,
        usage={"input": 310, "output": 125, "total": 435}
    )

    if trace_id:
        print("✓ Trace emitted successfully!")
        print(f"Trace ID: {trace_id}")
        print("\nOpen your Langfuse dashboard to view the trace live:")
        print(f"👉 {base_url}/project/cmxd4r83d00zvad0k08o9sdh2/traces\n")
    else:
        print("✗ Failed to emit trace. Check the error log above.")

if __name__ == "__main__":
    main()
