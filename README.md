# Langfuse Integration with AIOps

> **OpenTelemetry-native LLM Observability, Incident Diagnostics, and Automated Alerting for Mission-Critical Data Pipelines.**

This project demonstrates how to integrate **[Langfuse](https://langfuse.com)** into an automated **AIOps (AI for IT Operations)** pipeline powered by **Claude** and **AWS Serverless**.

It monitors database tables (such as `Table_Transactions`) for silent ingestion failures, deterministically alerts on-call teams, and uses Claude to diagnose the root cause—while streaming full OpenTelemetry traces into your **Langfuse Cloud** dashboard.

---

## Architecture Overview

```
 ┌────────────────────────┐
 │  EventBridge Scheduler │ (Hourly trigger)
 └───────────┬────────────┘
             │
             ▼
 ┌────────────────────────┐       Queries hourly count       ┌────────────────────────┐
 │   AWS Lambda Monitor   │ ────────────────────────────────►│   Amazon Athena / S3   │
 │   (Deterministic Rule  │◄──────────────────────────────── │  (Table_Transactions)  │
 │         Engine)        │
 └─────┬────────────┬─────┘
       │            │
       │            │ If 0 records detected:
       │            │ Fetches recent error logs
       │            ▼
       │     ┌────────────────────────┐
       │     │ CloudWatch Logs Filter │
       │     └──────────┬─────────────┘
       │                │
       │                ▼
       │     ┌────────────────────────┐
       │     │  Local PII Sanitizer   │ (Strips JWTs, tokens, secrets,
       │     └──────────┬─────────────┘  emails, and phone numbers)
       │                │
       │                ▼
       │     ┌────────────────────────┐
       │     │   Claude AI Analyzer   │ (Generates root-cause diagnosis
       │     │ (Sonnet 3.7 / Haiku)   │  & 2-3 immediate triage checks)
       │     └──────────┬─────────────┘
       │                │
       │                ├────────────────────────────────────────┐
       │                ▼                                        ▼
       ▼     ┌────────────────────────┐              ┌────────────────────────┐
 ┌───────────┤  SSM Parameter Store   │              │   Langfuse Dashboard   │
 │           │ (Tracks outage state)  │              │   (OpenTelemetry OTLP) │
 │           └──────────┬─────────────┘              │                        │
 │                      │                            │  • Trace Spans         │
 └──────────────────────┼────────────────────────┐   │  • Latency & Tokens    │
                        ▼                        ▼   │  • Prompts & Outputs   │
             ┌────────────────────┐    ┌────────────────────┐│  • Severity Tags       │
             │  SNS: Ops Alerts   │    │ SNS: Escalations   │└────────────────────────┘
             │ (Hour 1: 0 records)│    │ (Hour 2: Outage)   │
             └────────────────────┘    └────────────────────┘
```

---

## Why Langfuse with AIOps?

When utilizing LLMs in mission-critical infrastructure alerting, observability is essential:

1. **Zero-Dependency OpenTelemetry Ingestion**:  
   Uses the modern Langfuse OpenTelemetry OTLP endpoint (`POST /api/public/otel/v1/traces`) via Python's standard library (`urllib.request`), requiring no third-party SDK dependencies inside AWS Lambda.
2. **End-to-End LLM Trace Visibility**:  
   Every automated diagnosis records the prompt context, table metrics, Claude's completion, model name, latency, and exact token counts.
3. **Auditability & Incident Forensics**:  
   SRE and engineering leads can inspect the exact telemetry fed into Claude and evaluate model reasoning directly in Langfuse.
4. **Cost Attribution**:  
   Track token consumption across incidents to verify operational costs remain under ~$0.10/incident.

---

## Repository Structure

```
langfuse-aiops-integration/
├── README.md                           # Documentation & architecture guide
├── .gitignore                          # Standard ignores
├── src/
│   ├── langfuse_tracer.py              # Zero-dependency Langfuse OpenTelemetry client
│   ├── claude_analyzer.py              # Claude LLM Analyzer with Langfuse instrumentation
│   ├── sanitizer.py                    # Local PII & credential redactor
│   ├── monitor.py                      # AWS Lambda AIOps monitor for Table_Transactions
│   └── requirements.txt                # Python runtime dependencies
├── examples/
│   ├── emit_incident_trace.py          # Standalone quickstart to emit live traces
│   └── simulate_pipeline_alert.py      # Full incident simulation with Claude & Langfuse
├── sql/
│   ├── hourly_count.sql                # Production Athena query for table ingestion
│   └── calibrate.sql                   # Pipeline calibration script
├── scripts/
│   └── deploy.sh                       # Automated AWS CLI deployment script
└── terraform/
    ├── main.tf                         # Terraform Infrastructure as Code
    ├── variables.tf                    # Configurable parameters
    └── outputs.tf                      # Output resource identifiers
```

---

## Quickstart: Emitting a Test Trace

You can test trace ingestion into your Langfuse Cloud project in under 10 seconds:

```bash
# Clone the repository
git clone https://github.com/Rajasekharuni/langfuse-aiops-integration.git
cd langfuse-aiops-integration

# Set your Langfuse API keys
export LANGFUSE_SECRET_KEY="sk-lf-..."
export LANGFUSE_PUBLIC_KEY="pk-lf-..."
export LANGFUSE_BASE_URL="https://us.cloud.langfuse.com"

# Run the standalone quickstart script
python3 examples/emit_incident_trace.py
```

### Output:
```text
======================================================================
Langfuse AIOps Quickstart: Emitting Incident Trace
======================================================================

Target Host : https://us.cloud.langfuse.com
Connecting and sending OpenTelemetry trace...

✓ Trace emitted successfully!
Trace ID: 5a1b2c3d4e5f60718293a4b5c6d7e8f0

Open your Langfuse dashboard to view the trace live:
👉 https://us.cloud.langfuse.com/project/<your-project-id>/traces
```

---

## Full Incident Simulation

Run an end-to-end incident test (PII sanitization, Claude diagnosis, alert formatting, and Langfuse tracing):

```bash
# (Optional) Export Anthropic key to invoke live Claude model
export ANTHROPIC_API_KEY="sk-ant-..."

python3 examples/simulate_pipeline_alert.py
```

---

## Sample Alert Dispatched to On-Call Ops

```email
======================================================================
AIOPS ALERT: LEVEL 1 - OPS ALERT
======================================================================
Target Table       : Table_Transactions
Breach Description : Zero records ingested in monitored window
Current Hour Count : 0 (Expected: > 0)
Consecutive Outage : 1 hour(s)
Incident Started At: 2026-11-25 15:00:00 UTC
Timestamp (UTC)    : 2026-12-07 10:46:03 UTC

----------------------------------------------------------------------
HOURLY INGESTION TREND (PAST 6 HOURS)
----------------------------------------------------------------------
  • 2026-11-25 15:00:00 UTC: 0 records
  • 2026-11-25 14:00:00 UTC: 1,420 records
  • 2026-11-25 13:00:00 UTC: 1,395 records

----------------------------------------------------------------------
CLAUDE AIOPS ROOT-CAUSE DIAGNOSIS & ACTION PLAN
----------------------------------------------------------------------
SUMMARY: Ingestion into Table_Transactions collapsed from ~1,400 records/hr to 0 starting 15:00 UTC.

LIKELY CAUSES:
1. Database connection pool exhaustion (HikariPool timeout with 85 threads waiting).
2. Upstream consumer rebalance deadlock.

IMMEDIATE TRIAGE:
1. Inspect database connection metrics (pg_stat_activity) for hung lock queries.
2. Verify consumer group lag and restart stalled ingestion worker nodes.
======================================================================
```

---

## AWS Deployment

### Option A: Shell Deployment (`deploy.sh`)

```bash
export TABLE_NAME="Table_Transactions"
export DATABASE_NAME="analytics_db"
export LANGFUSE_SECRET_KEY="sk-lf-..."
export LANGFUSE_PUBLIC_KEY="pk-lf-..."
export ANTHROPIC_API_KEY="sk-ant-..."

chmod +x scripts/deploy.sh
./scripts/deploy.sh
```

### Option B: Terraform

```bash
cd terraform

terraform init
terraform apply \
  -var="table_name=Table_Transactions" \
  -var="langfuse_secret_key=sk-lf-..." \
  -var="langfuse_public_key=pk-lf-..." \
  -var="anthropic_api_key=sk-ant-..."
```

---

## Environment Variables Reference

| Variable | Description | Default |
| :--- | :--- | :--- |
| `TABLE_NAME` | Monitored database table | `Table_Transactions` |
| `DATABASE_NAME` | Athena / Glue catalog database | `analytics_db` |
| `LANGFUSE_SECRET_KEY` | Langfuse secret key (`sk-lf-...`) | *(Required)* |
| `LANGFUSE_PUBLIC_KEY` | Langfuse public key (`pk-lf-...`) | *(Optional)* |
| `LANGFUSE_BASE_URL` | Langfuse API host URL | `https://us.cloud.langfuse.com` |
| `ANTHROPIC_API_KEY` | Anthropic API key for Claude | *(Optional / SSM)* |
| `CLAUDE_PRIMARY_MODEL` | Primary Claude model | `claude-3-7-sonnet-20250219` |
| `CLAUDE_FALLBACK_MODEL`| Fallback Claude model | `claude-3-5-haiku-20241022` |
| `ESCALATION_HOURS` | Consecutive breach hours before escalation | `2` |

---

## License

MIT License. See [LICENSE](LICENSE) for details.
