"""Deterministic Okapi BM25 and multi-signal combined ranking engine."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

from urllib.parse import urlparse

from app.core.freshness_checker import DefaultFreshnessChecker
from app.core.query_processor import ProcessedQuery
from app.core.search_engine import CandidateDocument
from app.core.spam_detector import SpamDetector
from app.core.trust_scorer import TrustScorer, analyze_source_authenticity

_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")
_QUALITY_EVIDENCE_RE = re.compile(
    r"\b(benchmark|measured|table|section|official|documentation|specification|"
    r"holding|opinion|effective|deadline|limit|pricing|isolation|recall|fix|"
    r"methodology|workload|hardware|p95|p99|throughput|latency|reported|"
    r"i\s+(?:ran|tested|benchmarked|measured)|we\s+(?:ran|tested|benchmarked|measured)|"
    r"\d+(?:\.\d+)?\s*(?:ms|jobs?/day|jobs?/s|ops/s|req/s|rps|qps|mb|gb|%|"
    r"million|billion|thousand))\b|"
    r"[$€£]\s?\d+(?:,\d{3})*(?:\.\d+)?",
    re.IGNORECASE,
)
_GENERIC_DOMAIN_TOKENS = frozenset(
    {
        "what", "plan", "paid", "free", "cost", "price", "pricing", "limit", "limits",
        "security", "docs", "documentation", "guide", "best", "top", "compare",
        "comparison", "review", "reviews", "jobs", "queue", "queues", "mobile",
        "kitchen", "recall", "notice", "claim", "case", "court", "date", "effective",
        "schedule", "weekend", "ferry", "forum", "reply", "replies", "thread",
    }
)
_OFFICIAL_DOCS_SUBDOMAINS = frozenset(
    {"docs", "doc", "developers", "developer", "dev", "security", "trust", "legal", "support", "help"}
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


def _simple_stem(word: str) -> str:
    w = word.lower().strip("._+-")
    if len(w) <= 3:
        return w
    for suffix in ("tions", "tion", "ments", "ment", "ies", "ing", "ers", "es", "ed", "s"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            base = w[: -len(suffix)]
            return base + "y" if suffix == "ies" else base
    return w


def _url_path_tokens_text(url: str) -> str:
    parsed = urlparse(url)
    path = re.sub(r"[^A-Za-z0-9]+", " ", parsed.path or "").strip()
    if not path:
        return ""
    # Also emit alpha/digit boundary splits (e.g. `rfc9110` -> `rfc 9110`, `iso27001` -> `iso 27001`)
    # while preserving the original joined token for exact identifier matching.
    split = re.sub(r"([A-Za-z])(\d)", r"\1 \2", path)
    split = re.sub(r"(\d)([A-Za-z])", r"\1 \2", split)
    if split != path:
        return f"{path} {split}"
    return path


_OFFICIAL_SPEC_HOSTS = frozenset(
    {
        "sec.gov",
        "rfc-editor.org",
        "datatracker.ietf.org",
        "httpwg.org",
        "iana.org",
        "w3.org",
        "peps.python.org",
        "docs.python.org",
        "postgresql.org",
        "sqlite.org",
        "go.dev",
        "ruby-lang.org",
        "djangoproject.com",
        "law.cornell.edu",
        "tile.loc.gov",
        "oyez.org",
        "courtlistener.com",
    }
)
_RELEASE_INDEX_PATH_RE = re.compile(
    r"(?:/downloads?/releases?|/doc/devel/release|/chronology|/changes|/releases?/?$)",
    re.IGNORECASE,
)
_EOL_POST_RE = re.compile(r"(?:support-of-[a-z0-9-]+-has-ended|\beol\b.*ended)", re.IGNORECASE)
_PERSONAL_BLOG_HOST_RE = re.compile(r"(?:\.github\.io$|^dev\.to$|^medium\.com$|^hashnode\.dev$)", re.IGNORECASE)
_LOW_AUTHORITY_AGGREGATOR_RE = re.compile(
    r"(?:^forum\.|/forum/|\b(?:macroaxis|famousbirthdays|thefamousbirthdays|threads|facebook|quora|"
    r"gurufocus|macrotrends|myheritage|answers)\.com\b)",
    re.IGNORECASE,
)
_FILING_10K_QUERY_RE = re.compile(r"\b(?:10-?k|annual\s+report|full\s+year)\b", re.IGNORECASE)
_FILING_10Q_CAND_RE = re.compile(r"(?:\b10-?q\b|form[-_]?10q|[-_/]q[1-3]\d{2}[-_/]|quarterly)", re.IGNORECASE)
_SHORT_YEAR_TOKEN_RE = re.compile(r"\b(?:ar|fy|q[1-4])(\d{2})\b", re.IGNORECASE)


def _is_official_spec_host(hostname: str) -> bool:
    h = hostname.lower().rstrip(".").lstrip("www.")
    return any(h == dom or h.endswith("." + dom) for dom in _OFFICIAL_SPEC_HOSTS)


def _official_domain_match_boost(processed: ProcessedQuery, candidate: CandidateDocument) -> float:
    """Boost official/primary product domains when the query names an entity/brand.

    Only applied when the candidate already matches the base query (never blindly
    promotes an irrelevant official page, lookalike, wrapper, mirror, or shortener).
    """
    auth = analyze_source_authenticity(candidate.url, title=candidate.title, snippet=candidate.snippet)
    if auth.kind in {"lookalike_suspicious", "wrapper", "mirror", "shortener"}:
        return 0.0

    parsed = urlparse(candidate.url)
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if hostname.startswith("www."):
        hostname = hostname[4:]
    labels = [lbl for lbl in hostname.split(".") if lbl]
    if len(labels) < 2:
        return 0.0

    # Candidate registrable-ish label (handles standard .com/.org/.io and .co.uk/.gov.uk patterns).
    if len(labels) >= 3 and labels[-2] in {"co", "gov", "ac", "org", "edu", "net"} and len(labels[-1]) == 2:
        primary_label = labels[-3]
        subdomains = set(labels[:-3])
    else:
        primary_label = labels[-2]
        subdomains = set(labels[:-2])

    query_brand_tokens = {
        tok.lower()
        for tok in processed.query_terms
        if len(tok) >= 4 and tok.lower() not in _GENERIC_DOMAIN_TOKENS and not tok.isdigit()
    }
    for entity in processed.entities:
        for tok in _tokenize(entity):
            if len(tok) >= 4 and tok not in _GENERIC_DOMAIN_TOKENS and not tok.isdigit():
                query_brand_tokens.add(tok)

    if not query_brand_tokens:
        return 0.0

    if primary_label in query_brand_tokens:
        if subdomains & _OFFICIAL_DOCS_SUBDOMAINS:
            return 0.16
        return 0.10
    # Authentic open-source/project docs hosted on a matching subdomain (e.g. project.example.io).
    if subdomains & query_brand_tokens:
        return 0.10
    if _is_official_spec_host(hostname):
        return 0.12 if processed.expanded_terms else 0.22
    if hostname.endswith((".gov", ".edu")):
        return 0.10 if processed.expanded_terms else 0.16
    return 0.0


def _role_relevance_score(expanded_terms: list[str], doc_text_lower: str) -> tuple[float, list[str]]:
    if not expanded_terms:
        return 0.0, []
    doc_tokens = _tokenize(doc_text_lower)
    doc_token_set = set(doc_tokens)
    doc_stems = {_simple_stem(tok) for tok in doc_tokens}

    matched: list[str] = []
    for term in expanded_terms:
        t = term.lower()
        if t in doc_token_set or _simple_stem(t) in doc_stems or re.search(rf"\b{re.escape(t)}\b", doc_text_lower):
            matched.append(term)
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

    evidence_hits = len({m.lower() for m in _QUALITY_EVIDENCE_RE.findall(text)})
    evidence_bonus = min(0.25, 0.08 * evidence_hits) if evidence_hits else 0.0
    return round(min(1.0, length_score + evidence_bonus), 4)


def _build_explanation(
    *,
    bm25_norm: float,
    phrase_score: float,
    role: str | None,
    role_matches: list[str],
    official_domain_boost: float,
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

    if official_domain_boost >= 0.16:
        parts.append("Matches entity official documentation domain.")
    elif official_domain_boost > 0.0:
        parts.append("Matches entity primary domain.")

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


_DOC_VERSION_PATH_RE = re.compile(r"^(.*?/docs?/)(\d+(?:\.\d+)?)(/.*|$)", re.IGNORECASE)
_ROOT_VERSION_PATH_RE = re.compile(r"^(/[a-z]{2}/|/)(\d+(?:\.\d+)?)(/.*|$)", re.IGNORECASE)
_DRAFT_SPEC_URL_RE = re.compile(r"/draft-[a-z0-9-]+", re.IGNORECASE)
_FINAL_RFC_URL_RE = re.compile(r"/rfc/rfc\d{3,5}(?:\.html|\.pdf)?$", re.IGNORECASE)
_CHRONOLOGY_QUERY_RE = re.compile(r"\b(release|releases|chronology|history|lts|initial|minor|series|timeline|latest|newest)\b", re.IGNORECASE)
_CHRONOLOGY_URL_RE = re.compile(r"/(?:releases?|chronology|changes|download|events)(?:/|\.html|$)", re.IGNORECASE)
_BLOG_INDEX_URL_RE = re.compile(r"/blog/all/?$", re.IGNORECASE)
_OFFICIAL_DOC_PATH_RE = re.compile(r"/(?:docs?|reference|manual|specification|api)(?:/|$)", re.IGNORECASE)
_BLOG_PATH_RE = re.compile(r"/blog/", re.IGNORECASE)
_NON_EN_LOCALE_PATH_RE = re.compile(
    r"^/(?:ar|bg|ca|cs|da|de|el|es|fa|fi|fr|he|hi|hr|hu|id|it|ja|ko|nl|no|pl|pt|pt-br|ro|ru|sk|sl|sv|th|tr|uk|vi|zh|zh-cn|zh-tw)(?:/|$)",
    re.IGNORECASE,
)
_EDITION_YEAR_RE = re.compile(r"(?<!\d)(20[1-3]\d)(?!\d)")
_SUPERSEDED_SNIPPET_RE = re.compile(
    r"\b(?:obsoleted\s+by|superseded\s+by|replaced\s+by|deprecated\s+in\s+favor\s+of|"
    r"deprecated\s+and\s+no\s+longer|no\s+longer\s+maintained|archived\s+and\s+no\s+longer)\b",
    re.IGNORECASE,
)
_HISTORICAL_DOC_INTENT_RE = re.compile(r"\b(?:deprecated|obsolete|obsoleted|superseded|archived|legacy|old\s+version)\b", re.IGNORECASE)


def _extract_doc_version(url: str) -> tuple[str, str, str] | None:
    """Return `(host, prefix, version_str)` for versioned doc URLs (e.g. `/docs/18/`, `docs.python.org/3.12/`)."""
    p = urlparse(url or "")
    host = (p.hostname or "").lower().lstrip("www.")
    path = p.path or ""
    m = _DOC_VERSION_PATH_RE.match(path)
    if m:
        return host, m.group(1).lower(), m.group(2)
    if host.startswith(("docs.", "doc.", "developer.", "developers.")):
        rm = _ROOT_VERSION_PATH_RE.match(path)
        if rm:
            return host, rm.group(1).lower(), rm.group(2)
    return None


def _version_tuple(raw: str) -> tuple[int, ...]:
    return tuple(int(p) for p in raw.split(".") if p.isdigit())


def _latest_doc_versions_by_prefix(candidates: list[CandidateDocument]) -> dict[tuple[str, str], tuple[int, ...]]:
    latest: dict[tuple[str, str], tuple[int, ...]] = {}
    for c in candidates:
        extracted = _extract_doc_version(c.url or "")
        if not extracted:
            continue
        host, prefix, ver_str = extracted
        ver = _version_tuple(ver_str)
        if not ver:
            continue
        key = (host, prefix)
        if key not in latest or ver > latest[key]:
            latest[key] = ver
    return latest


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

        # Weight titles higher by repeating title tokens twice and include URL path terms.
        title_docs = [
            _tokenize(f"{c.title} {c.title} {_url_path_tokens_text(c.url)} {c.snippet} {c.body_text or ''}")
            for c in candidates
        ]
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
        latest_doc_versions = _latest_doc_versions_by_prefix(candidates)
        has_final_rfc = any(_FINAL_RFC_URL_RE.search((c.url or "").lower()) for c in candidates)
        has_official_spec = any(
            _is_official_spec_host((urlparse(c.url or "").hostname or "")) for c in candidates
        )
        wants_10k = bool(_FILING_10K_QUERY_RE.search(processed_query.normalized_query)) and not bool(
            re.search(r"\b(?:10-?q|q[1-3]|quarter(?:ly)?)\b", processed_query.normalized_query, re.IGNORECASE)
        )
        query_4digit_years = [int(y) for y in _EDITION_YEAR_RE.findall(processed_query.normalized_query) if 1990 <= int(y) <= 2100]
        wants_draft = "draft" in processed_query.normalized_query.lower()
        wants_chronology = bool(_CHRONOLOGY_QUERY_RE.search(processed_query.normalized_query))
        wants_superseded = processed_query.is_historical or bool(_HISTORICAL_DOC_INTENT_RE.search(processed_query.normalized_query))

        # Edition-year preference for recency queries that do not pin a specific year.
        max_edition_year: int | None = None
        query_has_year = bool(_EDITION_YEAR_RE.search(processed_query.normalized_query))
        if processed_query.prefers_freshness and not processed_query.is_historical and not query_has_year:
            ref_year = (self.reference_date or date.today()).year
            years_found: list[int] = []
            for c in candidates:
                for y_str in _EDITION_YEAR_RE.findall(f"{c.url} {c.title}"):
                    y_val = int(y_str)
                    if 2010 <= y_val <= ref_year + 1:
                        years_found.append(y_val)
            if len(set(years_found)) >= 2:
                max_edition_year = max(years_found)

        # Conservative newest-authoritative year baseline when a non-historical, undated query
        # has both recent and significantly older dated candidates (>= 2-year span).
        max_auth_pub_year: int | None = None
        if not processed_query.is_historical and not query_has_year:
            ref_year = (self.reference_date or date.today()).year
            auth_years: list[int] = []
            for c in candidates:
                if not c.published_date or len(c.published_date) < 4 or not c.published_date[:4].isdigit():
                    continue
                c_auth = analyze_source_authenticity(c.url, title=c.title, snippet=c.snippet)
                if c_auth.is_suspicious or c_auth.kind == "mirror":
                    continue
                c_trust = self.trust_scorer.score(
                    url=c.url, title=c.title, snippet=c.snippet, published_date=c.published_date
                )
                y_pub = int(c.published_date[:4])
                if c_trust.score >= 0.65 and 1990 <= y_pub <= ref_year + 1:
                    auth_years.append(y_pub)
            if auth_years and (max(auth_years) - min(auth_years)) >= 2:
                max_auth_pub_year = max(auth_years)

        # Track official hosts that have at least one unprefixed / `/en/` English candidate.
        hosts_with_en: set[str] = set()
        query_is_ascii = processed_query.normalized_query.isascii()
        if query_is_ascii:
            for c in candidates:
                pc = urlparse(c.url or "")
                hc = (pc.hostname or "").lower().lstrip("www.")
                if hc and not _NON_EN_LOCALE_PATH_RE.match(pc.path or ""):
                    hosts_with_en.add(hc)

        for idx, candidate in enumerate(candidates):
            path_text = _url_path_tokens_text(candidate.url)
            doc_text = f"{candidate.title} {candidate.snippet} {candidate.body_text or ''}"
            role_text_lower = f"{candidate.title} {path_text} {candidate.snippet} {candidate.body_text or ''}".lower()
            doc_text_lower = doc_text.lower()

            bm25_score = norm_bm25[idx]
            has_query_match = raw_bm25[idx] > 0.0
            # Penalize candidates that omit explicit numeric identifiers requested in the query
            # (e.g., RFC 9110 vs RFC 10008, FY2019 vs FY2023, v4 vs v2) — generic across domains.
            query_num_ids = [t for t in query_terms if t.isdigit() and len(t) >= 3]
            if query_num_ids and has_query_match:
                haystack_num = f"{candidate.title} {path_text} {candidate.snippet}".lower()
                if not all(re.search(rf"(?<!\d){re.escape(nid)}(?!\d)", haystack_num) for nid in query_num_ids):
                    bm25_score = round(bm25_score * 0.65, 4)

            trust = self.trust_scorer.score(
                url=candidate.url,
                title=candidate.title,
                snippet=candidate.snippet,
                published_date=candidate.published_date,
            )
            auth = analyze_source_authenticity(
                candidate.url,
                title=candidate.title,
                snippet=candidate.snippet,
            )

            if processed_query.expanded_terms and has_query_match:
                role_cov, role_matches = _role_relevance_score(processed_query.expanded_terms, role_text_lower)
                raw_role_score = 0.55 * role_cov + 0.45 * norm_role_bm25[idx]
                # Damp role boost when (a) the query names explicit numeric IDs (e.g. RFC 9110) or
                # (b) a non-official page barely matches the base query (prevents buzzword hijacking),
                # while keeping full role differentiation for authentic docs and open-ended queries.
                if query_num_ids or (not auth.is_canonical_official and bm25_score < 0.45):
                    role_score = round(raw_role_score * (0.45 + 0.55 * bm25_score), 4)
                else:
                    role_score = round(raw_role_score, 4)
            else:
                role_score, role_matches = 0.0, []
            phrase_score = _phrase_match_score(processed_query, doc_text_lower)
            quality_score = _content_quality_score(candidate)
            official_boost = 0.0
            if has_query_match:
                base_official = _official_domain_match_boost(processed_query, candidate)
                if base_official > 0.0:
                    # Do not blindly boost unrelated pages on an official domain (e.g. a press release
                    # that only mentions the brand name). Give full boost on strong direct query matches
                    # or when the candidate also matches the active role focus.
                    if bm25_score >= 0.70 or (bm25_score >= 0.35 and (not processed_query.expanded_terms or role_score > 0.0)):
                        official_boost = base_official
                    elif bm25_score >= 0.55:
                        official_boost = round(base_official * 0.4, 4)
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

            # For explicit numeric/identifier queries, prioritize core match + title-topic
            # alignment so tangential pages can't win on generic role keywords. For open-ended
            # role queries, keep proven role-differentiation weights intact.
            if query_num_ids:
                eff_w_rel = w.relevance * 0.95 if processed_query.expanded_terms else w.relevance
                eff_w_role = w.role * 0.90 if processed_query.expanded_terms else w.role
            else:
                eff_w_rel = w.relevance * 0.85 if processed_query.expanded_terms else w.relevance
                eff_w_role = w.role * 1.25 if processed_query.expanded_terms else w.role
            eff_w_trust = w.trust * (1.25 if bm25_score >= 0.60 else 1.0 if has_query_match else 0.0)

            # Title-topic alignment boost (only when no role is diluting an entity-only query,
            # or when an explicit numeric identifier is present to separate primary vs tangential).
            title_path_tokens = set(_tokenize(f"{candidate.title} {path_text}"))
            title_cov = (
                sum(1 for t in query_terms if t.lower() in title_path_tokens) / max(len(query_terms), 1)
                if query_terms
                else 0.0
            )
            title_topic_boost = 0.14 if (title_cov >= 0.50 and (query_num_ids or not processed_query.expanded_terms)) else 0.0

            # Prefer canonical originals over unofficial mirrors when both substantially match the query.
            # Never promotes an irrelevant canonical source (requires bm25_score >= 0.45).
            authenticity_adj = 0.0
            if bm25_score >= 0.45:
                if auth.is_canonical_official:
                    authenticity_adj = 0.08
                elif auth.kind == "mirror":
                    authenticity_adj = -0.08

            # Priority 4: Prefer latest major doc version unless query requests an older version,
            # prefer final RFCs over drafts, and prefer chronology/release pages over /blog/all.
            version_adj = 0.0
            parsed_c = urlparse(candidate.url or "")
            path_c = parsed_c.path or ""
            ver_info = _extract_doc_version(candidate.url or "")
            if ver_info:
                host_c, prefix_c, c_ver_str = ver_info
                c_ver = _version_tuple(c_ver_str)
                max_ver = latest_doc_versions.get((host_c, prefix_c))
                if max_ver and c_ver < max_ver and c_ver_str not in processed_query.normalized_query:
                    version_adj -= 0.14
            if has_final_rfc and not wants_draft and _DRAFT_SPEC_URL_RE.search(path_c):
                version_adj -= 0.10
            # Demote documents that explicitly declare themselves obsoleted/superseded/deprecated
            # unless the user is asking for historical/archived docs or pinning an explicit ID (e.g. RFC 7231).
            superseded_penalized = False
            if not wants_superseded and not query_num_ids and _SUPERSEDED_SNIPPET_RE.search(f"{candidate.title} {candidate.snippet}"):
                version_adj -= 0.14
                superseded_penalized = True
            if wants_chronology and has_query_match:
                if _CHRONOLOGY_URL_RE.search(path_c) or _RELEASE_INDEX_PATH_RE.search(path_c):
                    version_adj += 0.08
                elif _BLOG_INDEX_URL_RE.search(path_c):
                    version_adj -= 0.10
                if _EOL_POST_RE.search(path_c) and processed_query.prefers_freshness:
                    version_adj -= 0.12
            if processed_query.role and has_query_match and not wants_chronology:
                role_l = processed_query.role.lower()
                if any(k in role_l for k in ("engineer", "developer", "security", "sre", "architect")):
                    if _OFFICIAL_DOC_PATH_RE.search(path_c):
                        version_adj += 0.05
                    elif _BLOG_PATH_RE.search(path_c) and "blog" not in processed_query.normalized_query.lower():
                        version_adj -= 0.04

            # Prefer latest edition year when query asks for newest/latest without specifying a year.
            if max_edition_year is not None and has_query_match:
                cand_years = [int(y) for y in _EDITION_YEAR_RE.findall(f"{candidate.url} {candidate.title}") if 2010 <= int(y) <= max_edition_year]
                if cand_years:
                    cand_max = max(cand_years)
                    if cand_max == max_edition_year:
                        version_adj += 0.06
                    else:
                        version_adj -= 0.06

            # Conservative freshness separation when newer authoritative dated counterparts
            # exist in the pool for a non-historical, undated query.
            if max_auth_pub_year is not None and has_query_match and not auth.is_suspicious and auth.kind != "mirror":
                eff_pub_str = freshness.effective_date or candidate.published_date
                if eff_pub_str and len(eff_pub_str) >= 4 and eff_pub_str[:4].isdigit():
                    eff_pub_year = int(eff_pub_str[:4])
                    if eff_pub_year == max_auth_pub_year and trust.score >= 0.65:
                        version_adj += 0.05
                    elif not superseded_penalized and max_auth_pub_year - eff_pub_year >= 3:
                        version_adj -= 0.05

            # Prefer unprefixed / English URLs over non-English localized paths on the same host
            # when the query is ASCII/English and an English counterpart exists.
            host_lc = (parsed_c.hostname or "").lower().lstrip("www.")
            if query_is_ascii and host_lc in hosts_with_en and _NON_EN_LOCALE_PATH_RE.match(path_c):
                version_adj -= 0.08

            # Demote personal blog mirrors and low-authority aggregators/social/forums when an
            # official specification/filing/.gov/.edu source is present in the pool.
            if has_official_spec and has_query_match and _PERSONAL_BLOG_HOST_RE.search(host_lc) and not _is_official_spec_host(host_lc):
                version_adj -= 0.08
            if has_official_spec and has_query_match and _LOW_AUTHORITY_AGGREGATOR_RE.search(candidate.url or "") and not _is_official_spec_host(host_lc):
                version_adj -= 0.16

            # Role-URL/title alignment tie-breaker when a role is active so distinct roles
            # select distinct primary sources when role-specific evidence exists.
            if processed_query.expanded_terms and has_query_match:
                title_url_l = f"{candidate.title} {candidate.url}".lower()
                if any(t.lower() in title_url_l for t in processed_query.expanded_terms):
                    version_adj += 0.08

            # Filing-type & short fiscal-year mismatch penalties (e.g., 10-Q or ar03 when query asks for FY2023 10-K).
            cand_id_text = f"{candidate.url} {candidate.title}"
            if wants_10k and has_query_match and _FILING_10Q_CAND_RE.search(cand_id_text):
                version_adj -= 0.22
            if query_4digit_years and has_query_match:
                target_short_years = {y % 100 for y in query_4digit_years}
                short_years = {int(m) for m in _SHORT_YEAR_TOKEN_RE.findall(cand_id_text)}
                if short_years and not (short_years & target_short_years):
                    version_adj -= 0.18

            # Keep suspicious lookalikes/wrappers/shorteners from beating clean primary/relevant
            # results via freshness, role, or quality noise.
            if auth.kind == "lookalike_suspicious":
                eff_w_trust = min(eff_w_trust, w.trust * 0.5)
            final_score = (
                eff_w_rel * bm25_score
                + eff_w_role * role_score
                + eff_w_trust * trust.score
                + w.freshness * freshness.freshness_score
                + w.quality * quality_score
                + w.phrase * phrase_score
                + official_boost
                + title_topic_boost
                + authenticity_adj
                + version_adj
                - w.spam_penalty * spam.spam_score
            )
            if not has_query_match:
                final_score = min(final_score, 0.05)
            final_score = round(final_score, 6)

            why = _build_explanation(
                bm25_norm=bm25_score,
                phrase_score=phrase_score,
                role=processed_query.role,
                role_matches=role_matches,
                official_domain_boost=official_boost,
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
                    "official_domain": official_boost,
                    "title_topic": title_topic_boost,
                    "spam": spam.spam_score,
                    "authenticity": 1.0 if auth.is_canonical_official else 0.0 if auth.is_suspicious else 0.5,
                },
            )
            sort_key = (-final_score, -trust.score, candidate.canonical_url or candidate.url)
            ranked_items.append((sort_key, item))

        ranked_items.sort(key=lambda pair: pair[0])
        return [item for _, item in ranked_items[:limit]]


def format_ranking_diagnostics(
    processed_query: ProcessedQuery,
    ranked: list[RankedDocument],
    *,
    raw_count: int | None = None,
    fallback_used: bool = False,
) -> list[dict[str, object]]:
    """Return compact, secret-free internal per-candidate ranking diagnostics."""
    out: list[dict[str, object]] = []
    for pos, item in enumerate(ranked, start=1):
        out.append(
            {
                "rank": pos,
                "url": item.url,
                "score": item.score,
                "date": item.date,
                "breakdown": dict(item.breakdown),
                "query": processed_query.normalized_query,
                "role": processed_query.role,
                "raw_count": raw_count,
                "fallback_used": fallback_used,
            }
        )
    return out
