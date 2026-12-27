"""Service layer for `POST /find`."""

from __future__ import annotations

import logging
import os

from app.api.schemas import FindRequest, FindResponse, FindResult
from app.core.query_processor import QueryProcessor, SmartQueryProcessor
from app.core.ranking_engine import RankingEngine, format_ranking_diagnostics
from app.core.search_engine import SearchEngine
from app.core.security_filter import SecurityFilter, inspect_suspicious_url
from app.core.source_comparator import ComparableSource, SourceComparator
from app.services.exceptions import NotImplementedServiceError, ServiceError
from app.utils.cache import SQLiteSearchCache, build_find_cache_key
from app.utils.evidence_tracer import trace_event
from app.utils.limits import fits_byte_limit

logger = logging.getLogger("flame.services.find")


def _append_note(why: str, note: str, max_len: int = 300) -> str:
    if not note or note.lower() in why.lower():
        return why[:max_len]
    combined = f"{why.rstrip()} {note}".strip()
    return combined[:max_len]


class FindService:
    """Orchestrates query processing, caching, discovery, comparison, security scan, and ranking."""

    def __init__(
        self,
        query_processor: QueryProcessor | None = None,
        search_engine: SearchEngine | None = None,
        ranking_engine: RankingEngine | None = None,
        cache: SQLiteSearchCache | None = None,
        security_filter: SecurityFilter | None = None,
        source_comparator: SourceComparator | None = None,
        max_results: int = 10,
        max_candidates: int = 30,
    ) -> None:
        self.query_processor = query_processor or SmartQueryProcessor()
        self.search_engine = search_engine
        self.ranking_engine = ranking_engine
        self.cache = cache
        self.security_filter = security_filter
        self.source_comparator = source_comparator
        self.max_results = max_results
        self.max_candidates = max_candidates

    async def find(self, request: FindRequest) -> FindResponse:
        """Process a `/find` request and return ranked, explained, scanned sources."""
        max_age_days = request.freshness.max_age_days if request.freshness else None
        processed = self.query_processor.process(
            query=request.query,
            role=request.role,
            max_age_days=max_age_days,
        )

        if self.search_engine is None or self.ranking_engine is None:
            raise NotImplementedServiceError(
                "/find search backend is not configured."
            )

        provider_sig = str(getattr(self.search_engine, "provider_signature", "custom"))
        cache_key: str | None = None
        # Never cache authenticated requests (risk of leaking scoped/private results).
        if self.cache is not None and self.cache.enabled and request.account is None:
            cache_key = build_find_cache_key(
                normalized_query=processed.normalized_query,
                role=processed.role,
                max_age_days=max_age_days,
                source_search_url=request.source.search_url if request.source else None,
                provider_signature=provider_sig,
            )
            cached = self.cache.get(cache_key)
            if cached is not None:
                logger.info("POST /find cache hit")
                trace_event(
                    "/find",
                    "cache_hit",
                    original_query=request.query,
                    role=request.role,
                    results_count=len(cached.get("results", [])),
                )
                return FindResponse.model_validate(cached)

        candidate_limit = max(self.max_results * 2, min(self.max_candidates, 30))
        candidates = await self.search_engine.search(
            processed_query=processed,
            source=request.source,
            account=request.account,
            limit=candidate_limit,
        )

        # P2: Scan candidate titles, snippets, descriptions, and URLs for prompt injection / suspicious links.
        candidate_notes: dict[str, str] = {}
        snippet_by_url: dict[str, str] = {}
        for cand in candidates:
            snippet_by_url[cand.url] = cand.snippet or ""
            notes: list[str] = []
            if self.security_filter is not None:
                meta_text = " ".join(
                    str(v) for v in (cand.metadata or {}).values() if isinstance(v, str)
                )
                combined = f"{cand.title}\n{cand.snippet}\n{meta_text}".strip()
                scan = self.security_filter.scan(combined, source_url=cand.url)
                if scan.injection_detected:
                    notes.append("[Caution: untrusted snippet contains prompt-injection directives.]")
            url_flags = inspect_suspicious_url(cand.url)
            if url_flags:
                notes.append(f"[Caution: suspicious link ({', '.join(url_flags[:2])}).]")
            if notes:
                candidate_notes[cand.url] = " ".join(notes)

        ranked = self.ranking_engine.rank(
            processed_query=processed,
            candidates=candidates,
            limit=self.max_results,
        )

        if os.environ.get("FLAME_RANKING_DEBUG", "").strip().lower() in {"1", "true", "yes"}:
            diag = format_ranking_diagnostics(processed, ranked, raw_count=len(candidates))
            logger.debug("Ranking diagnostics: %s", diag)

        # P1: Deterministic cross-source comparison on top ranked candidates (zero extra HTTP fetches).
        # Apply a modest demotion to mirrored/copied secondary URLs so originals stay ahead of copies.
        comparison_notes: dict[str, str] = {}
        copied_urls: set[str] = set()
        if self.source_comparator is not None and len(ranked) >= 2:
            comparable = [
                ComparableSource(
                    url=item.url,
                    title=item.title,
                    text=snippet_by_url.get(item.url, ""),
                    date=item.date,
                    trust=item.trust,
                )
                for item in ranked[: self.max_results]
            ]
            report = self.source_comparator.compare(comparable)
            comparison_notes = report.notes_by_url
            copied_urls = report.copied_urls

        ordered_ranked = sorted(
            ranked[: self.max_results],
            key=lambda item: (1 if item.url in copied_urls else 0, -item.score),
        )
        providers_used = sorted({c.origin for c in candidates if c.origin})
        subqueries_used = sorted(
            {
                str(c.metadata.get("subquery"))
                for c in candidates
                if isinstance(c.metadata, dict) and c.metadata.get("subquery")
            }
        )
        trace_event(
            "/find",
            "completed",
            original_query=request.query,
            role=request.role,
            providers=providers_used,
            subqueries=subqueries_used,
            raw_candidates=len(candidates),
            ranked_urls=[
                {"url": item.url, "score": item.score, "trust": item.trust}
                for item in ordered_ranked
            ],
        )

        results: list[FindResult] = []
        for item in ordered_ranked:
            why = item.why
            if item.url in comparison_notes:
                why = _append_note(why, comparison_notes[item.url])
            if item.url in candidate_notes:
                why = _append_note(why, candidate_notes[item.url])
            results.append(
                FindResult(
                    url=item.url,
                    title=item.title,
                    date=item.date,
                    trust=item.trust,
                    why=why[:300],
                )
            )

        # Guarantee strict 64 KiB contract cap by dropping lowest-ranked trailing items if needed.
        while results and not fits_byte_limit("/find", {"results": [r.model_dump() for r in results]}):
            results.pop()

        response = FindResponse(results=results)
        if not fits_byte_limit("/find", response.model_dump()):
            raise ServiceError(
                code="internal",
                message="/find response exceeded the 64 KiB contract limit.",
                status_code=500,
            )

        if cache_key is not None and self.cache is not None:
            self.cache.set(cache_key, response.model_dump())

        return response
