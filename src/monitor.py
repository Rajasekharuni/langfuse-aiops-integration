"""
AIOps Generic Table Activity Monitor with Langfuse Observability
================================================================
AWS Lambda function monitoring record counts in any generic database table
(e.g. Table_Transactions).

Features:
- Deterministic alerting logic: Claude NEVER decides whether to alert or escalate.
- Triggers an Ops Alert when 0 records are detected for 1 hour.
- Escalates to Managers + Ops when 0 records persist for 2 consecutive hours.
- Dispatches LLM traces to Langfuse Cloud via OpenTelemetry.
- Cost-efficient: queries Athena and CloudWatch, redacts PII locally, and invokes
  Claude only on alert transitions (~$0.10/incident).
"""

import os
import json
import time
import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Tuple, Optional

try:
    import boto3
    from botocore.exceptions import ClientError
    BOTO3_AVAILABLE = True
except ImportError:
    BOTO3_AVAILABLE = False
    ClientError = Exception

from sanitizer import sanitize_log_lines
from claude_analyzer import ClaudeAnalyzer
from langfuse_tracer import LangfuseTracer

# Setup structured logging
logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Configuration from Environment Variables
TABLE_NAME = os.environ.get("TABLE_NAME", "Table_Transactions")
DATABASE_NAME = os.environ.get("DATABASE_NAME", "analytics_db")
TIMESTAMP_COLUMN = os.environ.get("TIMESTAMP_COLUMN", "created_at")
ATHENA_WORKGROUP = os.environ.get("ATHENA_WORKGROUP", "primary")
ATHENA_OUTPUT_S3 = os.environ.get("ATHENA_OUTPUT_S3", "")

SSM_STATE_PARAM = os.environ.get("SSM_STATE_PARAM", f"/aiops/{TABLE_NAME.lower()}/state")
SSM_API_KEY_PARAM = os.environ.get("SSM_API_KEY_PARAM", "/aiops/anthropic-api-key")
SSM_LANGFUSE_SECRET_PARAM = os.environ.get("SSM_LANGFUSE_SECRET_PARAM", "/aiops/langfuse-secret-key")

LANGFUSE_PUBLIC_KEY = os.environ.get("LANGFUSE_PUBLIC_KEY", "")
LANGFUSE_BASE_URL = os.environ.get("LANGFUSE_BASE_URL", "https://us.cloud.langfuse.com")

SNS_ALERT_TOPIC_ARN = os.environ.get("SNS_ALERT_TOPIC_ARN", "")
SNS_ESCALATE_TOPIC_ARN = os.environ.get("SNS_ESCALATE_TOPIC_ARN", "")
LOG_GROUP_NAME = os.environ.get("LOG_GROUP_NAME", f"/aws/data-pipeline/{TABLE_NAME.lower()}")

THRESHOLD_MIN_RECORDS = int(os.environ.get("THRESHOLD_MIN_RECORDS", "0"))
ESCALATION_HOURS = int(os.environ.get("ESCALATION_HOURS", "2"))

CLAUDE_PRIMARY_MODEL = os.environ.get("CLAUDE_PRIMARY_MODEL", "claude-3-7-sonnet-20250219")
CLAUDE_FALLBACK_MODEL = os.environ.get("CLAUDE_FALLBACK_MODEL", "claude-3-5-haiku-20241022")

# Lazily initialized AWS Clients
_CLIENTS: Dict[str, Any] = {}

def get_client(service_name: str):
    if not BOTO3_AVAILABLE:
        raise RuntimeError(f"boto3 is required in AWS runtime to create {service_name} client.")
    if service_name not in _CLIENTS:
        _CLIENTS[service_name] = boto3.client(service_name)
    return _CLIENTS[service_name]


def get_anthropic_api_key() -> str:
    """Retrieves Anthropic API key from SSM Parameter Store or environment."""
    env_key = os.environ.get("ANTHROPIC_API_KEY")
    if env_key:
        return env_key
    try:
        ssm = get_client("ssm")
        response = ssm.get_parameter(Name=SSM_API_KEY_PARAM, WithDecryption=True)
        return response["Parameter"]["Value"]
    except Exception as e:
        logger.error(f"Failed to fetch Anthropic API key from SSM {SSM_API_KEY_PARAM}: {e}")
        return ""


def get_langfuse_secret_key() -> str:
    """Retrieves Langfuse Secret Key from SSM Parameter Store or environment."""
    env_key = os.environ.get("LANGFUSE_SECRET_KEY")
    if env_key:
        return env_key
    try:
        ssm = get_client("ssm")
        response = ssm.get_parameter(Name=SSM_LANGFUSE_SECRET_PARAM, WithDecryption=True)
        return response["Parameter"]["Value"]
    except Exception:
        return ""


