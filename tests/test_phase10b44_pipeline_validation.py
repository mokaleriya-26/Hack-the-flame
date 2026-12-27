"""Phase 10B.44 isolated diagnostic tests for the 5 representative validation scenarios."""

from __future__ import annotations

import io
import logging
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.core.content_extractor import StructuredContentExtractor
from app.core.query_planner import LightweightQueryPlanner
from app.core.query_processor import SmartQueryProcessor
from app.core.webpage_fetcher import FetchedPage
from app.main import create_app


def test_trace_logging_captures_request_id_header(tmp_path: Path) -> None:
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    trace_logger = logging.getLogger("flame.trace")
    trace_logger.addHandler(handler)
    try:
        settings = Settings(
            cache_db_path=tmp_path / "trace_val.db",
            data_dir=tmp_path,
            enable_evidence_tracing=True,
            search_provider="none",
        )
        app = create_app(settings)
        with TestClient(app) as client:
            r = client.post(
                "/find",
                headers={"X-Request-ID": "val10b44req1"},
                json={"contract": "agent-search/1", "query": "test", "role": None, "freshness": None},
            )
            assert r.status_code == 501
            assert r.headers.get("X-Request-ID") == "val10b44req1"
    finally:
        trace_logger.removeHandler(handler)


def test_diagnostic_a2_legal_holding_and_a5_go_release_candidates() -> None:
    html = """<!doctype html><html><body>
    <h1>Brown v. Board of Education, 347 U.S. 483 (1954)</h1>
    <h2>Opinion of the Court</h2>
    <p>We conclude that in the field of public education the doctrine of "separate but equal" has no place. Separate educational facilities are inherently unequal.</p>
    <h2>Background</h2>
    <p>Minors of the Negro race sought the aid of the courts in obtaining admission to the public schools.</p>
    </body></html>"""
    page = FetchedPage(
        url="https://law.cornell.edu/supremecourt/text/347/483",
        final_url="https://law.cornell.edu/supremecourt/text/347/483",
        status_code=200,
        content_type="text/html",
        body=html.encode("utf-8"),
    )
    ext = StructuredContentExtractor()
    slices, _, _ = ext.extract_all(page)
    outline = ext.rank_slices(
        slices,
        "Does Brown v. Board of Education hold that separate educational facilities are inherently unequal?",
        compact=True,
    )
    assert "opinion-of-the-court" in outline[0].slice_id

    go_html = """<!doctype html><html><body>
    <h1>Release History - The Go Programming Language</h1>
    <h2>go1.26.0 (released 2026-02-11)</h2><p>First stable release of Go 1.26.</p>
    <h2>go1.25.0 (released 2025-08-12)</h2><p>First stable release of Go 1.25.</p>
    </body></html>"""
    go_page = FetchedPage(
        url="https://go.dev/doc/devel/release",
        final_url="https://go.dev/doc/devel/release",
        status_code=200,
        content_type="text/html",
        body=go_html.encode("utf-8"),
    )
    go_slices, _, _ = ext.extract_all(go_page)
    go_outline = ext.rank_slices(
        go_slices,
        "First stable releases of the two newest Go feature series",
        compact=True,
    )
    titles = " ".join(s.title for s in go_outline[:2])
    assert "go1.26.0" in titles and "go1.25.0" in titles


def test_diagnostic_multihop_and_role_query_expansion() -> None:
    qp = SmartQueryProcessor()
    planner = LightweightQueryPlanner(max_subqueries=2)
    plan = planner.plan(qp.process("Harvard's age when BC's longest river namesake was born"))
    assert plan.is_multi_hop and len(plan.subqueries) == 2

    roles = [
        qp.process("What is a mobile kitchen", role="disaster_relief_coordinator"),
        qp.process("What is a mobile kitchen", role="festival_planner"),
        qp.process("What is a mobile kitchen", role="local_official"),
    ]
    assert len({tuple(r.expanded_terms) for r in roles}) == 3
