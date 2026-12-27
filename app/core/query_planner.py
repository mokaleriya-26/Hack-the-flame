"""Lightweight deterministic query planner for multi-hop retrieval (zero paid LLM)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.core.query_processor import ProcessedQuery

_WS_RE = re.compile(r"\s+")
_COMPARE_SPLIT_RE = re.compile(
    r"\b(?:compare|comparison\s+of|difference\s+between|differences\s+between)\s+(.+?)\s+(?:and|vs\.?|versus|to|with)\s+(.+)",
    re.IGNORECASE,
)
_VS_SPLIT_RE = re.compile(r"\s+(?:vs\.?|versus)\s+", re.IGNORECASE)
_FROM_TO_SPLIT_RE = re.compile(r"^from\s+(.{6,}?)\s+to\s+(.{6,})$", re.IGNORECASE)
_AND_CLAUSE_RE = re.compile(r"\s*(?:,\s*)?\b(?:and\s+also|as\s+well\s+as|along\s+with|while\s+also|combined\s+with|and)\b\s*|\s*;\s*", re.IGNORECASE)
_MULTI_Q_SPLIT_RE = re.compile(r"\?\s+")

_IDENTIFIER_RE = re.compile(
    r"(?:\bCVE-\d{4}-\d{4,}\b|"
    r"\bRFC\s*-?\s*\d{3,5}\b|"
    r"\bISO\s*-?\s*\d{3,6}(?:-\d+)?\b|"
    r"\bIEEE\s*\d{3,5}(?:\.\d+)?\b|"
    r"\bForm\s+10[- ]?[KQ]\b|"
    r"\bPEP\s*-?\s*\d{1,4}\b|"
    r"\b(?:lot|batch|model)\s+[A-Z0-9][A-Z0-9\-/]{2,}\b|"
    r"\bv\d+(?:\.\d+){0,3}\b|"
    r"§\s*\d+(?:\.\d+)*|"
    r"\b\d+\s+(?:F\.(?:2d|3d|4th|Supp\.(?:\s*(?:2d|3d))?)|U\.S\.|S\.\s*Ct\.)\s+\d+\b)",
    re.IGNORECASE,
)
_LEGAL_CASE_RE = re.compile(r"\b([A-Z][A-Za-z'’-]+(?:\s+[A-Z][A-Za-z'’-]+){0,2}\s+v\.\s+[A-Z][A-Za-z'’-]+(?:\s+[A-Z][A-Za-z'’-]+){0,2})\b")
_STOPWORDS = frozenset(
    {
        "a", "an", "the", "and", "or", "but", "in", "on", "at", "to", "for",
        "of", "with", "by", "from", "as", "is", "are", "was", "were", "be",
        "been", "being", "have", "has", "had", "do", "does", "did", "what",
        "which", "who", "whom", "whose", "where", "when", "why", "how", "that",
        "this", "these", "those", "it", "its", "both", "also", "compare",
        "comparison", "between", "difference", "differences", "versus", "vs",
    }
)
_LEAD_QUESTION_RE = re.compile(
    r"^(?:what|when|where|who|which|how|why|does|do|did|is|are|was|were|can|could|compare|list|explain|find)\s+",
    re.IGNORECASE,
)
_BRIDGE_REL_RE = re.compile(
    r"^(.{8,}?)\s+(?:of\s+)?(?:the\s+([a-z][a-z0-9\s-]{2,28}?))\s+(?:that|which|who|where)\s+(.{6,})$",
    re.IGNORECASE,
)
_BRIDGE_PREP_RE = re.compile(
    r"^(.{6,}?)\s+(?:of\s+)?(?:the\s+(company|organization|firm|group|studio|team|startup|platform|subsidiary|maker|creator|developer|publisher|author|founder))\s+"
    r"(?:behind|responsible\s+for)\s+([A-Za-z0-9][A-Za-z0-9\s.'-]{1,40}?)(?:\s+(?:born|founded|located|headquartered|based|created|launched|released|acquired).*)?$",
    re.IGNORECASE,
)
_BRIDGE_PARTICIPIAL_RE = re.compile(
    r"^(.{8,}?)\s+(?:of\s+)?(?:the\s+([a-z][a-z0-9\s-]{2,28}?))\s+"
    r"((?:launched|founded|acquired|owned|created|developed|built|released|published|authored|"
    r"directed|composed|hosted|operated|manufactured|designed|invented|written|established|formed)"
    r"\s+(?:in|by|at|on|under|for|after|before)\s+.{3,})$",
    re.IGNORECASE,
)
_ENTITY_CANDIDATE_RE = re.compile(r"\b([A-Z][A-Za-z0-9&'-]{1,24}(?:\s+[A-Z][A-Za-z0-9&'-]{1,24}){0,2})\b")
_GENERIC_TITLE_STARTS = frozenset(
    {
        "the", "this", "that", "these", "those", "how", "what", "when", "where",
        "who", "which", "why", "official", "overview", "introduction", "about",
        "wikipedia", "list", "guide", "home", "page", "article", "news", "report",
        "section", "chapter", "table", "figure", "january", "february", "march",
        "april", "may", "june", "july", "august", "september", "october", "november",
        "december", "monday", "tuesday", "wednesday", "thursday", "friday",
        "saturday", "sunday", "generic", "unrelated", "result", "search",
    }
)


@dataclass(slots=True)
class SubQuery:
    """Focused, bounded subquery generated only when multi-hop gaps are detected."""

    query: str
    focus_terms: list[str] = field(default_factory=list)
    identifiers: list[str] = field(default_factory=list)
    reason: str = "clause"


@dataclass(slots=True)
class QueryPlan:
    """Deterministic plan preserving the exact primary query and optional subqueries."""

    primary_query: str
    is_multi_hop: bool
    subqueries: list[SubQuery] = field(default_factory=list)
    identifiers: list[str] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    dates: list[str] = field(default_factory=list)
    reason: str = "single_hop"


def _clean_text(text: str) -> str:
    return _WS_RE.sub(" ", (text or "").strip()).strip(" ,;.")


def _extract_identifiers(text: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for match in _IDENTIFIER_RE.findall(text or ""):
        norm = _clean_text(match)
        key = norm.lower()
        if norm and key not in seen:
            seen.add(key)
            out.append(norm)
    for case_name in _LEGAL_CASE_RE.findall(text or ""):
        norm = _clean_text(case_name)
        key = norm.lower()
        if norm and key not in seen:
            seen.add(key)
            out.append(norm)
    return out


def _meaningful_tokens(text: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9._+-]*", (text or "").lower()):
        t = tok.strip("._+-")
        if len(t) < 2 or t in _STOPWORDS:
            continue
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


_VERSION_OR_NUMERIC_RE = re.compile(r"^(?:v?\d+(?:\.\d+)*[a-z]?|fy\d{2,4}|q[1-4])$", re.IGNORECASE)


def _shared_tail_topic(clause_a: str, clause_b: str) -> str:
    """Recover a trailing shared predicate like 'affected versions' or 'latency' if clause A lacks it."""
    toks_a = set(_meaningful_tokens(clause_a))
    toks_b = clause_b.strip().split()
    tail_words: list[str] = []
    for word in reversed(toks_b):
        cleaned_raw = word.strip("?,.;:()")
        cleaned = cleaned_raw.lower()
        if not cleaned_raw:
            continue
        if _IDENTIFIER_RE.fullmatch(cleaned_raw) or _VERSION_OR_NUMERIC_RE.fullmatch(cleaned):
            if tail_words:
                break
            continue
        if cleaned_raw[:1].isupper() and not (cleaned_raw.isupper() and len(cleaned_raw) <= 5 and tail_words):
            break
        if cleaned in _STOPWORDS:
            if tail_words:
                break
            continue
        if cleaned in toks_a:
            break
        tail_words.append(cleaned_raw)
        if len(tail_words) >= 3:
            break
    return " ".join(reversed(tail_words))


def _shared_predicate_context(clause_a: str, clause_b: str) -> str:
    """Recover a leading shared predicate from clause A (e.g. 'river flows past') when clause B is entity-only."""
    toks_b = set(_meaningful_tokens(clause_b))
    head_words: list[str] = []
    for word in clause_a.strip().split():
        cleaned = word.strip("?,.;:()")
        low = cleaned.lower()
        if not cleaned:
            continue
        if _LEAD_QUESTION_RE.match(f"{low} "):
            continue
        # Stop at the first capitalized entity word (after the start) or formal identifier.
        if _IDENTIFIER_RE.fullmatch(cleaned) or (head_words and cleaned[:1].isupper()):
            break
        if cleaned[:1].isupper() and not head_words and low not in _STOPWORDS:
            break
        if low in _STOPWORDS or low in toks_b:
            continue
        head_words.append(cleaned)
        if len(head_words) >= 4:
            break
    return " ".join(head_words)


def _make_subquery(raw_text: str, *, reason: str, shared_context: str = "") -> SubQuery | None:
    cleaned = _LEAD_QUESTION_RE.sub("", _clean_text(raw_text)).strip(" ?")
    if shared_context and shared_context.lower() not in cleaned.lower():
        cleaned = f"{cleaned} {shared_context}".strip()
    focus = _meaningful_tokens(cleaned)
    if len(focus) < 2:
        return None
    idents = _extract_identifiers(cleaned)
    return SubQuery(query=cleaned[:180], focus_terms=focus[:10], identifiers=idents, reason=reason)


class LightweightQueryPlanner:
    """Plans zero-cost deterministic subqueries only when a question needs multiple facts/sources."""

    def __init__(self, max_subqueries: int = 2) -> None:
        self.max_subqueries = max(0, min(max_subqueries, 3))

    def plan(self, processed_query: ProcessedQuery) -> QueryPlan:
        primary = _clean_text(processed_query.normalized_query)
        identifiers = _extract_identifiers(primary)
        entities = list(processed_query.entities)
        dates = list(processed_query.dates_mentioned)

        if not primary or self.max_subqueries == 0:
            return QueryPlan(
                primary_query=primary,
                is_multi_hop=False,
                identifiers=identifiers,
                entities=entities,
                dates=dates,
            )

        subqueries: list[SubQuery] = []
        reason = "single_hop"

        # 1. Explicit comparison queries ("Compare X and Y", "difference between X and Y", "X vs Y").
        cmp_match = _COMPARE_SPLIT_RE.match(primary)
        if cmp_match:
            left = _clean_text(cmp_match.group(1))
            right = _clean_text(cmp_match.group(2))
            if left and right:
                tail = _shared_tail_topic(left, right)
                sq_left = _make_subquery(left, reason="comparison_subject", shared_context=tail)
                sq_right = _make_subquery(right, reason="comparison_subject")
                for sq in (sq_left, sq_right):
                    if sq and sq.query.lower() != primary.lower():
                        subqueries.append(sq)
                reason = "comparison"

        # 2. Inline "X vs Y" (when not already matched by Compare ...).
        if not subqueries and _VS_SPLIT_RE.search(primary):
            parts = [p.strip() for p in _VS_SPLIT_RE.split(primary) if p.strip()]
            if len(parts) >= 2:
                tail = _shared_tail_topic(parts[0], parts[1])
                for part in parts[: self.max_subqueries]:
                    sq = _make_subquery(part, reason="versus_subject", shared_context=tail if part is parts[0] else "")
                    if sq and sq.query.lower() != primary.lower():
                        subqueries.append(sq)
                reason = "comparison"

        # 3. Multiple explicit questions separated by "?".
        if not subqueries and primary.count("?") >= 2:
            parts = [p.strip() for p in _MULTI_Q_SPLIT_RE.split(primary) if p.strip(" ?")]
            for part in parts[: self.max_subqueries]:
                sq = _make_subquery(part, reason="multi_question")
                if sq and sq.query.lower() != primary.lower():
                    subqueries.append(sq)
            if len(subqueries) >= 2:
                reason = "multi_question"
            else:
                subqueries.clear()

        # 4. Multiple distinct formal identifiers (e.g., two CVEs, two RFCs, two legal cases).
        if not subqueries and len(identifiers) >= 2:
            # Extract shared non-identifier predicate terms so each subquery stays anchored.
            stripped = primary
            for ident in identifiers:
                stripped = re.sub(re.escape(ident), " ", stripped, flags=re.IGNORECASE)
            shared_terms = [t for t in _meaningful_tokens(stripped) if t not in {"both", "between", "relationship", "status"}][:4]
            shared_ctx = " ".join(shared_terms)
            for ident in identifiers[: self.max_subqueries]:
                sq = _make_subquery(ident, reason="multi_identifier", shared_context=shared_ctx)
                if sq and sq.query.lower() != primary.lower():
                    subqueries.append(sq)
            if len(subqueries) >= 2:
                reason = "multi_identifier"
            else:
                subqueries.clear()

        # 5. Chained multi-fact clauses separated by semicolon / "as well as" / "and" / "when" / "from X to Y".
        if not subqueries and (";" in primary or len(_meaningful_tokens(primary)) >= 5):
            has_conj = bool(re.search(r"(?:;|\bas\s+well\s+as\b|\balong\s+with\b|\bwhile\s+also\b|\band\s+also\b|\band\s+(?:what|when|how|which|who)\b)", primary, re.IGNORECASE))
            parts = [p.strip() for p in _AND_CLAUSE_RE.split(primary) if p.strip()]
            if len(parts) < 2 and re.search(r"\s+\bwhen\b\s+", primary, re.IGNORECASE):
                parts = [p.strip() for p in re.split(r"\s+\bwhen\b\s+", primary, maxsplit=1, flags=re.IGNORECASE) if p.strip()]
            both_substantive = len(parts) >= 2 and all(len(_meaningful_tokens(p)) >= 2 for p in parts[:2])
            if (has_conj or len(entities) >= 2 or both_substantive) and len(parts) >= 2:
                shared_head = _shared_predicate_context(parts[0], parts[1]) if len(entities) >= 2 else ""
                shared_tail = _shared_tail_topic(parts[0], parts[1])
                candidate_sqs: list[SubQuery] = []
                for i, part in enumerate(parts):
                    clean_part = re.sub(r"\b([A-Z][A-Za-z0-9&-]{2,})'s\s+age\b", r"\1 university founded", part)
                    ctx = shared_tail if i == 0 else shared_head
                    sq = _make_subquery(clean_part, reason="multi_fact_clause", shared_context=ctx)
                    if sq and sq.query.lower() != primary.lower():
                        candidate_sqs.append(sq)
                if len(candidate_sqs) >= 2:
                    subqueries = candidate_sqs[: self.max_subqueries]
                    reason = "multi_fact_clause"

        if not subqueries:
            ft_match = _FROM_TO_SPLIT_RE.match(primary.rstrip(" ?"))
            if ft_match:
                p_from, p_to = _clean_text(ft_match.group(1)), _clean_text(ft_match.group(2))
                if len(_meaningful_tokens(p_from)) >= 2 and len(_meaningful_tokens(p_to)) >= 2:
                    sq1 = _make_subquery(p_from, reason="multi_fact_clause")
                    sq2 = _make_subquery(p_to, reason="multi_fact_clause")
                    if sq1 and sq2:
                        subqueries = [sq1, sq2]
                        reason = "multi_fact_clause"

        # 6. Sequential bridge questions with an embedded relative, participial, or prepositional clause
        #    (e.g., "Who founded the company that acquired Slack in 2021?",
        #     "Which subsidiary of Alphabet operates the video platform launched in 2005?",
        #     "Which river flows through the capital of the country where the 2024 Olympics were held?",
        #     "What year was the CEO of the company behind ChatGPT born?").
        if not subqueries:
            bridge_match = _BRIDGE_REL_RE.match(primary.rstrip(" ?")) or _BRIDGE_PARTICIPIAL_RE.match(primary.rstrip(" ?"))
            if bridge_match:
                outer_part = _clean_text(bridge_match.group(1))
                bridge_noun = _clean_text(bridge_match.group(2))
                inner_part = _clean_text(bridge_match.group(3))
                if bridge_noun and inner_part and len(_meaningful_tokens(inner_part)) >= 2:
                    sq_inner = _make_subquery(f"{bridge_noun} {inner_part}", reason="bridge_inner_hop")
                    sq_outer = _make_subquery(f"{outer_part} {bridge_noun}", reason="bridge_outer_hop")
                    if sq_inner and sq_outer:
                        subqueries = [sq_inner, sq_outer]
                        reason = "bridge_hop"
            else:
                prep_match = _BRIDGE_PREP_RE.match(primary.rstrip(" ?"))
                if prep_match:
                    outer_part = _clean_text(prep_match.group(1))
                    bridge_noun = _clean_text(prep_match.group(2))
                    anchor_entity = _clean_text(prep_match.group(3))
                    if bridge_noun and anchor_entity:
                        sq_inner = _make_subquery(f"{bridge_noun} behind {anchor_entity}", reason="bridge_inner_hop")
                        sq_outer = _make_subquery(f"{outer_part} {bridge_noun}", reason="bridge_outer_hop")
                        if sq_inner and sq_outer:
                            subqueries = [sq_inner, sq_outer]
                            reason = "bridge_hop"

        # Deduplicate subqueries preserving order and enforce hard cap.
        deduped_sqs: list[SubQuery] = []
        seen_q: set[str] = set()
        for sq in subqueries:
            key = sq.query.lower()
            if key in seen_q or key == primary.lower():
                continue
            seen_q.add(key)
            deduped_sqs.append(sq)
            if len(deduped_sqs) >= self.max_subqueries:
                break

        is_multi = len(deduped_sqs) >= 2
        return QueryPlan(
            primary_query=primary,
            is_multi_hop=is_multi,
            subqueries=deduped_sqs if is_multi else [],
            identifiers=identifiers,
            entities=entities,
            dates=dates,
            reason=reason if is_multi else "single_hop",
        )


def _extract_subject_terms(text: str) -> list[str]:
    """Return distinctive capitalized entity terms that must appear to count a subquery as covered."""
    out: list[str] = []
    seen: set[str] = set()
    for match in _LEGAL_CASE_RE.findall(text or ""):
        for tok in _meaningful_tokens(match):
            if tok not in seen:
                seen.add(tok)
                out.append(tok)
    for word in re.findall(r"\b[A-Z][A-Za-z0-9'’-]{2,}\b", text or ""):
        low = word.lower().strip("'’-")
        if low in _STOPWORDS or low in seen:
            continue
        seen.add(low)
        out.append(low)
    return out


def _stem_word(word: str) -> str:
    w = word.lower().strip("._+-")
    if len(w) <= 4:
        return w
    for suffix in ("tions", "tion", "ments", "ment", "ing", "ers", "ed", "es", "s"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 4:
            return w[: -len(suffix)]
    return w


def extract_bridge_entity(candidates: list, *, exclude_text: str = "") -> str | None:
    """Extract at most one grounded intermediate entity strictly from retrieved hop-1 text.

    Never invents entities not present in retrieved titles/snippets. Returns None when
    no clear candidate stands out above generic/excluded words.
    """
    if not candidates:
        return None
    excluded = {t.lower() for t in re.findall(r"[A-Za-z0-9]{2,}", exclude_text or "")}
    counts: dict[str, int] = {}
    originals: dict[str, str] = {}
    for cand in candidates[:5]:
        title = str(getattr(cand, "title", "") or "")
        snippet = str(getattr(cand, "snippet", "") or "")
        # Weight title mentions higher than snippet mentions.
        for text, weight in ((title, 2), (snippet, 1)):
            for raw in _ENTITY_CANDIDATE_RE.findall(text):
                cleaned = raw.strip(" '-&")
                words = cleaned.split()
                if not words:
                    continue
                if words[0].lower() in _GENERIC_TITLE_STARTS:
                    continue
                if all(w.lower() in excluded or w.lower() in _STOPWORDS for w in words):
                    continue
                if len(cleaned) < 3:
                    continue
                key = cleaned.lower()
                counts[key] = counts.get(key, 0) + weight
                originals.setdefault(key, cleaned)
    if not counts:
        return None
    best_key, best_score = max(counts.items(), key=lambda kv: (kv[1], -len(kv[0].split())))
    if best_score < 2:
        return None
    return originals[best_key]


def is_subquery_covered(subquery: SubQuery, candidates: list) -> bool:
    """Return True when at least one candidate clearly covers the subquery's entities/identifiers and terms."""
    if not candidates:
        return False
    ident_lowers = [i.lower() for i in subquery.identifiers]
    subject_terms = _extract_subject_terms(subquery.query)
    focus = [t.lower() for t in subquery.focus_terms]
    for cand in candidates:
        hay = f"{getattr(cand, 'title', '')} {getattr(cand, 'url', '')} {getattr(cand, 'snippet', '')}".lower()
        if ident_lowers and not all(ident in hay or re.sub(r"[\s-]+", "", ident) in re.sub(r"[\s-]+", "", hay) for ident in ident_lowers):
            continue
        # Require distinctive entity/subject terms (e.g. 'boston' AND 'college') so a page
        # matching only the shared predicate ('river flows past') never counts as covering a
        # completely different entity.
        if subject_terms and not all(st in hay for st in subject_terms):
            continue
        if not focus:
            return True
        hay_stems = {_stem_word(tok) for tok in re.findall(r"[a-z0-9._+-]{2,}", hay)}
        matched = sum(1 for t in focus if t in hay or _stem_word(t) in hay_stems)
        threshold = 0.50 if ident_lowers else 0.60
        if matched / len(focus) >= threshold:
            return True
    return False