def get_state() -> Dict[str, Any]:
    """Retrieves persistent monitoring state from SSM Parameter Store."""
    default_state = {
        "status": "OK",
        "consecutive_breaches": 0,
        "incident_started_at": None,
        "last_evaluated_time": None,
        "last_count": 0
    }
    try:
        ssm = get_client("ssm")
        response = ssm.get_parameter(Name=SSM_STATE_PARAM)
        return json.loads(response["Parameter"]["Value"])
    except Exception as e:
        if "ParameterNotFound" in str(e):
            logger.info(f"State parameter {SSM_STATE_PARAM} not found. Initializing new state.")
            save_state(default_state)
            return default_state
        logger.warning(f"Error reading SSM state: {e}. Using default state.")
        return default_state


def save_state(state: Dict[str, Any]) -> None:
    """Saves monitoring state to SSM Parameter Store."""
    try:
        ssm = get_client("ssm")
        ssm.put_parameter(
            Name=SSM_STATE_PARAM,
            Value=json.dumps(state, default=str),
            Type="String",
            Overwrite=True
        )
    except Exception as e:
        logger.error(f"Failed to save state to SSM {SSM_STATE_PARAM}: {e}")


def execute_athena_query(query: str, database: str, workgroup: str, output_s3: str) -> List[Dict[str, Any]]:
    """Executes Athena query and returns list of row dicts."""
    athena = get_client("athena")
    params = {
        "QueryString": query,
        "QueryExecutionContext": {"Database": database},
        "WorkGroup": workgroup
    }
    if output_s3:
        params["ResultConfiguration"] = {"OutputLocation": output_s3}

    response = athena.start_query_execution(**params)
    query_execution_id = response["QueryExecutionId"]

    # Poll with backoff (up to 45 seconds)
    max_wait_seconds = 45
    start_time = time.time()
    sleep_interval = 1.5

    while (time.time() - start_time) < max_wait_seconds:
        status_res = athena.get_query_execution(QueryExecutionId=query_execution_id)
        state = status_res["QueryExecution"]["Status"]["State"]
        if state == "SUCCEEDED":
            break
        elif state in ["FAILED", "CANCELLED"]:
            reason = status_res["QueryExecution"]["Status"].get("StateChangeReason", "Unknown error")
            raise RuntimeError(f"Athena query {query_execution_id} {state}: {reason}")
        time.sleep(sleep_interval)
    else:
        raise TimeoutError(f"Athena query timed out after {max_wait_seconds}s")

    # Fetch results
    results_res = athena.get_query_results(QueryExecutionId=query_execution_id)
    rows = results_res["ResultSet"]["Rows"]
    if not rows:
        return []

    headers = [col.get("VarCharValue", f"col_{i}") for i, col in enumerate(rows[0]["Data"])]
    records = []
    for row in rows[1:]:
        data_values = [col.get("VarCharValue", None) for col in row["Data"]]
        records.append(dict(zip(headers, data_values)))
    return records


def get_hourly_metrics() -> Tuple[int, List[Dict[str, Any]]]:
    """
    Queries Athena for the number of records inserted in the monitored table
    over the past 6 hours, returning (latest_hour_count, trend_list).
    """
    sql = f"""
    SELECT
      date_format(date_trunc('hour', {TIMESTAMP_COLUMN}), '%Y-%m-%d %H:00:00 UTC') AS hour_window,
      count(*) AS record_count
    FROM "{DATABASE_NAME}"."{TABLE_NAME}"
    WHERE {TIMESTAMP_COLUMN} >= current_timestamp - interval '6' hour
    GROUP BY 1
    ORDER BY 1 DESC
    """
    try:
        rows = execute_athena_query(sql, DATABASE_NAME, ATHENA_WORKGROUP, ATHENA_OUTPUT_S3)
        trend = []
        for r in rows:
            hour = r.get("hour_window", "Unknown")
            cnt = int(r.get("record_count", 0))
            trend.append({"hour": hour, "count": cnt})

        latest_count = trend[0]["count"] if trend else 0
        return latest_count, trend
    except Exception as e:
        logger.error(f"Error querying hourly metrics from Athena: {e}")
        return 0, []


def fetch_recent_error_logs(log_group: str, limit: int = 15) -> List[str]:
    """
    Fetches recent error log lines using FilterLogEvents (free of Insights scan costs).
    Redacts all PII and sensitive tokens locally before returning.
    """
    if not log_group:
        return []

    one_hour_ago = int((time.time() - 3600) * 1000)
    try:
        logs = get_client("logs")
        response = logs.filter_log_events(
            logGroupName=log_group,
            startTime=one_hour_ago,
            filterPattern='?ERROR ?Exception ?FATAL ?Timeout ?Failed',
            limit=limit
        )
        raw_events = [e.get("message", "").strip() for e in response.get("events", []) if e.get("message")]
        return sanitize_log_lines(raw_events)
    except Exception as e:
        logger.warning(f"Unable to read or filter log group {log_group}: {e}")
        return []


