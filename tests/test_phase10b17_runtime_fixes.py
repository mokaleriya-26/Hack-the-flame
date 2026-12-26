"""Phase 10B.17 regression tests: SEC EDGAR `.txt` SGML extraction & Playwright skip guards."""

from __future__ import annotations

import asyncio

import httpx

from app.core.content_extractor import StructuredContentExtractor
from app.core.webpage_fetcher import FetchedPage, SafeWebpageFetcher
from app.utils.safe_http import SafeHttpClient


def test_edgar_txt_sgml_extracts_embedded_primary_html_tables() -> None:
    """SEC EDGAR full-submission `.txt` bundles extract structured financial tables instead of raw SGML."""
    sgml = """<SEC-DOCUMENT>0000320193-23-000106.txt : 20231103
<SEC-HEADER>0000320193-23-000106.hdr.sgml : 20231103
<ACCEPTANCE-DATETIME>20231102180827
</SEC-HEADER>
<DOCUMENT>
<TYPE>10-K
<SEQUENCE>1
<FILENAME>aapl-20230930.htm
<TEXT>
<html>
  <head><title>Apple Inc. 10-K</title></head>
  <body>
    <h2>Consolidated Statements of Operations</h2>
    <table>
      <tr><th>Line Item</th><th>2023</th><th>2022</th></tr>
      <tr><td>Total net sales</td><td>$383,285</td><td>$394,328</td></tr>
      <tr><td>Net income</td><td>$96,995</td><td>$99,803</td></tr>
    </table>
  </body>
</html>
</TEXT>
</DOCUMENT>
</SEC-DOCUMENT>
"""
    page = FetchedPage(
        url="https://www.sec.gov/Archives/edgar/data/320193/0000320193-23-000106.txt",
        final_url="https://www.sec.gov/Archives/edgar/data/320193/0000320193-23-000106.txt",
        status_code=200,
        content_type="text/plain; charset=utf-8",
        body=sgml.encode("utf-8"),
    )
    ext = StructuredContentExtractor()
    slices, _, meta = ext.extract_all(page)
    tables = [s for s in slices if s.kind == "table"]
    assert len(tables) == 1
    assert "383,285" in tables[0].content
    assert "96,995" in tables[0].content
    assert "<SEC-HEADER>" not in tables[0].content
    assert meta.title == "Apple Inc. 10-K"


def test_fetcher_skips_playwright_for_credentialed_and_viewcontent_cgi_urls() -> None:
    """Playwright fallback is skipped for URLs with embedded userinfo or `viewcontent.cgi` download paths."""
    calls: list[str] = []

    class _CountingBrowser:
        async def render(self, url, account=None, timeout_seconds=None, extra_cookie_header=None):  # type: ignore[no-untyped-def]
            calls.append(url)
            raise AssertionError("Playwright should not have been called")

        async def close(self) -> None:
            return None

    shell_html = '<html><body><div id="root"></div><script src="/app.js"></script></body></html>'

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=shell_html, headers={"content-type": "text/html"})

    http = SafeHttpClient(transport=httpx.MockTransport(handler), resolve_dns=False, allow_private=True)
    fetcher = SafeWebpageFetcher(http, browser_manager=_CountingBrowser())  # type: ignore[arg-type]

    async def _run() -> None:
        await fetcher.fetch("https://user@medium.com/some-article")
        await fetcher.fetch("https://dsc.duq.edu/cgi/viewcontent.cgi?article=2092&context=dlr")

    asyncio.run(_run())
    assert calls == []
