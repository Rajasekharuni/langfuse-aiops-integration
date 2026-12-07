"""
Data Sanitizer & PII Redactor
=============================
Redacts credentials, tokens, sensitive identifiers, and PII from log lines
and payloads locally BEFORE sending diagnostic data to LLMs or Langfuse.
"""

import re
from typing import List

PATTERNS = [
    # Authorization headers & Bearer tokens
    (re.compile(r'(?i)(bearer\s+)[a-zA-Z0-9_\-\.]{15,}'), r'\1<redacted_token>'),
    (re.compile(r'(?i)(authorization:\s*)[^\s,]+'), r'\1<redacted>'),

    # Secrets, API keys, passwords, private keys
    (re.compile(r'(?i)("?(?:api[_-]?key|secret[_-]?key|secret|password|access[_-]?token|client[_-]?secret|auth[_-]?token|private[_-]?key)"?\s*[:=]\s*)"[^"]+"'), r'\1"<redacted>"'),
    (re.compile(r'(?i)("?(?:api[_-]?key|secret[_-]?key|secret|password|access[_-]?token|client[_-]?secret|auth[_-]?token|private[_-]?key)"?\s*[:=]\s*)[^\s,;}]+'), r'\1<redacted>'),

    # JWT tokens
    (re.compile(r'eyJ[a-zA-Z0-9_-]{10,}\.eyJ[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}'), '<jwt>'),

    # Email addresses
    (re.compile(r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+'), '<email>'),

    # Phone numbers
    (re.compile(r'(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}'), '<phone>'),

    # Payment card / PAN numbers
    (re.compile(r'\b(?:\d[ -]*?){13,19}\b'), '<card_or_pan>'),

    # Customer and Account IDs
    (re.compile(r'(?i)(account[_-]?id|customer[_-]?id)(\s*[:=]\s*["\']?)[a-zA-Z0-9_\-]{8,}'), r'\1\2<id_redacted>')
]


def sanitize_text(text: str) -> str:
    """Applies regex sanitization to a single string."""
    if not text:
        return ""
    sanitized = text
    for pattern, replacement in PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    return sanitized


def sanitize_log_lines(logs: List[str]) -> List[str]:
    """Sanitizes a list of log entries."""
    return [sanitize_text(line) for line in logs]
