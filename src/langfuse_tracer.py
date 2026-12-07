"""
Langfuse OpenTelemetry Tracer for AIOps
=======================================
Zero-dependency client that exports LLM traces, spans, and incident diagnoses
to Langfuse Cloud via the OpenTelemetry HTTP endpoint (POST /api/public/otel/v1/traces).

Features:
- Pure Python standard library (no extra wheel/pip dependencies required).
- Native OpenTelemetry OTLP payload format supported by Langfuse Cloud.
- Captures prompt inputs, completions, model parameters, token usage, latency,
  and incident metadata (severity, table name, consecutive outages).
- Non-blocking: Telemetry warnings never interrupt core alerting.
"""

import os
import json
import time
import uuid
import logging
import urllib.request
import urllib.error
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)


class LangfuseTracer:
    """
    Lightweight OpenTelemetry HTTP client for Langfuse Cloud and self-hosted instances.
    """

    def __init__(
        self,
        secret_key: Optional[str] = None,
        public_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout_seconds: float = 5.0
    ):
        self.secret_key = secret_key or os.environ.get("LANGFUSE_SECRET_KEY", "")
        self.public_key = public_key or os.environ.get("LANGFUSE_PUBLIC_KEY", "")
        self.base_url = (base_url or os.environ.get("LANGFUSE_BASE_URL", "https://us.cloud.langfuse.com")).rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.is_enabled = bool(self.secret_key)

        if not self.is_enabled:
            logger.info("LangfuseTracer: LANGFUSE_SECRET_KEY not configured. Tracing is inactive.")

    def trace_incident(
        self,
        table_name: str,
        severity: str,
        consecutive_hours: int,
        prompt: str,
        completion: str,
        model: str,
        start_time_sec: float,
        end_time_sec: float,
        usage: Optional[Dict[str, int]] = None
    ) -> Optional[str]:
        """
        Emits an OpenTelemetry trace representing a Claude AIOps diagnosis.
        Returns the trace_id upon successful ingestion, or None.
        """
        if not self.is_enabled:
            return None

        trace_id = uuid.uuid4().hex
        span_id = uuid.uuid4().hex[:16]

        start_nano = str(int(start_time_sec * 1e9))
        end_nano = str(int(end_time_sec * 1e9))

        attributes = [
            {"key": "service.name", "value": {"stringValue": "aiops-table-monitor"}},
            {"key": "gen_ai.system", "value": {"stringValue": "anthropic"}},
            {"key": "gen_ai.request.model", "value": {"stringValue": model}},
            {"key": "input.value", "value": {"stringValue": prompt}},
            {"key": "output.value", "value": {"stringValue": completion}},
            {"key": "aiops.table", "value": {"stringValue": table_name}},
            {"key": "aiops.severity", "value": {"stringValue": severity}},
            {"key": "aiops.consecutive_hours", "value": {"intValue": consecutive_hours}},
        ]

        if usage:
            if "input" in usage:
                attributes.append({"key": "gen_ai.usage.prompt_tokens", "value": {"intValue": usage["input"]}})
            if "output" in usage:
                attributes.append({"key": "gen_ai.usage.completion_tokens", "value": {"intValue": usage["output"]}})
            if "total" in usage:
                attributes.append({"key": "gen_ai.usage.total_tokens", "value": {"intValue": usage["total"]}})

        payload = {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [
                            {"key": "service.name", "value": {"stringValue": "aiops-table-monitor"}},
                            {"key": "service.version", "value": {"stringValue": "1.0.0"}}
                        ]
                    },
                    "scopeSpans": [
                        {
                            "scope": {
                                "name": "aiops-claude-analyzer",
                                "version": "1.0.0"
                            },
                            "spans": [
                                {
                                    "traceId": trace_id,
                                    "spanId": span_id,
                                    "name": f"{table_name} Incident Diagnosis",
                                    "kind": 1,
                                    "startTimeUnixNano": start_nano,
                                    "endTimeUnixNano": end_nano,
                                    "attributes": attributes,
                                    "status": {"code": 1}
                                }
                            ]
                        }
                    ]
                }
            ]
        }

        url = f"{self.base_url}/api/public/otel/v1/traces"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.secret_key}",
                "Content-Type": "application/json"
            },
            method="POST"
        )

        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                if resp.status in (200, 202):
                    logger.info(f"Langfuse trace exported successfully: {trace_id}")
                    return trace_id
                else:
                    logger.warning(f"Langfuse responded with status: {resp.status}")
        except urllib.error.HTTPError as e:
            logger.warning(f"Langfuse HTTP error {e.code}: {e.read().decode()[:200]}")
        except Exception as e:
            logger.warning(f"Failed to export trace to Langfuse: {e}")

        return None
