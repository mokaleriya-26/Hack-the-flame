"""Explainable, configurable source trust and authority scoring."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import parse_qsl, unquote, urlparse

_MEASURED_DATA_RE = re.compile(
    r"(?:\b\d+(?:\.\d+)?\s*(?:ms|us|µs|sec|seconds?|jobs?/day|jobs?/s|ops/s|req/s|rps|qps|mb|gb|kb|tb|p50|p95|p99)\b|"
    r"\b(?:p50|p95|p99)\s*[:=]?\s*\d+(?:\.\d+)?\s*(?:ms|s)?\b|"
    r"\bn\s*=\s*\d+(?:,\d{3})*\b|"
    r"\b(?:i|we)\s+(?:ran|tested|benchmarked|measured)\b[^.]{0,80}\d+)",
    re.IGNORECASE,
)
_PRIMARY_EVIDENCE_RE = re.compile(
    r"\b(experiment|dataset|statute|opinion|ruling|judgment|holding|"
    r"rfc\s*\d+|doi\s*:|peer[- ]reviewed|official\s+documentation|release\s+notes|"
    r"specification|changelog|security\s+advisory|recall\s+notice|safety\s+notice|"
    r"form\s+10[- ]?[kq]|annual\s+report|quarterly\s+report|sec\s+filing|press\s+release|"
    r"standard\s+(?:iso|ieee|w3c|ietf|nist)|"
    r"court\s+of\s+appeals|supreme\s+court|reproducible|workload|hardware|"
    r"\d+\s+F\.\s*(?:2d|3d|4th)\s+\d+|\d+\s+U\.S\.\s+\d+|\d+\s+S\.\s*Ct\.\s+\d+)\b",
    re.IGNORECASE,
)
_SECONDARY_SUMMARY_RE = re.compile(
    r"\b(headnote|editorial\s+summary|case\s+digest|syndicated\s+from|republished\s+from|"
    r"originally\s+published\s+(?:on|at)|copied\s+from|homework\s+help|study\s+guide|"
    r"unlock\s+this\s+answer|view\s+the\s+full\s+answer|ai[- ]generated\s+summary)\b",
    re.IGNORECASE,
)
_FORUM_UGC_RE = re.compile(
    r"/(?:forum|forums|thread|threads|discussions?|questions?|community|comments?)/",
    re.IGNORECASE,
)
_STANDARDS_DOMAIN_RE = re.compile(
    r"(?:^|\.)(?:rfc-editor\.org|w3\.org|ietf\.org|iso\.org|ieee\.org|"
    r"nist\.gov|ecfr\.gov|sec\.gov|cve\.org|mitre\.org|federalregister\.gov|congress\.gov|"
    r"peps\.python\.org|docs\.python\.org|aclanthology\.org|nobelprize\.org|"
    r"olympics\.com|fifa\.com|statcan\.gc\.ca|census\.gov|supremecourt\.gov|"
    r"supreme\.justia\.com|tile\.loc\.gov|uscourts\.gov|nasa\.gov|jpl\.nasa\.gov|"
    r"law\.cornell\.edu|oyez\.org|iana\.org|postgresql\.org|djangoproject\.com|"
    r"go\.dev|ruby-lang\.org|sqlite\.org|developers\.cloudflare\.com)$",
    re.IGNORECASE,
)
_LOW_VALUE_SOCIAL_DOMAINS = frozenset({"facebook.com", "instagram.com", "threads.com", "threads.net"})
_LOW_VALUE_HOMEWORK_DOMAINS = frozenset({"chegg.com", "numerade.com", "brainly.com", "askfilo.com", "study.com"})
_MIRROR_AGGREGATOR_DOMAINS = frozenset(
    {
        "nina.az", "grokipedia.com", "whereig.com", "fandom.com", "unanswered.io",
        "rfc.dk", "sqlite.p2hp.com", "everybodywiki.com", "quadrodemedalhas.com",
        "versionlog.com", "devnewsletter.com", "vedantu.com", "legalclarity.org",
        "studicata.com", "floridacourtrules.com",
    }
)
_ARCHIVE_SNAPSHOT_RE = re.compile(r"(?:^web\.archive\.org/web/|^archive\.org/stream/)", re.IGNORECASE)
_DATASET_PATH_RE = re.compile(r"^/datasets/", re.IGNORECASE)
_USCOURTS_EDU_PATH_RE = re.compile(r"/educational-resources/", re.IGNORECASE)
_FEED_PATH_RE = re.compile(r"(?:/feed/?$|/rss(?:\.xml)?/?$|/atom\.xml/?$)", re.IGNORECASE)
_STAGING_HOST_RE = re.compile(r"(?:\.preview\.|^wasm-testing\.|^staging\.|^dev-preview\.)", re.IGNORECASE)
_DRAFT_PATH_RE = re.compile(r"/(?:draft|staging|preview)/", re.IGNORECASE)
_VIDEO_WATCH_RE = re.compile(r"(?:^|\.)youtube\.com$", re.IGNORECASE)
_SUPREME_DOCKET_PATH_RE = re.compile(r"/docketpdf/", re.IGNORECASE)
_OFFICIAL_MULTI_SLD = frozenset({"co", "gov", "ac", "org", "edu", "net", "ne", "or", "go", "com"})
_SHORTENER_DOMAINS = frozenset(
    {
        "bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "buff.ly",
        "is.gd", "rb.gy", "cutt.ly", "shorturl.at", "lnkd.in",
    }
)
_AUTHORITY_HOST_TOKENS = (
    "rfc-editor", "ietf", "nist", "ecfr", "supremecourt", "federalregister",
    "congress", "fda", "epa", "cdc", "irs", "sec", "who", "w3c", "ieee", "iso",
    "openssl", "apache", "python", "fastapi", "cloudflare", "github", "microsoft",
    "google", "mitre", "cve",
)
_MIRROR_SUBDOMAIN_TOKENS = frozenset(
    {"ietf", "rfc", "rfc-editor", "w3", "w3c", "iso", "ieee", "nist", "ecfr", "sec", "fda", "epa", "cdc", "irs", "who"}
)
_WRAPPER_PATH_RE = re.compile(
    r"(?:/(?:view|proxy|mirror|cache|cached|reader|embed|frame|amp)/(?:https?(?::|%3a)|www\.|[a-z0-9-]+\.(?:org|gov|edu|int|com|net|io)/)|"
    r"/web/\d{8,14}/(?:https?(?::|%3a)|www\.))",
    re.IGNORECASE,
)
_MIRROR_PATH_RE = re.compile(
    r"(?:/mirrors?/|-translat(?:e|er|or)/|/rfcs?/(?:rfc[-_]?\d+|\d+))",
    re.IGNORECASE,
)
_MIRROR_TEXT_RE = re.compile(
    r"\b(?:unofficial\s+mirror|mirror\s+of|republished\s+from|translated\s+from|reader\s+view)\b|日本語訳",
    re.IGNORECASE,
)
_EMBEDDED_OFFICIAL_RE = re.compile(
    r"(?:^|[-.])(?:www[-.])?(?:"
    + "|".join(re.escape(tok) for tok in _AUTHORITY_HOST_TOKENS)
    + r")(?:[-.]|$)",
    re.IGNORECASE,
)
_MANGLED_TLD_RE = re.compile(r"(?:^|[-.])www[-]|[--]{2,}|[-](?:org|gov|edu|int)(?:[-.]|$)", re.IGNORECASE)
_CLONE_NUMERIC_SUBDOMAIN_RE = re.compile(r"(?:^|[.-])(?:docs|api|help|wiki|guide|ref|manual)[-_]?\d{5,}[-_]?|(?:^|[.-])[a-z]+-\d{6,}-[a-z]+", re.IGNORECASE)
_REHOSTED_STD_PATH_RE = re.compile(r"(?:/mirrors?/|/rfc(?:s)?/rfc[-_]?\d+)", re.IGNORECASE)
_EMBEDDED_DOMAIN_SUFFIX_RE = re.compile(
    r"(?:^|[./-])(?:rfc-editor|ietf|nist|ecfr|supremecourt|federalregister|congress|w3|ieee|iso|mitre|cve)"
    r"[.-](?:org|gov|edu|int)(?:$|[./-])",
    re.IGNORECASE,
)
_WRAPPER_QUERY_KEYS = frozenset({"url", "u", "target", "dest", "destination", "redirect", "next", "src"})

AuthenticityKind = Literal[
    "canonical_primary",
    "secondary_legit",
    "mirror",
    "wrapper",
    "lookalike_suspicious",
    "shortener",
    "low_value",
]


@dataclass(slots=True)
class SourceAuthenticity:
    """Generic domain/path authenticity classification for a candidate URL."""

    kind: AuthenticityKind
    registrable_domain: str
    subdomain: str
    is_canonical_official: bool
    is_suspicious: bool
    trust_delta: float = 0.0
    reasons: list[str] = field(default_factory=list)


def _split_host(hostname: str) -> tuple[str, str, str]:
    """Return `(subdomain, registrable_domain, sld)` conservatively without external PSL deps."""
    host = (hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    labels = [lbl for lbl in host.split(".") if lbl]
    if len(labels) < 2:
        return "", host, host
    if len(labels) >= 3 and labels[-2] in _OFFICIAL_MULTI_SLD and len(labels[-1]) == 2:
        reg = ".".join(labels[-3:])
        sub = ".".join(labels[:-3])
        sld = labels[-3]
    else:
        reg = ".".join(labels[-2:])
        sub = ".".join(labels[:-2])
        sld = labels[-2]
    return sub, reg, sld


def analyze_source_authenticity(
    url: str,
    title: str = "",
    snippet: str = "",
) -> SourceAuthenticity:
    """Classify a URL generically into canonical primary, legit secondary, mirror, wrapper, lookalike, or shortener."""
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower().rstrip(".")
    raw_path = unquote(parsed.path or "/")
    path_lower = raw_path.lower()
    sub, reg, _ = _split_host(host)
    text = f"{title} {snippet}".strip()

    # 0. Reject URLs carrying embedded userinfo/credentials (`user@host`).
    if parsed.username is not None or parsed.password is not None:
        return SourceAuthenticity(
            kind="low_value",
            registrable_domain=reg,
            subdomain=sub,
            is_canonical_official=False,
            is_suspicious=True,
            trust_delta=-0.20,
            reasons=["URL contains embedded userinfo/credentials; prefer canonical source."],
        )

    # 1. URL shorteners cannot establish primary provenance on their own.
    if reg in _SHORTENER_DOMAINS or host in _SHORTENER_DOMAINS:
        return SourceAuthenticity(
            kind="shortener",
            registrable_domain=reg,
            subdomain=sub,
            is_canonical_official=False,
            is_suspicious=True,
            trust_delta=-0.18,
            reasons=["Shortened URL obscures canonical destination domain."],
        )

    # 1b. Generic low-value / login-gated social, video watch, homework paywall, or RSS feed URLs.
    if reg in _LOW_VALUE_SOCIAL_DOMAINS or host in _LOW_VALUE_SOCIAL_DOMAINS:
        return SourceAuthenticity(
            kind="low_value",
            registrable_domain=reg,
            subdomain=sub,
            is_canonical_official=False,
            is_suspicious=True,
            trust_delta=-0.20,
            reasons=["Login-gated social media post; insufficient standalone evidence."],
        )
    if reg in _LOW_VALUE_HOMEWORK_DOMAINS or host in _LOW_VALUE_HOMEWORK_DOMAINS:
        return SourceAuthenticity(
            kind="low_value",
            registrable_domain=reg,
            subdomain=sub,
            is_canonical_official=False,
            is_suspicious=True,
            trust_delta=-0.20,
            reasons=["Paywalled homework Q&A site; prefer primary sources."],
        )
    if (_VIDEO_WATCH_RE.search(host) and path_lower.startswith("/watch")) or host == "youtu.be":
        return SourceAuthenticity(
            kind="low_value",
            registrable_domain=reg,
            subdomain=sub,
            is_canonical_official=False,
            is_suspicious=True,
            trust_delta=-0.18,
            reasons=["Video watch page rarely provides extractable primary text."],
        )
    if _FEED_PATH_RE.search(path_lower):
        return SourceAuthenticity(
            kind="low_value",
            registrable_domain=reg,
            subdomain=sub,
            is_canonical_official=False,
            is_suspicious=True,
            trust_delta=-0.15,
            reasons=["Syndication RSS/XML feed rather than a focused article."],
        )

    # 1c. Archive snapshots, search-result pages, benchmark datasets, staging/draft hosts, and aggregators.
    if _ARCHIVE_SNAPSHOT_RE.search(f"{host}{path_lower}"):
        return SourceAuthenticity(
            kind="mirror",
            registrable_domain=reg,
            subdomain=sub,
            is_canonical_official=False,
            is_suspicious=True,
            trust_delta=-0.12,
            reasons=["Archived snapshot or stream copy; prefer live canonical source."],
        )
    if reg == "courtlistener.com" and "q=" in (parsed.query or "").lower():
        return SourceAuthenticity(
            kind="low_value",
            registrable_domain=reg,
            subdomain=sub,
            is_canonical_official=False,
            is_suspicious=True,
            trust_delta=-0.20,
            reasons=["Search-results page rather than a direct opinion document."],
        )
    if reg == "huggingface.co" and _DATASET_PATH_RE.search(path_lower):
        return SourceAuthenticity(
            kind="mirror",
            registrable_domain=reg,
            subdomain=sub,
            is_canonical_official=False,
            is_suspicious=False,
            trust_delta=-0.10,
            reasons=["Secondary benchmark dataset; prefer original filing or report."],
        )
    if _STAGING_HOST_RE.search(host) or _DRAFT_PATH_RE.search(path_lower):
        return SourceAuthenticity(
            kind="mirror",
            registrable_domain=reg,
            subdomain=sub,
            is_canonical_official=False,
            is_suspicious=True,
            trust_delta=-0.12,
            reasons=["Staging, preview, or draft documentation host."],
        )
    if reg in _MIRROR_AGGREGATOR_DOMAINS or host in _MIRROR_AGGREGATOR_DOMAINS:
        return SourceAuthenticity(
            kind="mirror",
            registrable_domain=reg,
            subdomain=sub,
            is_canonical_official=False,
            is_suspicious=False,
            trust_delta=-0.10,
            reasons=["Third-party mirror, summary, or aggregator; prefer canonical primary source."],
        )

    # 1d. Supreme Court docket filings and educational summaries are secondary to actual opinions.
    if (reg == "supremecourt.gov" and _SUPREME_DOCKET_PATH_RE.search(path_lower)) or (
        reg == "uscourts.gov" and _USCOURTS_EDU_PATH_RE.search(path_lower)
    ):
        return SourceAuthenticity(
            kind="secondary_legit",
            registrable_domain=reg,
            subdomain=sub,
            is_canonical_official=False,
            is_suspicious=False,
            trust_delta=-0.06,
            reasons=["Secondary docket filing or educational summary rather than the court's opinion."],
        )

    # 2. Exact canonical official host check (must be exact suffix, never embedded in another domain).
    is_exact_standards = bool(_STANDARDS_DOMAIN_RE.search(host))
    is_exact_gov = host.endswith(".gov") or host.endswith(".gov.uk") or ".gov." in reg
    is_exact_edu = host.endswith(".edu") or host.endswith(".ac.uk") or ".edu." in reg or ".ac." in reg
    is_exact_official_prefix = (
        host.startswith("docs.")
        or host.startswith("developers.")
        or host.startswith("developer.")
        or host.startswith("security.")
        or host.startswith("trust.")
        or host.startswith("legal.")
    )

    # Reject path-based proxy/reader wrappers on non-canonical hosts (even if wrapping an official URL).
    if not (is_exact_standards or is_exact_gov or is_exact_edu):
        if _WRAPPER_PATH_RE.search(path_lower) or _EMBEDDED_DOMAIN_SUFFIX_RE.search(path_lower):
            return SourceAuthenticity(
                kind="wrapper",
                registrable_domain=reg,
                subdomain=sub,
                is_canonical_official=False,
                is_suspicious=True,
                trust_delta=-0.18,
                reasons=["Path wraps or proxies another site instead of serving the canonical source."],
            )
        for key, value in parse_qsl(parsed.query or "", keep_blank_values=False):
            if key.lower() in _WRAPPER_QUERY_KEYS and (
                "http://" in value.lower() or "https://" in value.lower() or _EMBEDDED_DOMAIN_SUFFIX_RE.search(value)
            ):
                return SourceAuthenticity(
                    kind="wrapper",
                    registrable_domain=reg,
                    subdomain=sub,
                    is_canonical_official=False,
                    is_suspicious=True,
                    trust_delta=-0.18,
                    reasons=["Query parameter wraps an external destination URL."],
                )

        # 3. Deceptive lookalike / random-clone subdomain impersonation (unrelated registrable domain).
        if sub:
            norm_sub = re.sub(r"-+", "-", sub)
            mangled_official = (
                bool(_EMBEDDED_DOMAIN_SUFFIX_RE.search(sub))
                or bool(_EMBEDDED_DOMAIN_SUFFIX_RE.search(norm_sub))
                or (bool(_EMBEDDED_OFFICIAL_RE.search(norm_sub)) and bool(_MANGLED_TLD_RE.search(sub)))
                or bool(_CLONE_NUMERIC_SUBDOMAIN_RE.search(sub))
                or (".gov." in f".{sub}." or ".edu." in f".{sub}.")
            )
            if mangled_official:
                return SourceAuthenticity(
                    kind="lookalike_suspicious",
                    registrable_domain=reg,
                    subdomain=sub,
                    is_canonical_official=False,
                    is_suspicious=True,
                    trust_delta=-0.26,
                    reasons=["Subdomain appears to mimic an official domain on an unrelated host."],
                )

        # 4. Unofficial mirror/translation host (secondary below canonical originals, never blanket-blocked).
        sub_labels = [lbl for lbl in sub.split(".") if lbl] if sub else []
        claims_mirror_sub = any(lbl in _MIRROR_SUBDOMAIN_TOKENS for lbl in sub_labels)
        if claims_mirror_sub or _MIRROR_PATH_RE.search(path_lower) or _MIRROR_TEXT_RE.search(text):
            return SourceAuthenticity(
                kind="mirror",
                registrable_domain=reg,
                subdomain=sub,
                is_canonical_official=False,
                is_suspicious=False,
                trust_delta=-0.08,
                reasons=["Appears to be an unofficial mirror, translation, or reader copy."],
            )

    # Even on legitimate academic/gov repositories, an explicit rehosted standards/mirror path
    # is a secondary mirror copy relative to the canonical standards issuer.
    if not is_exact_standards and (is_exact_edu or is_exact_gov) and _REHOSTED_STD_PATH_RE.search(path_lower):
        return SourceAuthenticity(
            kind="mirror",
            registrable_domain=reg,
            subdomain=sub,
            is_canonical_official=False,
            is_suspicious=False,
            trust_delta=-0.08,
            reasons=["Rehosted copy of a standard on a secondary repository."],
        )

    if is_exact_standards or is_exact_gov or is_exact_edu or is_exact_official_prefix:
        return SourceAuthenticity(
            kind="canonical_primary",
            registrable_domain=reg,
            subdomain=sub,
            is_canonical_official=True,
            is_suspicious=False,
            trust_delta=0.0,
            reasons=[],
        )

    return SourceAuthenticity(
        kind="secondary_legit",
        registrable_domain=reg,
        subdomain=sub,
        is_canonical_official=False,
        is_suspicious=False,
        trust_delta=0.0,
        reasons=[],
    )
_BUZZWORD_ONLY_RE = re.compile(r"\b(benchmark|measured|methodology|performance)\b", re.IGNORECASE)
_LOW_TRUST_TEXT_RE = re.compile(
    r"\b(affiliate|sponsored\s+post|paid\s+partnership|top\s+\d+\s+best|best\s+\w+\s+to\s+buy|"
    r"buy\s+now|promo\s+code|coupon|discount\s+code|miracle|guaranteed\s+results|"
    r"you\s+won'?t\s+believe|click\s+here|compared\s+by\s+experts|alternatives\s+to|"
    r"pros\s+and\s+cons|ultimate\s+guide|which\s+is\s+better|"
    r"best\s+[a-z0-9\s]{1,25}\s+in\s+20\d{2})\b",
    re.IGNORECASE,
)
_LOW_TRUST_PATH_RE = re.compile(r"/(sponsored|promo|deals?|coupons?|affiliate|advertorial)/", re.IGNORECASE)
_DOCS_PATH_RE = re.compile(
    r"/(docs?|documentation|reference|spec|api|security|legal|statutes?|opinions?|"
    r"papers?|research|pricing|limits|recalls?|notices?|advisories?)/",
    re.IGNORECASE,
)
_AUTHOR_OR_ORG_RE = re.compile(r"\b(by\s+[A-Z][a-z]+\s+[A-Z][a-z]+|published\s+by|author\s*:|department\s+of|university\s+of|institute)\b")


@dataclass(slots=True)
class TrustAssessment:
    """Normalized trust score (`0.0` to `1.0`) with explainable reasons."""

    score: float
    confidence: str  # "low" | "medium" | "high"
    reasons: list[str] = field(default_factory=list)


class TrustScorer:
    """Evaluate source credibility without blindly trusting or distrusting any TLD."""

    def __init__(self, base_score: float = 0.50) -> None:
        self.base_score = base_score

    def score(
        self,
        *,
        url: str,
        title: str = "",
        snippet: str = "",
        published_date: str | None = None,
    ) -> TrustAssessment:
        parsed = urlparse(url)
        domain = (parsed.hostname or "").lower().rstrip(".")
        path = parsed.path or "/"
        text = f"{title} {snippet}".strip()
        auth = analyze_source_authenticity(url, title=title, snippet=snippet)

        score = self.base_score
        reasons: list[str] = []
        signals = 0

        # Domain/path signals (conservative — never jumps to 1.0 from TLD alone).
        if parsed.scheme == "https":
            score += 0.03
        else:
            score -= 0.06
            reasons.append("Served over unencrypted HTTP.")
            signals += 1

        if auth.kind in {"lookalike_suspicious", "wrapper", "shortener", "mirror", "low_value"}:
            score += auth.trust_delta
            reasons.extend(auth.reasons)
            signals += 1
        elif _STANDARDS_DOMAIN_RE.search(domain):
            score += 0.16
            reasons.append("Recognized standards or regulatory repository signal.")
            signals += 1
        elif domain.endswith(".gov") or domain.endswith(".gov.uk") or ".gov." in domain:
            score += 0.16
            reasons.append("Government domain signal (still requires content verification).")
            signals += 1
        elif domain.endswith(".edu") or domain.endswith(".ac.uk") or ".edu." in domain:
            score += 0.14
            reasons.append("Academic/educational domain signal.")
            signals += 1
        elif domain.startswith("docs.") or domain.startswith("developers.") or domain.startswith("developer."):
            score += 0.14
            reasons.append("Appears to be official technical documentation subdomain.")
            signals += 1
        elif domain.startswith("security.") or domain.startswith("trust.") or domain.startswith("legal."):
            score += 0.12
            reasons.append("Dedicated security/trust/legal subdomain.")
            signals += 1
        elif domain.endswith(".org"):
            score += 0.03
            reasons.append("Organization domain (.org); verify content directly.")

        if auth.kind not in {"lookalike_suspicious", "wrapper", "shortener", "low_value"} and _DOCS_PATH_RE.search(path):
            score += 0.07
            reasons.append("URL path indicates documentation, specification, legal, or research content.")
            signals += 1

        if _LOW_TRUST_PATH_RE.search(path):
            score -= 0.20
            reasons.append("URL path indicates promotional, affiliate, or sponsored content.")
            signals += 1

        if _FORUM_UGC_RE.search(path):
            score -= 0.04
            reasons.append("User-generated discussion or forum path; corroborate with primary sources.")
            signals += 1

        if _SECONDARY_SUMMARY_RE.search(text):
            score -= 0.14
            reasons.append("Appears to be a secondary summary, headnote, or syndicated/republished copy.")
            signals += 1

        # Evidence and quality signals: reward real measured data more than bare buzzwords.
        measured_hits = _MEASURED_DATA_RE.findall(text)
        evidence_hits = _PRIMARY_EVIDENCE_RE.findall(text)
        if measured_hits:
            boost = min(0.22, 0.08 * len({h.lower() for h in measured_hits}))
            score += boost
            reasons.append("Contains concrete measured metrics or test results.")
            signals += 1
        if evidence_hits:
            boost = min(0.18, 0.06 * len({h.lower() for h in evidence_hits}))
            score += boost
            reasons.append("Contains primary-source or authoritative evidence indicators.")
            signals += 1
        elif not measured_hits and _BUZZWORD_ONLY_RE.search(text):
            score += 0.02

        if _AUTHOR_OR_ORG_RE.search(text):
            score += 0.05
            reasons.append("Identifies an author or publishing organization.")
            signals += 1

        if published_date:
            score += 0.04
            reasons.append(f"Provides publication date ({published_date}).")
            signals += 1

        low_hits = _LOW_TRUST_TEXT_RE.findall(text)
        if low_hits:
            penalty = min(0.28, 0.10 * len({h.lower() for h in low_hits}))
            score -= penalty
            reasons.append("Contains promotional, affiliate, or listicle language.")
            signals += 1

        if len(snippet.strip()) < 25 and not evidence_hits and not measured_hits:
            score -= 0.04
            reasons.append("Limited snippet evidence available to verify source authority.")

        clamped = round(max(0.05, min(0.95, score)), 4)
        confidence = "high" if signals >= 3 else "medium" if signals >= 1 else "low"
        if not reasons:
            reasons.append("Insufficient credibility signals; assigned neutral baseline trust.")

        return TrustAssessment(score=clamped, confidence=confidence, reasons=reasons)