def send_sns_notification(topic_arn: str, subject: str, message: str) -> None:
    """Dispatches SNS notification to ops or managers."""
    if not topic_arn:
        logger.warning(f"No SNS topic ARN configured. Message subject was: {subject}")
        return
    try:
        trimmed_subject = (subject[:97] + "...") if len(subject) > 100 else subject
        sns = get_client("sns")
        sns.publish(
            TopicArn=topic_arn,
            Subject=trimmed_subject,
            Message=message
        )
        logger.info(f"Successfully published SNS alert to {topic_arn}")
    except Exception as e:
        logger.error(f"Failed to publish SNS notification: {e}")


def format_alert_email(
    severity: str,
    table_name: str,
    consecutive_hours: int,
    current_count: int,
    incident_start: str,
    claude_analysis: str,
    hourly_trend: List[Dict[str, Any]]
) -> str:
    """Formats standardized plain-text alert/escalation email."""
    trend_str = "\n".join([f"  • {item['hour']}: {item['count']:,} records" for item in hourly_trend]) or "  • (No data)"
    
    return f"""======================================================================
AIOPS ALERT: {severity}
======================================================================
Target Table       : {table_name}
Breach Description : Zero records ingested in monitored window
Current Hour Count : {current_count} (Expected: > {THRESHOLD_MIN_RECORDS})
Consecutive Outage : {consecutive_hours} hour(s)
Incident Started At: {incident_start}
Timestamp (UTC)    : {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}

----------------------------------------------------------------------
HOURLY INGESTION TREND (PAST 6 HOURS)
----------------------------------------------------------------------
{trend_str}

----------------------------------------------------------------------
CLAUDE AIOPS ROOT-CAUSE DIAGNOSIS & ACTION PLAN
----------------------------------------------------------------------
{claude_analysis}

----------------------------------------------------------------------
INCIDENT RUNBOOK & ESCALATION POLICY:
- 1st Breaching Hour : Alert sent to Operations & On-Call Engineering.
- 2nd Breaching Hour : Escalated to Incident Managers & Engineering Leads.
- Recovery           : Automated notification dispatched upon stream resumption.
======================================================================
"""


def format_recovery_email(
    table_name: str,
    resumed_count: int,
    outage_duration_str: str,
    incident_started_at: str
) -> str:
    """Formats plain-text recovery notification email."""
    return f"""======================================================================
AIOPS NOTIFICATION: [RESOLVED] INGESTION RESTORED
======================================================================
Target Table       : {table_name}
Status             : HEALTHY (Activity Resumed)
Latest Hour Count  : {resumed_count:,} records
Outage Duration    : {outage_duration_str}
Incident Start     : {incident_started_at}
Resolved At (UTC)  : {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}

All ingestion pipelines and write activities have returned to normal operation.
No further manual escalation is required.
======================================================================
"""


