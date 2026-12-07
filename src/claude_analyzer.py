"""
Claude AIOps Diagnostic Analyzer with Langfuse Tracing
======================================================
Interacts with the Anthropic Claude API to generate root-cause diagnostics
and actionable triage instructions, while tracing every invocation to Langfuse.
"""

import time
import logging
from typing import Dict, Any, List, Optional, Tuple

try:
    import anthropic
    ANTHROPIC_AVAILABLE = True
except ImportError:
    ANTHROPIC_AVAILABLE = False

from langfuse_tracer import LangfuseTracer

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are an expert AIOps and Site Reliability Engineer investigating an automated alert for a mission-critical data pipeline.

Your role is to diagnose why records suddenly stopped arriving in the monitored database table.

GUIDELINES:
1. Maximum 200 words total. Plain text suitable for instant email delivery.
2. Structure your output with these exact 3 short sections:
   - SUMMARY: One sentence stating what stopped, the drop magnitude, and timestamp.
   - LIKELY CAUSES: 2 to 3 ranked hypotheses based strictly on the provided trend and log evidence.
   - IMMEDIATE TRIAGE: 2 to 3 concrete, actionable verification checks for the on-call engineer.
3. If the provided error logs do not reveal a direct root cause, explicitly state: "No direct application crash detected in recent logs. Likely upstream ingestion stall, queue consumer blockage, or credential/network failure."
4. Never invent or hallucinate error messages or internal system names not present in the input.
5. Be concise, direct, and pragmatic.
"""


class ClaudeAnalyzer:
    def __init__(
        self,
        api_key: str,
        primary_model: str = "claude-3-7-sonnet-20250219",
        fallback_model: str = "claude-3-5-haiku-20241022",
        timeout_seconds: float = 15.0,
        tracer: Optional[LangfuseTracer] = None
    ):
        if not ANTHROPIC_AVAILABLE:
            raise ImportError("The 'anthropic' package is not installed. Run 'pip install anthropic'.")
        self.client = anthropic.Anthropic(api_key=api_key, timeout=timeout_seconds)
        self.primary_model = primary_model
        self.fallback_model = fallback_model
        self.tracer = tracer or LangfuseTracer()

    def analyze_incident(
        self,
        table_name: str,
        consecutive_hours: int,
        current_hour_count: int,
        hourly_trend: List[Dict[str, Any]],
        error_logs: List[str],
        is_escalation: bool = False
    ) -> str:
        """
        Sends telemetry and sanitized logs to Claude for rapid incident diagnosis,
        and records an observability trace in Langfuse.
        """
        trend_summary = "\n".join([
            f"  - {entry.get('hour', 'N/A')}: {entry.get('count', 0):,} records"
            for entry in hourly_trend
        ]) or "  - No historical trend available"

        logs_formatted = "\n".join([f"  [{i+1}] {line}" for i, line in enumerate(error_logs)]) or "  (No application error logs captured in window)"

        urgency_label = "LEVEL 2 - MANAGER ESCALATION" if is_escalation else "LEVEL 1 - OPS ALERT"

        user_content = f"""INCIDENT REPORT: [{urgency_label}]
Target Table: {table_name}
Breach Condition: Zero records received (Count = {current_hour_count})
Consecutive Breaching Hours: {consecutive_hours} hour(s)

HOURLY INGESTION TREND (Past 6 Hours):
{trend_summary}

RECENT APPLICATION / PIPELINE ERROR LOGS (Sanitized):
{logs_formatted}

Please provide an urgent technical diagnosis and triage instructions according to your operational guidelines.
"""
        start_time = time.time()
        diagnosis_text = ""
        model_used = self.primary_model
        usage_dict = None

        try:
            diagnosis_text, usage_dict = self._call_claude(self.primary_model, user_content)
        except Exception as e:
            logger.warning(f"Primary model {self.primary_model} failed: {e}. Attempting fallback {self.fallback_model}...")
            try:
                model_used = self.fallback_model
                diagnosis_text, usage_dict = self._call_claude(self.fallback_model, user_content)
            except Exception as fallback_err:
                logger.error(f"Fallback model failed as well: {fallback_err}")
                diagnosis_text = (
                    "DIAGNOSTIC SUMMARY: Automated diagnosis unavailable (LLM connection error).\n"
                    "IMMEDIATE ACTION: Monitored table has recorded 0 transactions for "
                    f"{consecutive_hours} consecutive hour(s). Check upstream ingestion queue, "
                    "database write permissions, and pipeline consumers immediately."
                )

        end_time = time.time()

        # Emit observability trace to Langfuse
        if self.tracer and self.tracer.is_enabled:
            self.tracer.trace_incident(
                table_name=table_name,
                severity=urgency_label,
                consecutive_hours=consecutive_hours,
                prompt=user_content,
                completion=diagnosis_text,
                model=model_used,
                start_time_sec=start_time,
                end_time_sec=end_time,
                usage=usage_dict
            )

        return diagnosis_text

    def _call_claude(self, model: str, user_content: str) -> Tuple[str, Optional[Dict[str, int]]]:
        response = self.client.messages.create(
            model=model,
            max_tokens=400,
            temperature=0.2,
            system=SYSTEM_PROMPT,
            messages=[
                {"role": "user", "content": user_content}
            ]
        )
        text_blocks = [block.text for block in response.content if hasattr(block, 'text')]
        result_text = "\n".join(text_blocks).strip()

        usage = None
        if hasattr(response, "usage") and response.usage:
            usage = {
                "input": getattr(response.usage, "input_tokens", 0),
                "output": getattr(response.usage, "output_tokens", 0),
                "total": getattr(response.usage, "input_tokens", 0) + getattr(response.usage, "output_tokens", 0)
            }

        return result_text, usage
