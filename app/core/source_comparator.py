"""Deterministic multi-source evidence comparison and independence detection."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.core.freshness_checker import extract_iso_date
from app.utils.url_utils import content_fingerprint, extract_domain, normalize_url

_TOKEN_RE = re.compile(r"[A-Za-z0-9]{3,}")
_NUM_WITH_UNIT_RE = re.compile(
    r"([$€£]\s?\d+(?:,\d{3})*(?:\.\d+)?|\b\d+(?:\.\d+)?\s*(?:%|ms|mb|gb|kb|weeks?|days?|months?|req/s|rps|jobs?/day)\b)",
    re.IGNORECASE,
)
_LOT_RE = re.compile(r"\b(?:lot|batch)\s+([A-Z0-9\-]+)\b", re.IGNORECASE)
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
        "has", "have", "had", "not", "but", "can", "may", "will", "about", "into",
        "more", "than", "also", "been", "being", "their", "they", "there", "which",
    }
)
_OFFICIAL_HOST_RE = re.compile(r"(?:\.gov|\.edu|^(?:docs|developers|developer|security|legal|trust)\.)", re.IGNORECASE)
_EXPERIMENT_TEXT_RE = re.compile(r"\b(?:i|we)\s+(?:ran|tested|benchmarked|measured)\b", re.IGNORECASE)
_LISTICLE_TEXT_RE = re.compile(r"\b(?:top\s+\d+|best\s+[a-z0-9\s]{1,25}\s+for\s+20\d{2}|ultimate\s+guide|compared\s+by\s+experts)\b", re.IGNORECASE)


@dataclass(slots=True)
class ComparableSource:
    """Lightweight representation of a candidate/extracted source for comparison."""

    url: str
    title: str
    text: str
    date: str | None = None
    trust: float = 0.5


@dataclass(slots=True)
class SourceComparisonReport:
    """Cross-source agreement, duplication, and conflict analysis."""

    independent_clusters: int = 0
    corroborated_urls: set[str] = field(default_factory=set)
    copied_urls: set[str] = field(default_factory=set)
    conflicting_urls: set[str] = field(default_factory=set)
    notes_by_url: dict[str, str] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)
    summary: str = ""


def _tokens(text: str) -> set[str]:
    return {
        t.lower()
        for t in _TOKEN_RE.findall(text or "")
        if t.lower() not in _STOPWORDS and not t.isdigit()
    }


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _norm_num(raw: str) -> tuple[str, str]:
    cleaned = re.sub(r"[\s,]+", "", raw.lower())
    m = re.match(r"([$€£]?)(\d+(?:\.\d+)?)([a-z/%]*)", cleaned)
    if not m:
        return (cleaned, "")
    prefix, val, suffix = m.groups()
    return (prefix or suffix.rstrip("s"), val)


def _extract_facts(src: ComparableSource) -> dict[str, set[str]]:
    combined = f"{src.title} {src.text}"
    nums: set[str] = set()
    for raw in _NUM_WITH_UNIT_RE.findall(combined):
        unit, val = _norm_num(raw)
        if unit:
            nums.add(f"{unit}:{val}")
    lots = {m.upper() for m in _LOT_RE.findall(combined)}
    dates: set[str] = set()
    if src.date:
        dates.add(src.date)
    extracted = extract_iso_date(combined)
    if extracted:
        dates.add(extracted)
    return {"nums": nums, "lots": lots, "dates": dates}


def _is_official(src: ComparableSource) -> bool:
    return bool(_OFFICIAL_HOST_RE.search(extract_domain(src.url))) or src.trust >= 0.78


class SourceComparator:
    """Deterministic comparator distinguishing independent agreement, copies, and conflicts."""

    def __init__(self, copy_similarity_threshold: float = 0.80) -> None:
        self.copy_similarity_threshold = copy_similarity_threshold

    def compare(self, sources: list[ComparableSource]) -> SourceComparisonReport:
        if len(sources) < 2:
            return SourceComparisonReport(
                independent_clusters=len(sources),
                summary="",
            )

        # Normalize & deduplicate exact canonical URLs while preserving order.
        unique_sources: list[ComparableSource] = []
        seen_urls: set[str] = set()
        for src in sources:
            canon = normalize_url(src.url)
            if canon in seen_urls:
                continue
            seen_urls.add(canon)
            unique_sources.append(src)

        if len(unique_sources) < 2:
            return SourceComparisonReport(independent_clusters=len(unique_sources), summary="")

        token_sets = [_tokens(f"{s.title} {s.text}") for s in unique_sources]
        fps = [content_fingerprint(s.title, s.text) for s in unique_sources]
        body_fps = [content_fingerprint("", s.text) for s in unique_sources]
        facts = [_extract_facts(s) for s in unique_sources]
        domains = [extract_domain(s.url) for s in unique_sources]

        # 1. Detect mirrored/copied content (NEVER counted as independent confirmation).
        # Also match exact body fingerprint (includes numbers/dates/units) so relabeling a
        # verbatim copy with a different title cannot fake independence.
        copied_urls: set[str] = set()
        cluster_of: list[int] = list(range(len(unique_sources)))
        for i in range(len(unique_sources)):
            for j in range(i + 1, len(unique_sources)):
                same_body = bool(unique_sources[i].text.strip()) and body_fps[i] == body_fps[j]
                is_copy = (
                    (fps[i] == fps[j] and bool(unique_sources[i].text.strip()))
                    or same_body
                    or _jaccard(token_sets[i], token_sets[j]) >= self.copy_similarity_threshold
                    or domains[i] == domains[j]
                )
                if is_copy and cluster_of[j] != cluster_of[i]:
                    cluster_of[j] = cluster_of[i]
                    if domains[i] != domains[j] or fps[i] == fps[j] or same_body or _jaccard(token_sets[i], token_sets[j]) >= self.copy_similarity_threshold:
                        copied_urls.add(unique_sources[j].url)

        independent_clusters = len(set(cluster_of))
        corroborated_urls: set[str] = set()
        conflicting_urls: set[str] = set()
        conflicts: list[str] = []
        notes: dict[str, str] = {}

        for url in copied_urls:
            notes[url] = "Near-duplicate/mirrored content (not independent confirmation)."

        # 2. Compare across INDEPENDENT clusters only.
        for i in range(len(unique_sources)):
            for j in range(i + 1, len(unique_sources)):
                if cluster_of[i] == cluster_of[j]:
                    continue
                si, sj = unique_sources[i], unique_sources[j]
                topic_sim = _jaccard(token_sets[i], token_sets[j])
                # Skip unrelated pages (don't compare pasta vs. ferry timetables).
                if topic_sim < 0.12:
                    continue

                fi, fj = facts[i], facts[j]
                pair_conflicts: list[str] = []

                # Numeric conflicts on same unit (e.g., weeks:5 vs weeks:17)
                nums_i: dict[str, set[str]] = {}
                nums_j: dict[str, set[str]] = {}
                for entry in fi["nums"]:
                    u, v = entry.split(":", 1)
                    nums_i.setdefault(u, set()).add(v)
                for entry in fj["nums"]:
                    u, v = entry.split(":", 1)
                    nums_j.setdefault(u, set()).add(v)
                for unit in sorted(set(nums_i) & set(nums_j)):
                    if nums_i[unit] != nums_j[unit] and not (nums_i[unit] & nums_j[unit]):
                        pair_conflicts.append(
                            f"numeric({unit}:{','.join(sorted(nums_i[unit]))}_vs_{','.join(sorted(nums_j[unit]))})"
                        )

                # Product lot ID conflicts
                if fi["lots"] and fj["lots"] and fi["lots"] != fj["lots"] and not (fi["lots"] & fj["lots"]):
                    pair_conflicts.append("lot_id_mismatch")

                # Date conflicts when same topic is asserted (skip blog/listicle publish date vs experiment date).
                is_bench_vs_listicle = (
                    (bool(_EXPERIMENT_TEXT_RE.search(f"{si.title} {si.text}")) and bool(_LISTICLE_TEXT_RE.search(f"{sj.title} {sj.text}")))
                    or (bool(_EXPERIMENT_TEXT_RE.search(f"{sj.title} {sj.text}")) and bool(_LISTICLE_TEXT_RE.search(f"{si.title} {si.text}")))
                )
                if fi["dates"] and fj["dates"] and not (fi["dates"] & fj["dates"]) and not is_bench_vs_listicle:
                    pair_conflicts.append(
                        f"date({max(fi['dates'])}_vs_{max(fj['dates'])})"
                    )

                if pair_conflicts:
                    conflicting_urls.add(si.url)
                    conflicting_urls.add(sj.url)
                    for item in pair_conflicts:
                        if item not in conflicts:
                            conflicts.append(item)
                    official_i = _is_official(si)
                    official_j = _is_official(sj)
                    if official_i != official_j:
                        off_note = "Official source differs from secondary source."
                        sec_note = "Conflicts with higher-authority source."
                        notes[si.url] = off_note if official_i else sec_note
                        notes[sj.url] = off_note if official_j else sec_note
                    else:
                        note = f"Conflicts with another source ({pair_conflicts[0]})."
                        notes.setdefault(si.url, note)
                        notes.setdefault(sj.url, note)
                else:
                    # Agreeing numeric/date/lot facts across independent clusters -> corroboration!
                    shared_facts = bool(
                        (fi["nums"] & fj["nums"])
                        or (fi["lots"] & fj["lots"])
                        or (fi["dates"] & fj["dates"])
                    )
                    if shared_facts or topic_sim >= 0.30:
                        corroborated_urls.add(si.url)
                        corroborated_urls.add(sj.url)
                        notes.setdefault(si.url, "Corroborated by an independent source.")
                        notes.setdefault(sj.url, "Corroborated by an independent source.")

        summary_parts: list[str] = []
        if conflicts:
            summary_parts.append(f"Conflicts detected across sources: {', '.join(conflicts[:3])}.")
        if corroborated_urls:
            summary_parts.append(f"{len(corroborated_urls)} sources show independent corroboration.")
        if copied_urls:
            summary_parts.append(f"{len(copied_urls)} mirrored/duplicate source(s) excluded from independence.")

        return SourceComparisonReport(
            independent_clusters=independent_clusters,
            corroborated_urls=corroborated_urls,
            copied_urls=copied_urls,
            conflicting_urls=conflicting_urls,
            notes_by_url=notes,
            conflicts=conflicts,
            summary=" ".join(summary_parts).strip(),
        )