def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Main AWS Lambda handler executed hourly by EventBridge.
    """
    now_utc = datetime.now(timezone.utc)
    logger.info(f"Starting AIOps check for table {TABLE_NAME} at {now_utc.isoformat()}")

    # 1. Retrieve persistent state from SSM Parameter Store
    state = get_state()
    consecutive_breaches = state.get("consecutive_breaches", 0)
    incident_started_at = state.get("incident_started_at")

    # 2. Query Athena for hourly counts
    latest_count, trend = get_hourly_metrics()
    logger.info(f"Athena check result: Latest count = {latest_count}, Trend points = {len(trend)}")

    # 3. Deterministic Decision Engine
    is_breaching = (latest_count <= THRESHOLD_MIN_RECORDS)

    if is_breaching:
        consecutive_breaches += 1
        if not incident_started_at:
            incident_started_at = now_utc.strftime("%Y-%m-%d %H:%M:%S UTC")

        logger.warning(
            f"Breach detected! Table: {TABLE_NAME}, Count: {latest_count}, "
            f"Consecutive breach hour: {consecutive_breaches}"
        )

        # Retrieve and sanitize error logs
        error_logs = fetch_recent_error_logs(LOG_GROUP_NAME, limit=15)

        # Initialize Langfuse Tracer and Claude Analyzer
        api_key = get_anthropic_api_key()
        lf_secret = get_langfuse_secret_key()
        tracer = LangfuseTracer(
            secret_key=lf_secret,
            public_key=LANGFUSE_PUBLIC_KEY,
            base_url=LANGFUSE_BASE_URL
        ) if lf_secret else None

        analyzer = ClaudeAnalyzer(
            api_key=api_key,
            primary_model=CLAUDE_PRIMARY_MODEL,
            fallback_model=CLAUDE_FALLBACK_MODEL,
            tracer=tracer
        ) if api_key else None

        # Level 1 Alert: 1st breaching hour
        if consecutive_breaches == 1:
            claude_diagnosis = analyzer.analyze_incident(
                table_name=TABLE_NAME,
                consecutive_hours=consecutive_breaches,
                current_hour_count=latest_count,
                hourly_trend=trend,
                error_logs=error_logs,
                is_escalation=False
            ) if analyzer else "Claude analysis skipped: Anthropic API key not configured."

            subject = f"[ALERT] {TABLE_NAME} Zero Records Detected (1 Hour Outage)"
            body = format_alert_email(
                severity="LEVEL 1 - OPS ALERT",
                table_name=TABLE_NAME,
                consecutive_hours=consecutive_breaches,
                current_count=latest_count,
                incident_start=incident_started_at,
                claude_analysis=claude_diagnosis,
                hourly_trend=trend
            )
            send_sns_notification(SNS_ALERT_TOPIC_ARN, subject, body)

        # Level 2 Escalation: 2nd consecutive breaching hour
        elif consecutive_breaches == ESCALATION_HOURS:
            claude_diagnosis = analyzer.analyze_incident(
                table_name=TABLE_NAME,
                consecutive_hours=consecutive_breaches,
                current_hour_count=latest_count,
                hourly_trend=trend,
                error_logs=error_logs,
                is_escalation=True
            ) if analyzer else "Claude analysis skipped: Anthropic API key not configured."

            subject = f"[ESCALATION] {TABLE_NAME} Zero Records Detected ({consecutive_breaches} Hours Outage)"
            body = format_alert_email(
                severity="LEVEL 2 - MANAGER ESCALATION",
                table_name=TABLE_NAME,
                consecutive_hours=consecutive_breaches,
                current_count=latest_count,
                incident_start=incident_started_at,
                claude_analysis=claude_diagnosis,
                hourly_trend=trend
            )
            send_sns_notification(SNS_ESCALATE_TOPIC_ARN, subject, body)
            if SNS_ALERT_TOPIC_ARN != SNS_ESCALATE_TOPIC_ARN:
                send_sns_notification(SNS_ALERT_TOPIC_ARN, subject, body)

        else:
            subject = f"[BREACH CONTINUING] {TABLE_NAME} Still Inactive ({consecutive_breaches}h)"
            msg = (
                f"Table {TABLE_NAME} continues to receive zero records. "
                f"Outage has now lasted {consecutive_breaches} consecutive hours since {incident_started_at}."
            )
            send_sns_notification(SNS_ALERT_TOPIC_ARN, subject, msg)

        # Update persistent state
        state["status"] = "BREACH"
        state["consecutive_breaches"] = consecutive_breaches
        state["incident_started_at"] = incident_started_at
        state["last_evaluated_time"] = now_utc.isoformat()
        state["last_count"] = latest_count
        save_state(state)

    else:
        # Pipeline is healthy
        if consecutive_breaches > 0:
            logger.info(f"Recovery detected for {TABLE_NAME}! Previous breach hours: {consecutive_breaches}")
            try:
                start_dt = datetime.strptime(incident_started_at, "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
                duration_secs = int((now_utc - start_dt).total_seconds())
                duration_str = f"{duration_secs // 3600}h {(duration_secs % 3600) // 60}m"
            except Exception:
                duration_str = f"{consecutive_breaches} hour(s)"

            rec_subject = f"[RESOLVED] {TABLE_NAME} Ingestion Restored (Outage: {duration_str})"
            rec_body = format_recovery_email(TABLE_NAME, latest_count, duration_str, incident_started_at or "Unknown")

            send_sns_notification(SNS_ALERT_TOPIC_ARN, rec_subject, rec_body)
            if SNS_ESCALATE_TOPIC_ARN and SNS_ESCALATE_TOPIC_ARN != SNS_ALERT_TOPIC_ARN:
                send_sns_notification(SNS_ESCALATE_TOPIC_ARN, rec_subject, rec_body)

        state["status"] = "OK"
        state["consecutive_breaches"] = 0
        state["incident_started_at"] = None
        state["last_evaluated_time"] = now_utc.isoformat()
        state["last_count"] = latest_count
        save_state(state)
        logger.info(f"System is healthy. Latest count: {latest_count}.")

    return {
        "statusCode": 200,
        "table": TABLE_NAME,
        "is_breaching": is_breaching,
        "consecutive_breaches": consecutive_breaches,
        "latest_count": latest_count
    }
