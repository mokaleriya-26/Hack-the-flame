"""Deterministic Okapi BM25 and multi-signal combined ranking engine."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

from app.core.freshness_checker import DefaultFreshnessChecker
from app.core.query_processor import ProcessedQuery
from app.core.search_engine import CandidateDocument
from app.core.spam_detector import SpamDetector
from app.core.trust_scorer import TrustScorer

_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")
_QUALITY_EVIDENCE_RE = re.compile(
    r"\b(benchmark|measured|table|section|official|documentation|specification|"
    r"holding|opinion|effective|deadline|limit|pricing|isolation|recall|fix)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class RankingWeights:
    """Configurable weights for normalized ranking components."""

    relevance: float = 0.35
    role: float = 0.28
    trust: float = 0.18
    freshness: float = 0.09
    quality: float = 0.05
    phrase: float = 0.05
    spam_penalty: float = 0.35


@dataclass(slots=True)
class RankedDocument:
    """Candidate source scored and explained for `/find` output."""

    url: str
    title: str
    date: str | None
    trust: float
    why: str
    score: float
    breakdown: dict[str, float] = field(default_factory=dict)


class RankingEngine(Protocol):
    """Contract for ranking candidate sources by relevance, role, trust, and freshness."""

    def rank(
        self,
        processed_query: ProcessedQuery,
        candidates: list[CandidateDocument],
        limit: int = 10,
    ) -> list[RankedDocument]:
        """Return up to `limit` candidates ordered best-first."""
        ...


def _tokenize(text: str) -> list[str]:
    return [tok.strip("._+-") for tok in _TOKEN_RE.findall(text.lower()) if len(tok.strip("._+-")) >= 2]


class BM25Scorer:
    """Pure-Python deterministic Okapi BM25 scorer (CPU-only, zero ML deps)."""

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b

    def score_corpus(self, query_terms: list[str], documents: list[list[str]]) -> list[float]:
        n_docs = len(documents)
        if n_docs == 0 or not query_terms:
            return [0.0] * n_docs

        doc_lens = [len(doc) for doc in documents]
        avgdl = sum(doc_lens) / n_docs if n_docs else 0.0
        if avgdl == 0.0:
            return [0.0] * n_docs

        # Unique query terms so repeating a word in the query doesn't skew scores.
        unique_terms = list(dict.fromkeys(term.lower() for term in query_terms if term))
        doc_counters = [Counter(doc) for doc in documents]

        df: dict[str, int] = {
            term: sum(1 for counter in doc_counters if counter.get(term, 0) > 0)
            for term in unique_terms
        }

        scores: list[float] = []
        for counter, dl in zip(doc_counters, doc_lens):
            total = 0.0
            for term in unique_terms:
                freq = counter.get(term, 0)
                if freq == 0:
                    continue
                n_qi = df[term]
                # Standard Lucene/Robertson smoothed IDF (always positive for small corpora)
                idf = math.log(1.0 + (n_docs - n_qi + 0.5) / (n_qi + 0.5))
                denom = freq + self.k1 * (1.0 - self.b + self.b * (dl / avgdl))
                total += idf * ((freq * (self.k1 + 1.0)) / denom)
            scores.append(total)

        return scores


def _normalize_scores(raw_scores: list[float], *, compress: bool = False) -> list[float]:
    if not raw_scores:
        return []
    max_score = max(raw_scores)
    if max_score <= 0.0:
        return [0.0] * len(raw_scores)
    if compress:
        # Sublinear damping keeps documents matching core subject terms competitive
        # against documents matching rare modifier words when role intent applies.
        return [round(math.sqrt(max(0.0, score) / max_score), 4) for score in raw_scores]
    return [round(score / max_score, 4) for score in raw_scores]


def _role_relevance_score(expanded_terms: list[str], doc_text_lower: str) -> tuple[float, list[str]]:
    if not expanded_terms:
        return 0.0, []
    matched = [term for term in expanded_terms if re.search(rf"\b{re.escape(term.lower())}\b", doc_text_lower)]
    # Smoothly saturate so matching 3+ distinct role terms reaches ~1.0.
    score = min(1.0, len(matched) / min(3, len(expanded_terms)))
    return round(score, 4), matched[:3]


def _phrase_match_score(processed: ProcessedQuery, doc_text_lower: str) -> float:
    hits = 0
    checks = 0
    for phrase in processed.exact_phrases:
        checks += 1
        if phrase.lower() in doc_text_lower:
            hits += 1
    for entity in processed.entities:
        checks += 1
        if entity.lower() in doc_text_lower:
            hits += 1
    if checks == 0:
        # Check whether the full normalized query string appears directly.
        if len(processed.normalized_query) >= 6 and processed.normalized_query.lower() in doc_text_lower:
            return 0.5 if processed.expanded_terms else 1.0
        return 0.0
    return round(hits / checks, 4)


def _content_quality_score(candidate: CandidateDocument) -> float:
    text = f"{candidate.title} {candidate.snippet} {candidate.body_text or ''}".strip()
    snippet_len = len(candidate.snippet.strip())
    if candidate.body_text:
        length_score = min(1.0, len(candidate.body_text) / 600.0)
    elif snippet_len >= 120:
        length_score = 0.85
    elif snippet_len >= 60:
        length_score = 0.65
    elif snippet_len >= 25:
        length_score = 0.45
    else:
        length_score = 0.20

    evidence_bonus = 0.15 if _QUALITY_EVIDENCE_RE.search(text) else 0.0
    return round(min(1.0, length_score + evidence_bonus), 4)


def _build_explanation(
    *,
    bm25_norm: float,
    phrase_score: float,
    role: str | None,
    role_matches: list[str],
    trust_reasons: list[str],
    freshness_reason: str,
    is_outdated: bool,
    spam_signals: list[str],
    has_body: bool,
) -> str:
    parts: list[str] = []
    source_label = "page text and metadata" if has_body else "title and snippet"

    if phrase_score >= 0.9:
        parts.append(f"Exact query/entity match in {source_label}.")
    elif bm25_norm >= 0.7:
        parts.append(f"Strong lexical match to query terms in {source_label}.")
    elif bm25_norm >= 0.3:
        parts.append(f"Partial lexical match to query terms in {source_label}.")
    else:
        parts.append(f"Limited lexical overlap in {source_label}.")

    if role and role_matches:
        parts.append(f"Aligns with {role} focus ({', '.join(role_matches)}).")

    if trust_reasons:
        parts.append(trust_reasons[0])

    if is_outdated:
        parts.append(freshness_reason)

    if spam_signals:
        parts.append(f"Penalized for low-quality signals ({', '.join(spam_signals[:2])}).")

    explanation = " ".join(parts).strip()
    return explanation[:300]


class BM25RankingEngine:
    """Combined deterministic ranker integrating BM25, role, trust, freshness, quality, and spam."""

    def __init__(
        self,
        *,
        weights: RankingWeights | None = None,
        trust_scorer: TrustScorer | None = None,
        freshness_checker: DefaultFreshnessChecker | None = None,
        spam_detector: SpamDetector | None = None,
        reference_date: date | None = None,
    ) -> None:
        self.weights = weights or RankingWeights()
        self.trust_scorer = trust_scorer or TrustScorer()
        self.freshness_checker = freshness_checker or DefaultFreshnessChecker()
        self.spam_detector = spam_detector or SpamDetector(penalty_weight=self.weights.spam_penalty)
        self.bm25 = BM25Scorer()
        self.reference_date = reference_date

    def rank(
        self,
        processed_query: ProcessedQuery,
        candidates: list[CandidateDocument],
        limit: int = 10,
    ) -> list[RankedDocument]:
        if not candidates:
            return []

        # Weight titles higher by repeating title tokens twice in the indexed doc bag.
        title_docs = [_tokenize(f"{c.title} {c.title} {c.snippet} {c.body_text or ''}") for c in candidates]
        query_terms = processed_query.query_terms or _tokenize(processed_query.normalized_query)

        raw_bm25 = self.bm25.score_corpus(query_terms, title_docs)
        # Apply sublinear damping only when role-conditioned reranking is active.
        norm_bm25 = _normalize_scores(raw_bm25, compress=bool(processed_query.expanded_terms))

        role_raw = (
            self.bm25.score_corpus(processed_query.expanded_terms, title_docs)
            if processed_query.expanded_terms
            else [0.0] * len(candidates)
        )
        norm_role_bm25 = _normalize_scores(role_raw)

        w = self.weights
        ranked_items: list[tuple[tuple[float, float, str], RankedDocument]] = []

        for idx, candidate in enumerate(candidates):
            doc_text = f"{candidate.title} {candidate.snippet} {candidate.body_text or ''}"
            doc_text_lower = doc_text.lower()

            bm25_score = norm_bm25[idx]
            has_query_match = raw_bm25[idx] > 0.0
            if processed_query.expanded_terms and has_query_match:
                role_cov, role_matches = _role_relevance_score(processed_query.expanded_terms, doc_text_lower)
                role_score = round(0.5 * role_cov + 0.5 * norm_role_bm25[idx], 4)
            else:
                role_score, role_matches = 0.0, []
            phrase_score = _phrase_match_score(processed_query, doc_text_lower)
            quality_score = _content_quality_score(candidate)

            trust = self.trust_scorer.score(
                url=candidate.url,
                title=candidate.title,
                snippet=candidate.snippet,
                published_date=candidate.published_date,
            )
            freshness = self.freshness_checker.assess(
                content=doc_text,
                declared_date=candidate.published_date,
                max_age_days=processed_query.max_age_days,
                reference_date=self.reference_date,
                last_modified=candidate.last_modified,
                prefers_freshness=processed_query.prefers_freshness,
                is_historical=processed_query.is_historical,
            )
            spam = self.spam_detector.assess(
                url=candidate.url,
                title=candidate.title,
                snippet=candidate.snippet,
                body_text=candidate.body_text,
            )

            final_score = (
                w.relevance * bm25_score
                + w.role * role_score
                + w.trust * trust.score
                + w.freshness * freshness.freshness_score
                + w.quality * quality_score
                + w.phrase * phrase_score
                - w.spam_penalty * spam.spam_score
            )
            final_score = round(final_score, 6)

            why = _build_explanation(
                bm25_norm=bm25_score,
                phrase_score=phrase_score,
                role=processed_query.role,
                role_matches=role_matches,
                trust_reasons=trust.reasons,
                freshness_reason=freshness.reason,
                is_outdated=freshness.is_outdated,
                spam_signals=spam.signals,
                has_body=bool(candidate.body_text),
            )

            item = RankedDocument(
                url=candidate.url,
                title=candidate.title,
                date=freshness.effective_date,
                trust=trust.score,
                why=why,
                score=final_score,
                breakdown={
                    "bm25": bm25_score,
                    "role": role_score,
                    "trust": trust.score,
                    "freshness": freshness.freshness_score,
                    "quality": quality_score,
                    "phrase": phrase_score,
                    "spam": spam.spam_score,
                },
            )
            sort_key = (-final_score, -trust.score, candidate.canonical_url or candidate.url)
            ranked_items.append((sort_key, item))

        ranked_items.sort(key=lambda pair: pair[0])
        return [item for _, item in ranked_items[:limit]]
