"""Document date extraction and temporal/freshness evaluation."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Protocol

from app.api.schemas import WarningItem

_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})(?=$|[^\d])")
_MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}
_DMY_TEXT_RE = re.compile(
    r"\b(\d{1,2})\s+(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{4})\b",
    re.IGNORECASE,
)
_MDY_TEXT_RE = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2}),?\s+(\d{4})\b",
    re.IGNORECASE,
)
_SUPERCEDE_CUE_RE = re.compile(
    r"\b(superseded|amended|repealed|suspended|effective|replaced\s+by|archived|deprecated|outdated)\b",
    re.IGNORECASE,
)
_LABELED_DATE_CUE_RE = re.compile(
    r"\b(effective\s+date|takes?\s+effect|updated(?:\s+on)?|published(?:\s+on)?|"
    r"announced(?:\s+on)?|amended(?:\s+on)?|superseded(?:\s+on|\s+by)?|"
    r"repealed(?:\s+on)?|suspended(?:\s+on)?)\b",
    re.IGNORECASE,
)


def detect_date_labels(text: str | None) -> list[str]:
    """Return normalized date-type labels found in `text` (effective, updated, superseded, etc.)."""
    if not text:
        return []
    labels: list[str] = []
    seen: set[str] = set()
    for match in _LABELED_DATE_CUE_RE.findall(text):
        norm = re.sub(r"\s+", " ", match.lower()).strip()
        if norm not in seen:
            seen.add(norm)
            labels.append(norm)
    return labels


def _safe_date(year: int, month: int, day: int) -> date | None:
    if not (1900 <= year <= 2150):
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def extract_iso_date(text: str | None) -> str | None:
    """Extract the first valid `YYYY-MM-DD` date from ISO, RFC 2822, or prose text.

    Returns `None` when no valid date is found (never fabricates dates).
    """
    if not text:
        return None
    raw = text.strip()
    if not raw:
        return None

    iso_match = _ISO_DATE_RE.search(raw)
    if iso_match:
        parsed = _safe_date(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3)))
        if parsed:
            return parsed.isoformat()

    dmy_match = _DMY_TEXT_RE.search(raw)
    if dmy_match:
        month = _MONTH_MAP[dmy_match.group(2).lower()]
        parsed = _safe_date(int(dmy_match.group(3)), month, int(dmy_match.group(1)))
        if parsed:
            return parsed.isoformat()

    mdy_match = _MDY_TEXT_RE.search(raw)
    if mdy_match:
        month = _MONTH_MAP[mdy_match.group(1).lower()]
        parsed = _safe_date(int(mdy_match.group(3)), month, int(mdy_match.group(2)))
        if parsed:
            return parsed.isoformat()

    # HTTP Last-Modified RFC 2822 header fallback (e.g., "Wed, 21 Oct 2015 07:28:00 GMT")
    try:
        dt = parsedate_to_datetime(raw)
        if dt and 1900 <= dt.year <= 2150:
            return dt.date().isoformat()
    except Exception:
        pass

    return None


@dataclass(slots=True)
class FreshnessAssessment:
    """Date, staleness, and normalized freshness score for a source or slice."""

    effective_date: str | None = None  # YYYY-MM-DD
    is_outdated: bool = False
    freshness_score: float = 0.5
    contradictory_dates: bool = False
    reason: str = "No publication date available."
    warnings: list[WarningItem] = field(default_factory=list)


class FreshnessChecker(Protocol):
    """Contract for detecting publication/effective dates and outdated content."""

    def assess(
        self,
        content: str,
        declared_date: str | None = None,
        max_age_days: int | None = None,
        reference_date: date | None = None,
    ) -> FreshnessAssessment:
        """Extract/validate an ISO date and flag stale or superseded information."""
        ...


class DefaultFreshnessChecker:
    """Explainable freshness scorer distinguishing published dates from retrieval time."""

    def assess(
        self,
        content: str,
        declared_date: str | None = None,
        max_age_days: int | None = None,
        reference_date: date | None = None,
        *,
        last_modified: str | None = None,
        prefers_freshness: bool = False,
        is_historical: bool = False,
    ) -> FreshnessAssessment:
        today = reference_date or datetime.now(timezone.utc).date()
        warnings: list[WarningItem] = []

        parsed_declared = extract_iso_date(declared_date)
        parsed_modified = extract_iso_date(last_modified)
        parsed_content = extract_iso_date(content)

        # Prefer explicit publication date over HTTP Last-Modified over prose extraction.
        # Never substitute today's retrieval timestamp for a missing publication date.
        effective_date = parsed_declared or parsed_modified or parsed_content
        contradictory = bool(
            parsed_declared and parsed_content and parsed_declared != parsed_content
        )
        has_supersede_cue = bool(_SUPERCEDE_CUE_RE.search(content or ""))

        if contradictory:
            warnings.append(
                WarningItem(
                    code="other",
                    detail=f"Source metadata date ({parsed_declared}) differs from text date ({parsed_content}).",
                )
            )

        if effective_date is None:
            score = 0.35 if max_age_days is not None else 0.50
            if is_historical:
                score = 0.55
            return FreshnessAssessment(
                effective_date=None,
                is_outdated=False,
                freshness_score=score,
                contradictory_dates=contradictory,
                reason="Publication date unavailable (not fabricated).",
                warnings=warnings,
            )

        doc_date = date.fromisoformat(effective_date)
        age_days = (today - doc_date).days
        is_outdated = False

        if age_days < 0:
            # Future effective date (e.g., scheduled amendment)
            score = 0.85 if not is_historical else 0.65
            reason = f"References future effective date {effective_date}."
        elif max_age_days is not None:
            if age_days <= max_age_days:
                # Linearly reward recency within the requested window [0.75..1.0].
                ratio = age_days / max(max_age_days, 1)
                score = round(1.0 - 0.25 * ratio, 4)
                reason = f"Within requested {max_age_days}-day freshness window ({effective_date})."
            else:
                is_outdated = True
                overshoot = min(1.0, (age_days - max_age_days) / max(max_age_days, 30))
                score = round(max(0.05, 0.35 - 0.30 * overshoot), 4)
                reason = f"Older than requested {max_age_days}-day window ({effective_date}, {age_days}d old)."
                warnings.append(
                    WarningItem(
                        code="outdated",
                        detail=f"Document date {effective_date} exceeds {max_age_days}-day freshness limit.",
                    )
                )
        elif is_historical:
            score = 0.70
            reason = f"Dated {effective_date}; historical query does not penalize age."
        elif prefers_freshness:
            if age_days <= 30:
                score = 1.0
            elif age_days <= 180:
                score = 0.85
            elif age_days <= 365:
                score = 0.70
            elif age_days <= 730:
                score = 0.45
            else:
                score = 0.25
                is_outdated = True
            reason = f"Dated {effective_date} ({age_days}d old)."
        else:
            if age_days <= 180:
                score = 0.85
            elif age_days <= 730:
                score = 0.65
            elif age_days <= 1825:
                score = 0.50
            else:
                score = 0.40
            reason = f"Dated {effective_date}."

        if has_supersede_cue and not parsed_declared and parsed_modified:
            # Guard against legal/regulatory pages seeming "current" just from crawl/Last-Modified.
            score = min(score, 0.55)
            reason = f"Modified header {effective_date}, but text mentions amendment/suspension cues."

        return FreshnessAssessment(
            effective_date=effective_date,
            is_outdated=is_outdated,
            freshness_score=round(max(0.0, min(1.0, score)), 4),
            contradictory_dates=contradictory,
            reason=reason,
            warnings=warnings,
        )
