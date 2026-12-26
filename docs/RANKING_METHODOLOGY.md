# Ranking Methodology (`POST /find`)

Implemented in `app/core/ranking_engine.py`, `app/core/trust_scorer.py`, `app/core/freshness_checker.py`, and `app/core/spam_detector.py`.

## 1. Combined Scoring Formula

For each candidate document (scored on title weighted 2x, snippet, and optional page body text):

```text
final_score =
    w_relevance * bm25_norm
  + w_role      * role_score
  + w_trust     * trust_score
  + w_freshness * freshness_score
  + w_quality   * quality_score
  + w_phrase    * phrase_score
  - w_spam      * spam_score
```

### Default Weights (configurable via `.env`)

| Component | Env Variable | Default | Scale |
| --- | --- | --- | --- |
| BM25 relevance | `RANK_WEIGHT_RELEVANCE` | `0.35` | `[0.0, 1.0]` |
| Role relevance | `RANK_WEIGHT_ROLE` | `0.28` | `[0.0, 1.0]` |
| Trust & authority | `RANK_WEIGHT_TRUST` | `0.18` | `[0.05, 0.95]` |
| Freshness | `RANK_WEIGHT_FRESHNESS` | `0.09` | `[0.0, 1.0]` |
| Content quality | `RANK_WEIGHT_QUALITY` | `0.05` | `[0.0, 1.0]` |
| Phrase / entity match | `RANK_WEIGHT_PHRASE` | `0.05` | `[0.0, 1.0]` |
| Spam penalty | `RANK_WEIGHT_SPAM_PENALTY` | `0.35` | subtracted `[0.0, 1.0]` |

## 2. Component Details & Normalization

### BM25 Lexical Relevance
- Pure-Python Okapi BM25 (`k1=1.5`, `b=0.75`) with smoothed Robertson–Lucene IDF:
  `idf = log(1 + (N - df + 0.5) / (df + 0.5))`.
- Normalized by dividing by the maximum candidate score (`0.0` if max is `0.0`).
- **Role-active sublinear damping:** When role expansion is active, `bm25_norm = sqrt(raw / max_raw)` so documents matching the core subject aren't crushed to near-zero by a single rare modifier term (e.g., `"paid"` or `"plan"`) when comparing role-specific subpages.

### Role Relevance
- Computed from expanded role terms (`SmartQueryProcessor`) as `0.5 * role_term_coverage + 0.5 * role_bm25_norm`.
- **Gated on base query overlap:** Only applied when `raw_bm25 > 0.0` so an unrelated document cannot climb the rankings merely by containing role words.

### Trust & Authority (`TrustScorer`)
- Neutral baseline `0.50`, clamped to `[0.05, 0.95]`.
- Modest boosts for HTTPS, government/academic/docs/security/legal domain & path cues, empirical/primary-source indicators (benchmarks, statutes, RFCs, DOIs, measured units), named authors/orgs, and explicit dates.
- Does **not** blindly trust `.gov`/`.edu`/`.org` (no automatic `1.0`) and does **not** penalize legitimate commercial domains.
- Penalties for HTTP, affiliate/sponsored paths, and promotional/listicle prose.
- Reports `confidence` (`low`, `medium`, `high`) based on substantive signal count; `.org` alone does not elevate confidence above `low`.

### Freshness (`DefaultFreshnessChecker`)
- Parses `YYYY-MM-DD`, prose dates (`15 December 2026`, `Dec 15, 2026`), and HTTP `Last-Modified` (RFC 2822).
- Never substitutes retrieval time for a missing publication date.
- When `max_age_days` is provided: documents inside the window score `[0.75, 1.0]`; older documents score `[0.05, 0.35]` and emit an `outdated` warning.
- Historical queries do not penalize age.
- `Last-Modified` crawl headers on text mentioning amendment/suspension cues are capped at `0.55` to avoid treating superseded legal text as current.

### Spam & Low-Quality Penalty (`SpamDetector`)
- Lightweight heuristics: keyword stuffing (`top_token / total >= 0.22`), repetitive 3-grams, clickbait titles, affiliate wording, thin snippets, suspicious affiliate/redirect query params, and substantive title/snippet mismatch (4-char stem check).
- Clean commercial pages with normal pricing descriptions score `0.0`.

## 3. Determinism & Explanations

- Tie-breaking key: `(-final_score, -trust_score, canonical_url)`.
- Every `why` string (`<= 300 chars`) states only signals backed by the available data (explicitly says `"title and snippet"` when full page body was not fetched).

## 4. Known Limitations

- Lexical BM25 does not yet capture deep semantic synonyms beyond the role taxonomy.
- Candidate ranking runs on search metadata/snippets unless `body_text` is provided by a future `/inspect` integration.
- Trust/spam rules are explainable heuristics, not trained classifiers.
