"""Official SEC EDGAR filing discovery and XBRL company-facts extraction."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote_plus

from app.core.search_engine import CandidateDocument
from app.utils.safe_http import SafeHttpClient

logger = logging.getLogger("flame.sec_edgar")

_SEC_FILING_QUERY_RE = re.compile(
    r"\b(?:10[- ]?k|10[- ]?q|annual\s+report|sec\s+filing|edgar|"
    r"consolidated\s+(?:balance\s+sheet|statements?)|"
    r"property,?\s+plant\s+and\s+equipment|goodwill|deferred\s+tax|"
    r"total\s+current\s+assets|inventories|total\s+assets|net\s+sales|"
    r"cash\s+and\s+short[- ]term\s+investments)\b",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_STOP_QUERY_WORDS = frozenset(
    {
        "in", "on", "of", "the", "and", "for", "with", "from", "to", "at", "by",
        "10-k", "10k", "10-q", "10q", "fy", "annual", "report", "inc", "corp",
        "corporation", "company", "balance", "sheet", "total", "net", "two",
        "years", "year", "consolidated", "statements", "goodwill", "assets",
        "inventories", "current", "deferred", "tax", "property", "plant",
        "equipment", "cash", "short-term", "investments", "sales", "income",
    }
)


def is_sec_financial_query(query: str) -> bool:
    """Return True when `query` targets SEC corporate filings or financial statements."""
    return bool(_SEC_FILING_QUERY_RE.search(query or ""))


def _extract_company_and_form(query: str) -> tuple[str, str, int | None]:
    years = [int(y) for y in _YEAR_RE.findall(query or "") if 1995 <= int(y) <= 2035]
    target_year = max(years) if years else None
    form = "10-Q" if re.search(r"\b10[- ]?q\b", query or "", re.IGNORECASE) else "10-K"

    # Prefer capitalized entity words or non-stopword tokens as the EFTS search terms.
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9&.'-]{1,}", query or "")
    company_terms: list[str] = []
    for tok in tokens:
        low = tok.lower().rstrip("'s")
        if low in _STOP_QUERY_WORDS or re.fullmatch(r"fy\d{2,4}", low):
            continue
        if tok[0].isupper() or len(company_terms) < 3:
            company_terms.append(tok.rstrip("'s"))
        if len(company_terms) >= 4:
            break
    return " ".join(company_terms), form, target_year


@dataclass(slots=True)
class XbrlFactRecord:
    """Normalized SEC XBRL company-facts data point preserving unit and period."""

    entity_name: str
    cik: str
    concept: str
    label: str
    value: float | int
    unit: str
    form: str
    fiscal_year: int | None
    fiscal_period: str | None
    period_start: str | None
    period_end: str | None
    filed: str | None
    accession: str | None

    def format_summary(self) -> str:
        period = f"{self.period_start} to {self.period_end}" if self.period_start else (self.period_end or "unknown")
        fy = f"FY{self.fiscal_year}" if self.fiscal_year else ""
        fp = self.fiscal_period or ""
        return (
            f"{self.label} ({self.concept}) | {self.form} {fy} {fp} | "
            f"Period: {period} | Value: {self.value:,} {self.unit}"
        ).strip()


def extract_xbrl_company_facts(
    payload: dict[str, Any],
    *,
    concept_query: str = "",
    fiscal_year: int | None = None,
    form_type: str = "10-K",
    limit: int = 10,
) -> list[XbrlFactRecord]:
    """Extract matching structured facts from SEC `data.sec.gov/api/xbrl/companyfacts` JSON."""
    entity_name = str(payload.get("entityName") or "")
    cik = str(payload.get("cik") or "").zfill(10)
    facts_root = payload.get("facts") or {}
    q_tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9]{2,}", concept_query or "") if t.lower() not in _STOP_QUERY_WORDS]

    matches: list[tuple[int, XbrlFactRecord]] = []
    for taxonomy in ("us-gaap", "ifrs-full", "dei"):
        tax_map = facts_root.get(taxonomy)
        if not isinstance(tax_map, dict):
            continue
        for concept_name, concept_obj in tax_map.items():
            if not isinstance(concept_obj, dict):
                continue
            label = str(concept_obj.get("label") or concept_name)
            haystack = f"{concept_name} {label}".lower()
            score = sum(1 for t in q_tokens if t in haystack) if q_tokens else 1
            if q_tokens and score == 0:
                continue

            units_map = concept_obj.get("units") or {}
            for unit_name, entries in units_map.items():
                if not isinstance(entries, list):
                    continue
                for item in entries:
                    if not isinstance(item, dict):
                        continue
                    item_form = str(item.get("form") or "")
                    if form_type and item_form and item_form.upper() != form_type.upper():
                        continue
                    fy_raw = item.get("fy")
                    fy_int = int(fy_raw) if isinstance(fy_raw, (int, float)) or (isinstance(fy_raw, str) and fy_raw.isdigit()) else None
                    fp = str(item.get("fp") or "")
                    # For 10-K annual queries, prefer FY entries over quarterly frames unless none exist.
                    if form_type.upper() == "10-K" and fp and fp.upper() != "FY":
                        continue
                    if fiscal_year is not None and fy_int is not None and fy_int != fiscal_year:
                        # Also allow period_end year match when fiscal year differs from calendar year.
                        end_s = str(item.get("end") or "")
                        if not end_s.startswith(str(fiscal_year)):
                            continue
                    val = item.get("val")
                    if not isinstance(val, (int, float)):
                        continue
                    rec = XbrlFactRecord(
                        entity_name=entity_name,
                        cik=cik,
                        concept=concept_name,
                        label=label,
                        value=val,
                        unit=str(unit_name),
                        form=item_form or form_type,
                        fiscal_year=fy_int,
                        fiscal_period=fp or None,
                        period_start=str(item.get("start")) if item.get("start") else None,
                        period_end=str(item.get("end")) if item.get("end") else None,
                        filed=str(item.get("filed")) if item.get("filed") else None,
                        accession=str(item.get("accn")) if item.get("accn") else None,
                    )
                    exact_fy_bonus = 2 if (fiscal_year is not None and fy_int == fiscal_year) else 0
                    matches.append((score + exact_fy_bonus, rec))

    matches.sort(key=lambda pair: (-pair[0], -(pair[1].fiscal_year or 0), pair[1].concept))
    return [rec for _, rec in matches[:limit]]


class SecEdgarSearchProvider:
    """Discovers official SEC EDGAR filings via `efts.sec.gov` without fabricating results."""

    name = "sec_edgar"

    def __init__(self, http_client: SafeHttpClient, *, timeout_seconds: float = 4.5) -> None:
        self.http_client = http_client
        self.timeout_seconds = timeout_seconds

    async def search(self, query: str, *, limit: int = 5, account: Any = None) -> list[CandidateDocument]:
        if account is not None or not is_sec_financial_query(query):
            return []

        entity_q, form, target_year = _extract_company_and_form(query)
        if not entity_q:
            return []

        params: dict[str, str | int] = {
            "q": entity_q,
            "forms": form,
        }
        if target_year is not None:
            # Annual reports for fiscal year Y are typically filed in Y or Y+1.
            params["dateRange"] = "custom"
            params["startdt"] = f"{target_year}-01-01"
            params["enddt"] = f"{target_year + 1}-12-31"

        try:
            resp = await self.http_client.get(
                "https://efts.sec.gov/LATEST/search-index",
                params=params,
                headers={"Accept": "application/json"},
                timeout_seconds=self.timeout_seconds,
                max_retries=0,
            )
            if resp.status_code != 200:
                return []
            data = json.loads(resp.text())
        except Exception as exc:
            logger.debug("SEC EFTS lookup skipped (%s): %s", quote_plus(entity_q), type(exc).__name__)
            return []

        hits = ((data.get("hits") or {}).get("hits")) or []
        results: list[CandidateDocument] = []
        for idx, hit in enumerate(hits):
            if len(results) >= limit:
                break
            src = hit.get("_source") or {}
            ciks = src.get("ciks") or []
            adsh = str(src.get("adsh") or "")
            doc_id = str(hit.get("_id") or "")
            # EFTS `_id` is typically `{accession}:{filename}`
            filename = doc_id.split(":", 1)[1] if ":" in doc_id else ""
            if not ciks or not adsh or not filename:
                continue
            cik_num = str(int(str(ciks[0])))
            acc_nodash = adsh.replace("-", "")
            filing_url = f"https://www.sec.gov/Archives/edgar/data/{cik_num}/{acc_nodash}/{filename}"
            display_names = src.get("display_names") or []
            company_label = str(display_names[0]) if display_names else entity_q
            file_date = str(src.get("file_date") or "") or None
            period_end = str(src.get("period_ending") or "") or None
            form_type = str(src.get("form") or form)
            snippet = (
                f"Official SEC EDGAR {form_type} filing for {company_label}. "
                f"Period ending: {period_end or 'unknown'}. Filed: {file_date or 'unknown'}."
            )
            results.append(
                CandidateDocument(
                    url=filing_url,
                    title=f"{company_label} Form {form_type} ({period_end or file_date or ''})".strip(),
                    snippet=snippet,
                    published_date=file_date,
                    origin=self.name,
                    metadata={"provider_rank": idx + 1, "retrieval_step": "sec_edgar"},
                )
            )
        return results
