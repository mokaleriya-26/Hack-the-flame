"""Prompt-injection detection and untrusted-content isolation interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from app.api.schemas import WarningItem


@dataclass(slots=True)
class SecurityScanResult:
    """Outcome of inspecting untrusted webpage content for prompt injections."""

    sanitized_text: str
    injection_detected: bool = False
    warnings: list[WarningItem] = field(default_factory=list)


class SecurityFilter(Protocol):
    """Contract for flagging hidden instructions and protecting downstream agents."""

    def scan(self, content: str, source_url: str | None = None) -> SecurityScanResult:
        """Inspect content for prompt-injection attempts and return warnings."""
        ...
