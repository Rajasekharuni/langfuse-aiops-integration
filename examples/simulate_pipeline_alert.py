#!/usr/bin/env python3
"""
Full Pipeline Simulation with Langfuse Tracing
==============================================
Simulates the entire AIOps incident lifecycle:
1. Local PII log redaction
2. Level 1 Ops Alert (Hour 1 zero records) + Claude diagnosis + Langfuse trace
3. Level 2 Manager Escalation (Hour 2 zero records)
4. Stream Recovery notice

Usage:
    export LANGFUSE_SECRET_KEY="sk-lf-..."
    export LANGFUSE_PUBLIC_KEY="pk-lf-..."
    python3 examples/simulate_pipeline_alert.py
"""

import os
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from sanitizer import sanitize_log_lines
from claude_analyzer import ClaudeAnalyzer
from langfuse_tracer import LangfuseTracer
from monitor import format_alert_email, format_recovery_email

def main():
    print("=" * 70)
    print("Langfuse + Claude AIOps: Incident Lifecycle Simulator")
    print("=" * 70)

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    lf_secret = os.environ.get("LANGFUSE_SECRET_KEY")
    lf_public = os.environ.get("LANGFUSE_PUBLIC_KEY")
    lf_url = os.environ.get("LANGFUSE_BASE_URL", "https://us.cloud.langfuse.com")

    # 1. Test Data
    mock_trend = [
        {"hour": "2026-11-25 15:00:00 UTC", "count": 0},
        {"hour": "2026-11-25 14:00:00 UTC", "count": 1420},
        {"hour": "2026-11-25 13:00:00 UTC", "count": 1395},
        {"hour": "2026-11-25 12:00:00 UTC", "count": 1510},
    ]

    mock_raw_logs = [
        "2026-11-25T15:04:12Z [ERROR] HikariPool-1 - Connection is not available, request timed out after 30005ms.",
        "2026-11-25T15:04:15Z [ERROR] TransactionWriterService: Failed to persist batch payload. Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123xyz789 secret_key=superSecretKey123",
        "2026-11-25T15:10:22Z [FATAL] Database connection pool exhausted. Active: 100, Idle: 0, Waiting: 85. User: admin@company.internal, Phone: +1-555-019-2834.",
    ]

    print("\n[Step 1] Redacting PII & Secrets locally...")
    sanitized_logs = sanitize_log_lines(mock_raw_logs)
    for raw, clean in zip(mock_raw_logs, sanitized_logs):
        print(f"  Clean: {clean}")

    print("\n[Step 2] Simulating Hour 1: Ops Alert with Claude + Langfuse...")
    tracer = LangfuseTracer(secret_key=lf_secret, public_key=lf_public, base_url=lf_url) if lf_secret else None

    if api_key:
        analyzer = ClaudeAnalyzer(api_key=api_key, tracer=tracer)
        diagnosis = analyzer.analyze_incident(
            table_name="Table_Transactions",
            consecutive_hours=1,
            current_hour_count=0,
            hourly_trend=mock_trend,
            error_logs=sanitized_logs,
            is_escalation=False
        )
    else:
        diagnosis = (
            "SUMMARY: Ingestion into Table_Transactions collapsed from ~1,400 records/hr to 0 starting 15:00 UTC.\n\n"
            "LIKELY CAUSES:\n"
            "1. Database connection pool exhaustion (HikariPool timeout with 85 threads waiting).\n"
            "2. Pipeline consumer lock deadlock.\n\n"
            "IMMEDIATE TRIAGE:\n"
            "1. Inspect active database queries for hung lock transactions.\n"
            "2. Restart stalled ingestion worker nodes."
        )
        if tracer and tracer.is_enabled:
            now_sec = time.time()
            t_id = tracer.trace_incident(
                table_name="Table_Transactions",
                severity="LEVEL 1 - OPS ALERT",
                consecutive_hours=1,
                prompt="Simulated prompt: Table_Transactions 0 records",
                completion=diagnosis,
                model="claude-3-7-sonnet-20250219",
                start_time_sec=now_sec - 1.1,
                end_time_sec=now_sec,
                usage={"input": 290, "output": 95, "total": 385}
            )
            print(f"  ✓ Langfuse Trace Sent! Trace ID: {t_id}")

    print("\n[Step 3] Formatted Alert Email Dispatched to Ops:\n")
    print(format_alert_email(
        severity="LEVEL 1 - OPS ALERT",
        table_name="Table_Transactions",
        consecutive_hours=1,
        current_count=0,
        incident_start="2026-11-25 15:00:00 UTC",
        claude_analysis=diagnosis,
        hourly_trend=mock_trend
    ))

if __name__ == "__main__":
    main()
