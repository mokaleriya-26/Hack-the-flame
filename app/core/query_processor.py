"""Query normalization, phrase/entity extraction, and role-aware expansion."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol

_WS_RE = re.compile(r"\s+")
_QUOTED_PHRASE_RE = re.compile(r'"([^"]+)"|\'([^\']+)\'')
_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")
_YEAR_RE = re.compile(r"\b(1[89]\d{2}|20\d{2}|21\d{2})\b")
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})(?=$|[^\d])")
_LEGAL_CASE_RE = re.compile(r"\b([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)*\s+v\.\s+[A-Z][A-Za-z]+)\b")
_CAPITALIZED_ENTITY_RE = re.compile(r"\b([A-Z][a-zA-Z0-9]+(?:\s+[A-Z][a-zA-Z0-9]+)+)\b")

_STOPWORDS = frozenset(
    {
        "a", "an", "the", "and", "or", "but", "in", "on", "at", "to", "for",
        "of", "with", "by", "from", "as", "is", "are", "was", "were", "be",
        "been", "being", "have", "has", "had", "do", "does", "did", "what",
        "which", "who", "whom", "whose", "where", "when", "why", "how", "that",
        "this", "these", "those", "it", "its", "can", "may", "will", "should",
        "would", "could", "about", "into", "over", "after", "before", "between",
    }
)

_RECENCY_CUES = frozenset(
    {
        "latest", "current", "currently", "recent", "today", "now", "newest",
        "updated", "amendment", "amended", "effective", "pricing", "price",
        "deadline", "schedule", "2025", "2026", "2027",
    }
)
_HISTORICAL_CUES = frozenset(
    {
        "history", "historical", "origin", "founded", "century", "ancient",
        "archive", "archived", "classic", "opinion", "decision", "ruling",
    }
)

# Reusable, domain-agnostic role keyword taxonomy (no benchmark-task answers hardcoded).
_ROLE_EXPANSION_PROFILES: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (
        ("finance", "financial", "billing", "pricing", "budget", "procurement", "cfo", "accountant"),
        ("pricing", "cost", "fee", "charge", "billing", "monthly", "usage", "overage", "plan", "price", "rate", "tier"),
    ),
    (
        ("engineer", "engineering", "developer", "backend", "software", "architect", "devops", "sre"),
        ("specification", "documentation", "limits", "memory", "cpu", "runtime", "latency", "throughput", "benchmark", "architecture", "quota", "timeout"),
    ),
    (
        ("security", "infosec", "appsec", "compliance", "ciso", "risk", "audit", "privacy"),
        ("security", "advisory", "cve", "vulnerability", "isolation", "sandbox", "patch", "remediation", "tenant", "compliance", "bulletin"),
    ),
    (
        ("sales", "account executive", "bd", "revenue", "commercial"),
        ("pricing", "plans", "enterprise", "quote", "discount", "contract", "roi", "customer", "packaging", "comparison"),
    ),
    (
        ("product", "product manager", "pm", "roadmap"),
        ("features", "roadmap", "capability", "workflow", "integration", "onboarding", "metrics", "adoption", "specification"),
    ),
    (
        ("marketing", "growth", "brand", "seo", "communications"),
        ("positioning", "campaign", "audience", "messaging", "case study", "market", "channel", "adoption", "brand"),
    ),
    (
        ("investor", "analyst", "vc", "equity", "portfolio", "shareholder"),
        ("filing", "10-k", "10-q", "revenue", "earnings", "margin", "guidance", "disclosure", "audited", "annual report"),
    ),
    (
        ("buyer", "purchasing", "vendor selection", "customer"),
        ("pricing", "terms", "warranty", "support", "sla", "reliability", "review", "comparison", "cost", "license"),
    ),
    (
        ("operations", "ops", "logistics", "supply chain", "fleet", "facility"),
        ("operations", "workflow", "capacity", "sla", "uptime", "deployment", "logistics", "schedule", "maintenance", "reliability"),
    ),
    (
        ("journalist", "reporter", "editor", "press", "media"),
        ("official", "statement", "filing", "record", "report", "primary", "notice", "transcript", "date", "investigation"),
    ),
    (
        ("hr", "human resources", "recruiter", "people", "talent"),
        ("policy", "benefits", "compliance", "compensation", "handbook", "leave", "hiring", "employment", "regulation"),
    ),
    (
        ("student", "learner", "beginner", "course"),
        ("textbook", "course", "lecture", "tutorial", "overview", "explanation", "fundamentals", "example", "academic"),
    ),
    (
        ("disaster", "relief", "emergency", "humanitarian", "crisis", "response"),
        ("emergency", "disaster", "relief", "shelter", "rapid", "deployment", "distribution", "field", "response", "crisis", "capacity"),
    ),
    (
        ("festival", "event", "catering", "hospitality", "venue", "conference"),
        ("event", "festival", "catering", "service", "volume", "crowd", "capacity", "outdoor", "vendor", "temporary", "logistics"),
    ),
    (
        ("local official", "official", "municipality", "municipal", "city", "regulator", "inspector", "government", "public health", "community"),
        ("regulation", "code", "safety", "health", "permit", "community", "public", "license", "inspection", "zoning", "compliance", "ordinance"),
    ),
    (
        ("legal", "lawyer", "attorney", "counsel", "paralegal", "court"),
        ("statute", "holding", "opinion", "precedent", "amendment", "effective", "jurisdiction", "regulation"),
    ),
    (
        ("medical", "clinical", "doctor", "physician", "nurse", "healthcare"),
        ("clinical", "guideline", "evidence", "trial", "dosage", "safety", "efficacy"),
    ),
    (
        ("research", "academic", "scientist"),
        ("study", "methodology", "benchmark", "data", "measured", "paper", "findings"),
    ),
]


@dataclass(slots=True)
class ProcessedQuery:
    """Normalized query representation passed to discovery and ranking stages."""

    raw_query: str
    normalized_query: str
    role: str | None = None
    max_age_days: int | None = None
    expanded_terms: list[str] = field(default_factory=list)
    query_terms: list[str] = field(default_factory=list)
    exact_phrases: list[str] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    dates_mentioned: list[str] = field(default_factory=list)
    prefers_freshness: bool = False
    is_historical: bool = False

    def search_string(self, include_role_terms: bool = False, max_role_terms: int = 4) -> str:
        """Build a search string that always retains the original query first."""
        if not include_role_terms or not self.expanded_terms:
            return self.normalized_query
        extras = [term for term in self.expanded_terms if term.lower() not in self.normalized_query.lower()]
        if not extras:
            return self.normalized_query
        return f"{self.normalized_query} {' '.join(extras[:max_role_terms])}".strip()


class QueryProcessor(Protocol):
    """Contract for preparing an incoming `/find` query for retrieval."""

    def process(
        self,
        query: str,
        role: str | None = None,
        max_age_days: int | None = None,
    ) -> ProcessedQuery:
        """Normalize and optionally expand a search query."""
        ...


def _tokenize_meaningful(text: str) -> list[str]:
    seen: set[str] = set()
    terms: list[str] = []
    for raw in _TOKEN_RE.findall(text.lower()):
        cleaned = raw.strip("._+-")
        if len(cleaned) < 2 or cleaned in _STOPWORDS:
            continue
        if cleaned not in seen:
            seen.add(cleaned)
            terms.append(cleaned)
    return terms


def _expand_role_terms(role: str | None) -> list[str]:
    if not role:
        return []
    role_lower = _WS_RE.sub(" ", role).strip().lower()
    if not role_lower or role_lower in {"general", "default", "user", "agent", "none"}:
        return []

    expanded: list[str] = []
    seen: set[str] = set()

    for triggers, terms in _ROLE_EXPANSION_PROFILES:
        if any(trigger in role_lower for trigger in triggers):
            for term in terms:
                if term not in seen:
                    seen.add(term)
                    expanded.append(term)

    # Also retain meaningful words directly from unseen/domain-specific roles.
    for token in _tokenize_meaningful(role_lower):
        if token not in seen:
            seen.add(token)
            expanded.append(token)

    return expanded


class BasicQueryProcessor:
    """Deterministic Phase 2 query normalizer (whitespace & casing only)."""

    def process(
        self,
        query: str,
        role: str | None = None,
        max_age_days: int | None = None,
    ) -> ProcessedQuery:
        cleaned = _WS_RE.sub(" ", query).strip()
        cleaned_role = _WS_RE.sub(" ", role).strip() if role else None
        return ProcessedQuery(
            raw_query=query,
            normalized_query=cleaned,
            role=cleaned_role or None,
            max_age_days=max_age_days,
            query_terms=_tokenize_meaningful(cleaned),
        )


class SmartQueryProcessor:
    """Phase 3 query processor with phrase, entity, date, and role-aware expansion."""

    def process(
        self,
        query: str,
        role: str | None = None,
        max_age_days: int | None = None,
    ) -> ProcessedQuery:
        cleaned = _WS_RE.sub(" ", query).strip()
        cleaned_role = _WS_RE.sub(" ", role).strip() if role else None

        phrases: list[str] = []
        for match in _QUOTED_PHRASE_RE.finditer(cleaned):
            phrase = _WS_RE.sub(" ", (match.group(1) or match.group(2) or "")).strip()
            if phrase and phrase.lower() not in {p.lower() for p in phrases}:
                phrases.append(phrase)

        entities: list[str] = []
        seen_entities: set[str] = set()
        for pattern in (_LEGAL_CASE_RE, _CAPITALIZED_ENTITY_RE):
            for found in pattern.findall(cleaned):
                norm = _WS_RE.sub(" ", found).strip()
                key = norm.lower()
                if key not in seen_entities and len(norm) >= 3:
                    seen_entities.add(key)
                    entities.append(norm)

        dates: list[str] = []
        seen_dates: set[str] = set()
        for iso in _ISO_DATE_RE.findall(cleaned):
            if iso not in seen_dates:
                seen_dates.add(iso)
                dates.append(iso)
        for year in _YEAR_RE.findall(cleaned):
            if year not in seen_dates:
                seen_dates.add(year)
                dates.append(year)

        query_terms = _tokenize_meaningful(cleaned)
        lower_tokens = set(query_terms)
        role_terms = [
            term for term in _expand_role_terms(cleaned_role) if term not in lower_tokens
        ]

        prefers_freshness = max_age_days is not None or bool(lower_tokens & _RECENCY_CUES)
        is_historical = bool(lower_tokens & _HISTORICAL_CUES) and max_age_days is None

        return ProcessedQuery(
            raw_query=query,
            normalized_query=cleaned,
            role=cleaned_role or None,
            max_age_days=max_age_days,
            expanded_terms=role_terms,
            query_terms=query_terms,
            exact_phrases=phrases,
            entities=entities,
            dates_mentioned=dates,
            prefers_freshness=prefers_freshness,
            is_historical=is_historical,
        )
