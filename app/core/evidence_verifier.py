"""Evidence grounding, quote verification, and internal conflict detection."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal, Protocol

from app.api.schemas import WarningItem
from app.core.freshness_checker import extract_iso_date
from app.core.source_comparator import ComparableSource, SourceComparator
from app.core.trust_scorer import TrustScorer, analyze_source_authenticity

VerificationStatus = Literal[
    "supported",
    "related_only",
    "missing_evidence",
    "contradictory",
    "superseded",
    "unqueried",
]

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9§]{2,}")
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
        "has", "have", "had", "not", "but", "can", "may", "will", "what", "when",
        "where", "which", "who", "how", "does", "did", "per", "into", "about",
    }
)
_STRUCTURED_EVIDENCE_RE = re.compile(
    r"(?:[$€£]\s?\d|\d+(?:\.\d+)?\s*(?:%|ms|mb|gb|kb|req/s|rps|jobs?/day|jobs?/s|p95|p99|weeks?|days?|months?)|"
    r"\b(?:lot|batch)\s+[A-Z0-9\-]+|\b\d+\s+F\.\s*(?:2d|3d|4th)\s+\d+|\b\d+\s+U\.S\.\s+\d+|"
    r"\b(?:held\s+that|holding|concluded\s+that|effective\s+date|recalled|reason)\b)",
    re.IGNORECASE,
)
_NUM_WITH_UNIT_RE = re.compile(
    r"([$€£]\s?\d+(?:,\d{3})*(?:\.\d+)?|\b\d+(?:\.\d+)?\s*%|\b\d+(?:\.\d+)?\s*(?:ms|mb|gb|kb|weeks?|days?|months?|years?|req/s|rps|jobs?/day)\b)",
    re.IGNORECASE,
)
_NEGATION_RE = re.compile(r"\b(no|not|never|none|without|cannot|doesn't|does\s+not|did\s+not|denied|rejected|neither)\b", re.IGNORECASE)
_LEGAL_HOLDING_RE = re.compile(
    r"\b(?:we\s+(?:hold|conclude|find|decline\s+to|reject|affirm|reverse|vacate)|"
    r"this\s+court\s+(?:holds?|concludes?|finds?|declines?\s+to|rejects?)|"
    r"held\s+that|it\s+is\s+settled\s+that|therefore,?\s+we\s+hold)\b",
    re.IGNORECASE,
)
_PARTY_ARGUMENT_RE = re.compile(
    r"\b(?:appellant|appellee|petitioner|respondent|plaintiff|defendant|counsel|government|agency)\s+"
    r"(?:argues?|argued|contends?|contended|claims?|claimed|asserts?|asserted|alleges?|alleged|submits?|submitted)\b",
    re.IGNORECASE,
)
_NEGATIVE_HOLDING_RE = re.compile(
    r"\b(?:no\s+(?:constitutional|statutory|private)\s+right|"
    r"does\s+not\s+(?:give|grant|guarantee|create|establish|provide|require)|"
    r"decline\s+to\s+(?:recognize|hold|extend|adopt)|"
    r"reject(?:s|ed)?\s+(?:the|this)\s+(?:argument|claim|contention)|"
    r"not\s+entitled\s+to)\b",
    re.IGNORECASE,
)


def _content_tokens(text: str) -> set[str]:
    return {
        t.lower()
        for t in _TOKEN_RE.findall(text or "")
        if len(t) >= 3 and t.lower() not in _STOPWORDS and not t.isdigit()
    }


def _normalize_numeric_token(raw: str) -> tuple[str, str]:
    cleaned = re.sub(r"[\s,]+", "", raw.lower())
    m = re.match(r"([$€£]?)(\d+(?:\.\d+)?)([a-z/%]*)", cleaned)
    if not m:
        return (cleaned, "")
    prefix, value, suffix = m.groups()
    unit = prefix or suffix.rstrip("s")
    return (unit, value)


def _detect_internal_conflicts(sentences: list[str]) -> list[str]:
    """Detect subject-scoped numeric or date conflicts across sentences in one slice."""
    conflicts: list[str] = []
    # Track (unit -> [(value, tokens, snippet)]) and dates [(iso_date, tokens)].
    nums_by_unit: dict[str, list[tuple[str, set[str]]]] = {}
    dates_seen: list[tuple[str, set[str]]] = []

    for sent in sentences:
        toks = _content_tokens(sent)
        if len(toks) < 2:
            continue
        for raw_num in _NUM_WITH_UNIT_RE.findall(sent):
            unit, val = _normalize_numeric_token(raw_num)
            if not unit:
                continue
            existing = nums_by_unit.setdefault(unit, [])
            for prev_val, prev_toks in existing:
                # Require >= 2 shared subject tokens so e.g. "$5 minimum" vs "$0.30/M" don't collide.
                if prev_val != val and len(toks & prev_toks) >= 2:
                    msg = f"numeric_conflict({unit}:{prev_val}_vs_{val})"
                    if msg not in conflicts:
                        conflicts.append(msg)
            existing.append((val, toks))

        iso = extract_iso_date(sent)
        if iso:
            for prev_date, prev_toks in dates_seen:
                if prev_date != iso and len(toks & prev_toks) >= 3:
                    # Only flag when both sentences appear to assert the same fact (no amend/suspend cue).
                    if not re.search(r"\b(amend|supersed|suspend|repeal|previously|formerly|effective|until|after|before)\b", sent, re.I):
                        msg = f"date_conflict({prev_date}_vs_{iso})"
                        if msg not in conflicts:
                            conflicts.append(msg)
            dates_seen.append((iso, toks))

    return conflicts[:3]


_STALE_SUPERSEDED_RE = re.compile(
    r"\b(?:superseded\s+by|replaced\s+by|obsoleted\s+by|repealed\s+by|no\s+longer\s+in\s+effect|deprecated\s+in\s+favor\s+of|archived\s+and\s+no\s+longer)\b",
    re.IGNORECASE,
)
_HEDGE_QUALIFIER_RE = re.compile(
    r"\b(?:up\s+to|at\s+most|as\s+much\s+as|maximum\s+of|no\s+more\s+than|under|less\s+than)\b",
    re.IGNORECASE,
)
_LINK_CITATION_ONLY_RE = re.compile(
    r"(?:\b(?:see|refer\s+to|read|check|visit)\s+(?:the\s+)?(?:linked|external|attached|following)\s+(?:study|paper|report|article|source|link)\b|"
    r"\baccording\s+to\s+(?:a|an|the)\s+(?:linked\s+)?(?:study|report|paper)\s+(?:at|on|in)\s+https?://)",
    re.IGNORECASE,
)
_YEAR_4_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_ENTITY_OR_PLAN_RE = re.compile(
    r"\b(?:plan\s+[A-Za-z0-9-]+|tier[- ]?[A-Za-z0-9]+|model\s+[A-Za-z0-9-]+|[A-Z][a-zA-Z0-9]{2,})\b"
)


def _extract_claim_quantities(text: str) -> tuple[list[tuple[str, str]], set[str]]:
    """Return `(normalized_unit_values, iso_or_year_dates)` present in `text`."""
    unit_vals: list[tuple[str, str]] = []
    for raw in _NUM_WITH_UNIT_RE.findall(text or ""):
        unit, val = _normalize_numeric_token(raw)
        if unit and val:
            unit_vals.append((unit, val))
    dates: set[str] = set()
    iso = extract_iso_date(text or "")
    if iso:
        dates.add(iso)
    for y in _YEAR_4_RE.findall(text or ""):
        dates.add(y)
    return unit_vals, dates


def _is_keyword_stuffed(sentence: str) -> bool:
    words = [w.lower() for w in _TOKEN_RE.findall(sentence or "")]
    if len(words) < 8:
        return False
    unique_ratio = len(set(words)) / len(words)
    return unique_ratio < 0.45 and not _STRUCTURED_EVIDENCE_RE.search(sentence)


@dataclass(slots=True)
class SourceEvidenceRecord:
    """Structured claim-evidence record preserving exact quotation and provenance."""

    claim: str
    source_url: str
    quote: str
    source_date: str | None
    authenticity_kind: str
    trust_score: float
    status: VerificationStatus
    is_corroborated: bool = False
    conflicts: list[str] = field(default_factory=list)


@dataclass(slots=True)
class MultiSourceVerificationReport:
    """Aggregated cross-source verification outcome without counting copies as corroboration."""

    claim: str
    status: VerificationStatus
    independent_clusters: int
    supporting_clusters: int
    corroborated: bool
    records: list[SourceEvidenceRecord] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    summary: str = ""


@dataclass(slots=True)
class EvidenceAssessment:
    """Grounded verification outcome produced by `DefaultEvidenceVerifier`."""

    trust_score: float
    supporting_quotes: list[str] = field(default_factory=list)
    status: VerificationStatus = "unqueried"
    conflicts: list[str] = field(default_factory=list)
    summary: str = ""
    warnings: list[WarningItem] = field(default_factory=list)
    authenticity_kind: str = "secondary_legit"
    source_date: str | None = None
    is_stale: bool = False
    records: list[SourceEvidenceRecord] = field(default_factory=list)


class EvidenceVerifier(Protocol):
    """Contract for grounding extracted slices and assessing source authority."""

    def verify(
        self,
        url: str,
        content: str,
        query: str | None = None,
        *,
        source_date: str | None = None,
    ) -> EvidenceAssessment:
        """Evaluate credibility and extract supporting evidence metadata."""
        ...


class DefaultEvidenceVerifier:
    """Deterministic, LLM-free evidence verifier with exact substring quote guarantees."""

    def __init__(self, trust_scorer: TrustScorer | None = None) -> None:
        self.trust_scorer = trust_scorer or TrustScorer()

    def verify(
        self,
        url: str,
        content: str,
        query: str | None = None,
        *,
        source_date: str | None = None,
    ) -> EvidenceAssessment:
        auth = analyze_source_authenticity(url, snippet=(content or "")[:500])
        if not content or not content.strip():
            return EvidenceAssessment(
                trust_score=0.0,
                supporting_quotes=[],
                status="missing_evidence",
                conflicts=[],
                summary="No text content available to verify.",
                warnings=[WarningItem(code="partial", detail="Requested slice contains no text content.")],
                authenticity_kind=auth.kind,
                source_date=extract_iso_date(source_date) if source_date else None,
            )

        effective_date = (extract_iso_date(source_date) if source_date else None) or extract_iso_date(content[:1200])
        is_stale = bool(_STALE_SUPERSEDED_RE.search(content))
        trust = self.trust_scorer.score(url=url, snippet=content[:500], published_date=effective_date)
        raw_sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(content) if s.strip()]
        conflicts = _detect_internal_conflicts(raw_sentences)
        warnings: list[WarningItem] = []

        if conflicts:
            warnings.append(
                WarningItem(
                    code="other",
                    detail=f"Possible conflicting values within slice: {', '.join(conflicts)}.",
                )
            )
        if is_stale:
            warnings.append(
                WarningItem(
                    code="outdated",
                    detail="Source text indicates this information may be superseded, repealed, or deprecated.",
                )
            )

        if not query or not query.strip():
            # Keep trust_score and any internal conflict warning without inventing a query.
            return EvidenceAssessment(
                trust_score=trust.score,
                supporting_quotes=[],
                status="contradictory" if conflicts else ("superseded" if is_stale else "unqueried"),
                conflicts=conflicts,
                summary=(
                    f"Conflicting details detected ({', '.join(conflicts)})."
                    if conflicts
                    else (
                        "Source indicates content has been superseded or replaced."
                        if is_stale
                        else f"Trust baseline {trust.score:.2f} (no query provided for claim grounding)."
                    )
                ),
                warnings=warnings,
                authenticity_kind=auth.kind,
                source_date=effective_date,
                is_stale=is_stale,
            )

        q_tokens = _content_tokens(query)
        q_has_neg = bool(_NEGATION_RE.search(query))
        q_unit_vals, q_dates = _extract_claim_quantities(query)
        q_has_hedge = bool(_HEDGE_QUALIFIER_RE.search(query))
        q_entities = {e.lower() for e in _ENTITY_OR_PLAN_RE.findall(query)}
        scored: list[tuple[float, int, str]] = []
        link_only_hit = False
        hedge_mismatch = False
        qty_mismatch_reason: str | None = None

        for sent in raw_sentences:
            if len(sent) < 12 or sent not in content:
                continue
            if _is_keyword_stuffed(sent):
                continue
            s_tokens = _content_tokens(sent)
            overlap_tokens = q_tokens & s_tokens
            if not overlap_tokens:
                continue
            # Reject sentences that merely cite an external link/study without reproducing the finding.
            if _LINK_CITATION_ONLY_RE.search(sent) and not _NUM_WITH_UNIT_RE.search(sent):
                link_only_hit = True
                continue
            overlap = len(overlap_tokens)
            # Keep exact substring of retrieved content (trim cleanly to <= 300 chars if needed).
            quote = sent if len(sent) <= 280 else sent[:280].rsplit(" ", 1)[0]
            if quote not in content:
                quote = sent[:280]
            struct_bonus = 0.75 if _STRUCTURED_EVIDENCE_RE.search(sent) else 0.0
            # Prefer judicial holding sentences over party-argument framing when both match.
            legal_adj = 0.0
            if _LEGAL_HOLDING_RE.search(sent):
                legal_adj += 1.25
            elif _PARTY_ARGUMENT_RE.search(sent):
                legal_adj -= 0.85
            scored.append((overlap + struct_bonus + legal_adj, overlap, quote))

        scored.sort(key=lambda item: (-item[0], -item[1], item[2]))
        quotes = [q for _, _, q in scored[:3]]
        best_overlap = scored[0][1] if scored else 0
        coverage = (best_overlap / max(len(q_tokens), 1)) if q_tokens else 0.0

        # Check numerical, percentage, currency, date, entity-binding, and "up to" hedge fidelity.
        if quotes and (q_unit_vals or q_dates):
            top_quote = quotes[0]
            s_unit_vals, s_dates = _extract_claim_quantities(top_quote)
            # Check same-unit value mismatch (e.g. claim "30 days" vs source "14 days", "$25" vs "$79").
            for qu, qv in q_unit_vals:
                same_unit_vals = [sv for su, sv in s_unit_vals if su == qu]
                if same_unit_vals and qv not in same_unit_vals:
                    qty_mismatch_reason = f"value_mismatch({qu}:{qv}_vs_{same_unit_vals[0]})"
                    conflicts.append(qty_mismatch_reason)
                    break
            # Check if claim asserts a specific entity/plan + value, but the slice binds that entity to another value.
            if qty_mismatch_reason is None and q_entities and q_unit_vals:
                top_l = top_quote.lower()
                if not all(ent in top_l for ent in q_entities):
                    # Check if another sentence binds the claimed entity to a different value.
                    for sent in raw_sentences:
                        sl = sent.lower()
                        if all(ent in sl for ent in q_entities):
                            ent_uv, _ = _extract_claim_quantities(sent)
                            for qu, qv in q_unit_vals:
                                same_u = [sv for su, sv in ent_uv if su == qu]
                                if same_u and qv not in same_u:
                                    qty_mismatch_reason = f"entity_value_mismatch({qu}:{qv}_vs_{same_u[0]})"
                                    conflicts.append(qty_mismatch_reason)
                                    break
                            if qty_mismatch_reason:
                                break
            # Check date mismatch when claim pins a specific ISO date or 4-digit year.
            if qty_mismatch_reason is None and q_dates and s_dates:
                if not (q_dates & s_dates):
                    qty_mismatch_reason = f"date_mismatch({sorted(q_dates)[0]}_vs_{sorted(s_dates)[0]})"
                    conflicts.append(qty_mismatch_reason)
            # Check "up to X%" / "at most X" hedge when claim asserts exact X% / X.
            if qty_mismatch_reason is None and q_unit_vals and not q_has_hedge and _HEDGE_QUALIFIER_RE.search(top_quote):
                if any((qu, qv) in s_unit_vals for qu, qv in q_unit_vals):
                    hedge_mismatch = True

        # Check explicit polarity tension between query and strongest matching sentence.
        # A judicial negative/limiting holding directly answers an affirmative query; keep
        # it as supported with a [limiting/negative holding] qualifier rather than flagging
        # it as an internal contradiction.
        is_negative_holding = bool(
            quotes and _LEGAL_HOLDING_RE.search(quotes[0]) and _NEGATIVE_HOLDING_RE.search(quotes[0])
        )
        polarity_conflict = False
        if quotes and best_overlap >= 2 and not is_negative_holding:
            top_has_neg = bool(_NEGATION_RE.search(quotes[0]))
            if top_has_neg != q_has_neg and re.search(
                r"\b(recall(?:ed)?|right|supports?|supported|allow(?:s|ed)?|required|"
                r"prohibited|includes?|included|charges?|charged|contains?|contained|"
                r"offers?|offered|provides?|provided|covers?|covered|accepts?|accepted|"
                r"enables?|enabled|permits?|permitted|grants?|granted|applies?|applied|"
                r"guarantees?|guaranteed|declares?|declared|expires?|expired|"
                r"announces?|announced|confirms?|confirmed|launch(?:es|ed)?|releases?|released|"
                r"discloses?|disclosed|reports?|reported|approves?|approved|adopts?|adopted|"
                r"bans?|banned|repeals?|repealed|amends?|amended|expands?|expanded)\b",
                query,
                re.I,
            ):
                polarity_conflict = True
                conflicts.append("polarity_tension")

        if conflicts:
            status: VerificationStatus = "contradictory"
            summary = f"Conflicting evidence signals ({', '.join(conflicts[:2])})."
            if polarity_conflict:
                warnings.append(
                    WarningItem(
                        code="other",
                        detail=f"Evidence shows polarity tension against query; inspect quote: \"{quotes[0][:180]}\"",
                    )
                )
        elif not quotes:
            status = "missing_evidence"
            # Missing evidence is NOT proof that a claim is false.
            summary = (
                "Source only cites an external link or study without reproducing the finding."
                if link_only_hit
                else "No directly matching evidence found in this slice (absence does not prove falsehood)."
            )
            warnings.append(
                WarningItem(
                    code="other",
                    detail=summary,
                )
            )
        elif is_stale:
            status = "superseded"
            summary = f"Superseded/stale source (trust={trust.score:.2f}): \"{quotes[0][:160]}\""
        elif hedge_mismatch:
            status = "related_only"
            summary = f"Partial/qualified match ('up to' / upper-bound qualifier in source): \"{quotes[0][:160]}\""
            warnings.append(
                WarningItem(
                    code="other",
                    detail="Source qualifies figure with an upper-bound/hedge ('up to') rather than guaranteeing an exact value.",
                )
            )
        elif q_unit_vals and not any((qu, qv) in _extract_claim_quantities(quotes[0])[0] for qu, qv in q_unit_vals):
            if coverage < 0.35:
                status = "missing_evidence"
                quotes = []
                summary = "Claimed numerical value/unit is unsupported in this slice (absence does not prove falsehood)."
                warnings.append(WarningItem(code="other", detail=summary))
            else:
                status = "related_only"
                summary = f"Related text found, but claimed numerical value/unit is not directly verified (trust={trust.score:.2f})."
        elif coverage >= 0.5 or (best_overlap >= 2 and _STRUCTURED_EVIDENCE_RE.search(quotes[0])):
            status = "supported"
            qualifier = " [limiting/negative holding]" if _NEGATIVE_HOLDING_RE.search(quotes[0]) else ""
            summary = f"Supported by quote{qualifier} (trust={trust.score:.2f}): \"{quotes[0][:160]}\""
        else:
            status = "related_only"
            summary = f"Related text found, not conclusive verification (trust={trust.score:.2f})."

        records = [
            SourceEvidenceRecord(
                claim=query.strip(),
                source_url=url,
                quote=q,
                source_date=effective_date,
                authenticity_kind=auth.kind,
                trust_score=trust.score,
                status=status,
                is_corroborated=False,
                conflicts=list(conflicts),
            )
            for q in quotes
        ]

        return EvidenceAssessment(
            trust_score=trust.score,
            supporting_quotes=quotes,
            status=status,
            conflicts=conflicts,
            summary=summary[:300],
            warnings=warnings,
            authenticity_kind=auth.kind,
            source_date=effective_date,
            is_stale=is_stale,
            records=records,
        )


def verify_claims_across_sources(
    claim: str,
    sources: list[ComparableSource],
    *,
    verifier: DefaultEvidenceVerifier | None = None,
    comparator: SourceComparator | None = None,
) -> MultiSourceVerificationReport:
    """Verify a claim across multiple sources while excluding mirrors/copies from corroboration."""
    ver = verifier or DefaultEvidenceVerifier()
    comp = comparator or SourceComparator()

    if not sources:
        return MultiSourceVerificationReport(
            claim=claim,
            status="missing_evidence",
            independent_clusters=0,
            supporting_clusters=0,
            corroborated=False,
            summary="No sources provided to verify claim.",
        )

    comp_report = comp.compare(sources)
    records: list[SourceEvidenceRecord] = []
    supporting_urls: list[str] = []
    conflicting_details = list(comp_report.conflicts)
    all_stale = True
    any_supported = False

    for src in sources:
        assessment = ver.verify(url=src.url, content=src.text, query=claim, source_date=src.date)
        quote = assessment.supporting_quotes[0] if assessment.supporting_quotes else ""
        is_copy = src.url in comp_report.copied_urls
        is_indep_corrob = (not is_copy) and (src.url in comp_report.corroborated_urls) and (assessment.status == "supported")
        if assessment.status == "supported":
            any_supported = True
            all_stale = False
            if not is_copy:
                supporting_urls.append(src.url)
        elif assessment.status != "superseded":
            all_stale = False
        for c in assessment.conflicts:
            if c not in conflicting_details:
                conflicting_details.append(c)

        records.append(
            SourceEvidenceRecord(
                claim=claim,
                source_url=src.url,
                quote=quote,
                source_date=assessment.source_date,
                authenticity_kind=assessment.authenticity_kind,
                trust_score=assessment.trust_score,
                status=assessment.status,
                is_corroborated=is_indep_corrob,
                conflicts=list(assessment.conflicts),
            )
        )

    # Count unique independent supporting clusters (copied/mirrored domains NEVER inflate count).
    supporting_independent = len({url for url in supporting_urls if url not in comp_report.copied_urls})
    corroborated = supporting_independent >= 2 and not conflicting_details

    # Support complementary multi-source synthesis when no single source has the whole claim
    # yet >= 2 independent sources jointly cover all claim tokens and quantities without conflict.
    complementary_supported = False
    complementary_urls: set[str] = set()
    if not any_supported and not conflicting_details:
        claim_toks = _content_tokens(claim)
        claim_uv, claim_dates = _extract_claim_quantities(claim)
        covered_toks: set[str] = set()
        covered_uv: set[tuple[str, str]] = set()
        covered_dates: set[str] = set()
        for r in records:
            if not r.quote or r.source_url in comp_report.copied_urls or r.status == "superseded":
                continue
            q_toks = _content_tokens(r.quote)
            if claim_toks & q_toks:
                covered_toks |= (claim_toks & q_toks)
                quv, qdt = _extract_claim_quantities(r.quote)
                covered_uv.update(quv)
                covered_dates.update(qdt)
                complementary_urls.add(r.source_url)
        tok_cov = (len(covered_toks) / max(len(claim_toks), 1)) if claim_toks else 0.0
        uv_ok = all(uv in covered_uv for uv in claim_uv)
        dt_ok = (not claim_dates) or bool(claim_dates & covered_dates)
        if len(complementary_urls) >= 2 and tok_cov >= 0.70 and uv_ok and dt_ok:
            complementary_supported = True

    if conflicting_details:
        overall_status: VerificationStatus = "contradictory"
        dated_pairs = [f"{r.source_url} ({r.source_date or 'undated'})" for r in records if r.quote][:3]
        summary = (
            f"Contradictory evidence detected ({', '.join(conflicting_details[:3])}). "
            f"Sources: {'; '.join(dated_pairs)}"
        )[:300]
    elif corroborated:
        overall_status = "supported"
        summary = f"Independently corroborated by {supporting_independent} distinct source(s)."
    elif any_supported:
        overall_status = "supported"
        summary = "Supported by a single independent source (not yet multi-source corroborated)."
    elif complementary_supported:
        overall_status = "supported"
        summary = f"Supported across {len(complementary_urls)} independent sources combining distinct required facts."
    elif all_stale and records:
        overall_status = "superseded"
        summary = "Only superseded or stale sources matched the claim."
    elif any(r.status == "related_only" for r in records):
        overall_status = "related_only"
        summary = "Related text found, but insufficient for direct verification."
    else:
        overall_status = "missing_evidence"
        summary = "No directly matching evidence found across retrieved sources."

    return MultiSourceVerificationReport(
        claim=claim,
        status=overall_status,
        independent_clusters=comp_report.independent_clusters,
        supporting_clusters=supporting_independent,
        corroborated=corroborated,
        records=records,
        conflicts=conflicting_details,
        summary=summary,
    )
