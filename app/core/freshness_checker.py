"""Document date extraction, typed date-label detection, and temporal freshness evaluation."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Protocol

from app.api.schemas import WarningItem

_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})(?=$|[^\d])")
_PDF_DATE_RE = re.compile(r"^D:(\d{4})(\d{2})(\d{2})")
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
    r"\b(superseded|amended|repealed|suspended|effective|replaced\s+by|archived|deprecated|outdated|expired)\b",
    re.IGNORECASE,
)
_LABELED_DATE_CUE_RE = re.compile(
    r"\b(publication\s+date|effective\s+date|takes?\s+effect|last\s+modified|"
    r"updated(?:\s+on)?|published(?:\s+on)?|announced(?:\s+on)?|"
    r"amended(?:\s+on)?|superseded(?:\s+on|\s+by)?|repealed(?:\s+on)?|"
    r"suspended(?:\s+on)?|expired(?:\s+on)?|deadline)\b",
    re.IGNORECASE,
)

# Canonical typed date extraction (label -> normalized type).
_TYPED_DATE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("effective_date", re.compile(r"\b(?:effective\s+date|effective|with\s+effect\s+from|takes?\s+effect(?:\s+on)?)\s*[:\-]?\s*([^\n.;]{4,35})", re.I)),
    ("release_date", re.compile(r"\b(?:release\s+date|released(?:\s+on)?|initial\s+release(?:\s+date)?)\s*[:\-]?\s*([^\n.;]{4,35})", re.I)),
    ("publication_date", re.compile(r"\b(?:publication\s+date|published(?:\s+on)?)\s*[:\-]?\s*([^\n.;]{4,35})", re.I)),
    ("updated", re.compile(r"\b(?:updated(?:\s+on)?|last\s+updated)\s*[:\-]?\s*([^\n.;]{4,35})", re.I)),
    ("last_modified", re.compile(r"\b(?:last\s+modified|modified(?:\s+on)?)\s*[:\-]?\s*([^\n.;]{4,35})", re.I)),
    ("amended", re.compile(r"\b(?:amended(?:\s+on)?)\s*[:\-]?\s*([^\n.;]{4,35})", re.I)),
    ("archived_date", re.compile(r"\b(?:archived(?:\s+on)?|archive\s+date|snapshot\s+date)\s*[:\-]?\s*([^\n.;]{4,35})", re.I)),
    ("superseded", re.compile(r"\b(?:superseded(?:\s+on|\s+by)?)\s*[:\-]?\s*([^\n.;]{4,35})", re.I)),
    ("suspended", re.compile(r"\b(?:suspended(?:\s+on)?)\s*[:\-]?\s*([^\n.;]{4,35})", re.I)),
    ("repealed", re.compile(r"\b(?:repealed(?:\s+on)?)\s*[:\-]?\s*([^\n.;]{4,35})", re.I)),
    ("expired", re.compile(r"\b(?:expired(?:\s+on)?|expires?(?:\s+on)?)\s*[:\-]?\s*([^\n.;]{4,35})", re.I)),
    ("announced", re.compile(r"\b(?:announced(?:\s+on)?)\s*[:\-]?\s*([^\n.;]{4,35})", re.I)),
    ("deadline", re.compile(r"\b(?:deadline(?:\s+is|\s+on)?)\s*[:\-]?\s*([^\n.;]{4,35})", re.I)),
]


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


def extract_labeled_dates(text: str | None) -> dict[str, list[str]]:
    """Extract ISO dates grouped by semantic date role (e.g., `effective_date`, `amended`)."""
    if not text:
        return {}
    grouped: dict[str, list[str]] = {}
    for label, pattern in _TYPED_DATE_PATTERNS:
        for snippet in pattern.findall(text):
            iso = extract_iso_date(snippet)
            if iso:
                bucket = grouped.setdefault(label, [])
                if iso not in bucket:
                    bucket.append(iso)
    return grouped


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

    pdf_match = _PDF_DATE_RE.match(raw)
    if pdf_match:
        parsed = _safe_date(int(pdf_match.group(1)), int(pdf_match.group(2)), int(pdf_match.group(3)))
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
    """Date, temporal label metadata, staleness, and normalized freshness score."""

    effective_date: str | None = None  # YYYY-MM-DD
    is_outdated: bool = False
    freshness_score: float = 0.5
    contradictory_dates: bool = False
    reason: str = "No publication date available."
    date_labels: list[str] = field(default_factory=list)
    labeled_dates: dict[str, list[str]] = field(default_factory=dict)
    status_flags: list[str] = field(default_factory=list)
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
    """Explainable temporal freshness scorer integrating typed date-label detection."""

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

        date_labels = detect_date_labels(content)
        labeled_dates = extract_labeled_dates(content)
        status_flags: list[str] = []
        for flag in ("superseded", "suspended", "repealed", "expired", "amended", "replaced"):
            if flag in labeled_dates or any(flag in lbl for lbl in date_labels):
                status_flags.append(flag)
        if re.search(r"\breplaced\s+by\b", content or "", re.IGNORECASE) and "replaced" not in status_flags:
            status_flags.append("replaced")

        parsed_declared = extract_iso_date(declared_date)
        parsed_modified = extract_iso_date(last_modified)
        parsed_content = extract_iso_date(content)

        # Select the best authoritative date without letting a future announcement
        # overwrite an active effective date or fabricating a missing date.
        active_effective_dates = [
            d for d in labeled_dates.get("effective_date", [])
            if date.fromisoformat(d) <= today
        ]
        future_effective_dates = [
            d for d in labeled_dates.get("effective_date", [])
            if date.fromisoformat(d) > today
        ]
        release_candidates = labeled_dates.get("release_date", [])
        published_candidates = labeled_dates.get("publication_date", [])
        archived_candidates = labeled_dates.get("archived_date", [])

        active_amended_dates = [
            d for d in labeled_dates.get("amended", [])
            if date.fromisoformat(d) <= today
        ]
        if active_effective_dates:
            effective_date = max(active_effective_dates)
        elif active_amended_dates and (not parsed_declared or max(active_amended_dates) > parsed_declared):
            effective_date = max(active_amended_dates)
        elif release_candidates and not parsed_declared:
            effective_date = max(release_candidates)
        elif parsed_declared:
            effective_date = parsed_declared
        elif published_candidates:
            effective_date = max(published_candidates)
        elif labeled_dates.get("amended"):
            effective_date = max(labeled_dates["amended"])
        elif parsed_modified:
            effective_date = parsed_modified
        elif future_effective_dates:
            effective_date = min(future_effective_dates)
        elif is_historical and archived_candidates:
            effective_date = max(archived_candidates)
        elif is_historical:
            effective_date = parsed_content
        else:
            # Avoid promoting an incidental body-text or archive-only date
            # to the document's publication/effective date when no label or metadata exists.
            effective_date = None

        # Check contradiction specifically between declared metadata and labeled pub/effective date.
        contradictory = False
        if parsed_declared and active_effective_dates and parsed_declared not in active_effective_dates:
            contradictory = True
            warnings.append(
                WarningItem(
                    code="other",
                    detail=(
                        f"Publication metadata date ({parsed_declared}) differs from effective date "
                        f"({max(active_effective_dates)})."
                    )[:300],
                )
            )
        elif parsed_declared and parsed_content and parsed_declared != parsed_content and not future_effective_dates:
            contradictory = True
            warnings.append(
                WarningItem(
                    code="other",
                    detail=f"Source metadata date ({parsed_declared}) differs from text date ({parsed_content}).",
                )
            )

        if future_effective_dates:
            warnings.append(
                WarningItem(
                    code="other",
                    detail=f"References future effective date ({min(future_effective_dates)}); verify currently active rule."[:300],
                )
            )

        has_supersede_cue = bool(_SUPERCEDE_CUE_RE.search(content or ""))
        if any(f in status_flags for f in ("superseded", "repealed", "expired")):
            warnings.append(
                WarningItem(
                    code="outdated",
                    detail=f"Text includes temporal status cue(s): {', '.join(status_flags)}."[:300],
                )
            )

        if effective_date is None:
            score = 0.35 if max_age_days is not None else 0.50
            if is_historical:
                score = 0.55
            return FreshnessAssessment(
                effective_date=None,
                is_outdated=any(f in status_flags for f in ("superseded", "repealed", "expired")),
                freshness_score=score,
                contradictory_dates=contradictory,
                reason="Publication date unavailable (not fabricated).",
                date_labels=date_labels,
                labeled_dates=labeled_dates,
                status_flags=status_flags,
                warnings=warnings,
            )

        doc_date = date.fromisoformat(effective_date)
        age_days = (today - doc_date).days
        is_outdated = any(f in status_flags for f in ("superseded", "repealed", "expired", "replaced"))

        if age_days < 0:
            # Future effective announcements should stay slightly below active current rules.
            score = 0.72 if not is_historical else 0.65
            reason = f"References future effective date {effective_date}."
        elif max_age_days is not None:
            if age_days <= max_age_days and not is_outdated:
                ratio = age_days / max(max_age_days, 1)
                score = round(1.0 - 0.25 * ratio, 4)
                reason = f"Within requested {max_age_days}-day freshness window ({effective_date})."
            else:
                is_outdated = True
                overshoot = min(1.0, max(0, age_days - max_age_days) / max(max_age_days, 30))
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

        if any(f in status_flags for f in ("superseded", "repealed", "expired", "replaced")):
            score = min(score, 0.30)
            reason = f"Marked with status ({', '.join(status_flags)}); active date {effective_date}."
        elif "suspended" in status_flags:
            score = min(score, 0.60)
            reason = f"Mentions suspension; verify active provision as of {effective_date}."
        elif has_supersede_cue and not parsed_declared and not active_effective_dates and parsed_modified:
            score = min(score, 0.55)
            reason = f"Modified header {effective_date}, but text mentions amendment/suspension cues."

        return FreshnessAssessment(
            effective_date=effective_date,
            is_outdated=is_outdated,
            freshness_score=round(max(0.0, min(1.0, score)), 4),
            contradictory_dates=contradictory,
            reason=reason,
            date_labels=date_labels,
            labeled_dates=labeled_dates,
            status_flags=status_flags,
            warnings=warnings,
        )
