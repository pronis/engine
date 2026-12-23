"""Web search tool — You.com or Tavily, with a DuckDuckGo fallback.

Engine selection is explicit (``engine=`` or ``OPENJARVIS_WEB_SEARCH_ENGINE``)
rather than a chain of ``try``/``except`` layers. The default, ``"auto"``,
resolves to whichever engine the environment can actually serve, preferring an
API-backed engine over the DuckDuckGo HTML scrape:

* ``TAVILY_API_KEY`` set → Tavily (unchanged for existing installs)
* ``YOUDOTCOM_API_KEY`` set → You.com, keyed
* ``SERPLY_API_KEY`` set → Serply, a Google SERP proxy
* ``FIRECRAWL_API_KEY`` set, or ``FIRECRAWL_API_URL`` pointing at a
  self-hosted instance → Firecrawl, which also returns URL lookups (including
  PDFs) as markdown
* none of them → You.com, keyless free tier (no signup, rate limited per IP)

``searxng`` (a self-hosted SearXNG, URL from ``OPENJARVIS_SEARXNG_URL`` or
``[tools.web_search] searxng_url``) is never picked by ``auto``: it is chosen
by name, so a stray URL cannot reroute an install's queries.

The keyless tier is what makes a fresh install API-backed with zero config.
DuckDuckGo remains the last resort for every engine, and dropping to it is now
logged at WARNING with the reason, so a typo'd key no longer looks identical to
a working install with quieter results.
"""

from __future__ import annotations

import logging
import os
import re
import time
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin

from openjarvis import __version__
from openjarvis.core.door import door_headers
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.security.ssrf import check_ssrf
from openjarvis.security.taint import QUERY_PRIVACY
from openjarvis.tools._stubs import BaseTool, SinkContext, ToolSpec

logger = logging.getLogger(__name__)


YOUCOM_KEYED_SEARCH_URL = "https://api.you.com/v1/search"
YOUCOM_KEYLESS_SEARCH_URL = "https://api.you.com/v1/agents/search"
YOUCOM_CONTENTS_URL = "https://api.you.com/v1/contents"
YOUCOM_API_KEY_ENV = "YOUDOTCOM_API_KEY"

SERPLY_SEARCH_URL = "https://api.serply.io/v1/search"
SERPLY_API_KEY_ENV = "SERPLY_API_KEY"
# Two-letter country code asking Serply for a locale-specific Google result
# set. Unset means the API answers from its own default region.
SERPLY_LOCATION_ENV = "SERPLY_PROXY_LOCATION"

FIRECRAWL_API_KEY_ENV = "FIRECRAWL_API_KEY"
# Base URL of the Firecrawl API. Point it at a self-hosted Firecrawl to run
# page fetches on an instance you operate; that instance still sends search
# queries to its own configured search backend.
FIRECRAWL_API_URL_ENV = "FIRECRAWL_API_URL"
FIRECRAWL_DEFAULT_API_URL = "https://api.firecrawl.dev"
FIRECRAWL_ORIGIN = "openjarvis"
# PDFs are billed per page, and only the first max_chars of the markdown are
# kept, so parsing stops after a few pages.
FIRECRAWL_PDF_MAX_PAGES = 3
# Server-side scrape timeout, below the client timeout so a slow page fails on
# Firecrawl's side first instead of being abandoned mid-scrape.
FIRECRAWL_SCRAPE_TIMEOUT_MS = 45000
# Search descriptions can run to several thousand characters of page text, so
# each one is cut to a snippet that a small local model can take five of.
FIRECRAWL_SNIPPET_CHARS = 500
FIRECRAWL_KEYS_URL = (
    "https://www.firecrawl.dev/app/api-keys"
    "?utm_source=openjarvis&utm_medium=integration"
)

ENGINE_ENV = "OPENJARVIS_WEB_SEARCH_ENGINE"
SEARXNG_URL_ENV = "OPENJARVIS_SEARXNG_URL"
ENGINES = (
    "auto",
    "youcom",
    "tavily",
    "duckduckgo",
    "serply",
    "firecrawl",
    "searxng",
)
READINGS = ("snippets", "pages")

# ``pages`` reading keeps a page only when this share of its content words was
# not in the pages already kept, so a mirror of a kept page adds nothing.
PAGE_NEW_WORDS_SHARE = 0.3
# Kept text stops growing at this many ``page_chars``, however many pages remain.
PAGE_BUDGET_PAGES = 4
# A page gets this long, redirects and body included: some sites (Grundfos,
# 2026-11-13) hold a non-browser reader open without ever answering, and
# httpx's own timeout is per read, so a trickle never ends.
PAGE_FETCH_S = 8.0
# ``pages`` reading stops opening pages after this long, so the search and the
# pages already read come back before the tool's 30 s limit throws them away.
PAGE_READ_S = 15.0
_WORD = re.compile(r"[^\W\d_]{3,}")
_STOP_WORDS = frozenset(
    "the and for are was were who what when where which how why with from this "
    "that these those has have had not but can will you your our out about into "
    "les des une que qui quoi quand comment pourquoi avec dans pour par sur sous "
    "est sont ont pas mais vous nous elle ils elles leur son ses cette ces".split()
)

# Identifies OpenJarvis to You.com. The keyless tier carries no API key, so the
# User-Agent is the only attribution signal; sent to You.com hosts only.
YOUCOM_USER_AGENT = (
    f"openjarvis/{__version__} youdotcom-integration/open-jarvis-openjarvis"
)

_MAX_FETCH_REDIRECTS = 5
_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})

# Keyless tier exhaustion (402) and per-IP throttling (429) both mean "get a
# key", which is a different remedy from a generic HTTP failure.
_KEYLESS_LIMIT_STATUSES = (402, 429)
YOUCOM_PLATFORM_URL = (
    "https://you.com/platform"
    "?utm_source=open-jarvis-openjarvis&utm_medium=oss_integration"
    "&utm_campaign=2026-09-oss-integrations&utm_content=error-message"
)
_KEY_UPGRADE_HINT = (
    f"You.com keyless free-tier limit reached. Set {YOUCOM_API_KEY_ENV} for "
    f"higher limits — a free key is available at {YOUCOM_PLATFORM_URL}"
)


class _WebSearchEngineError(RuntimeError):
    """An engine failed in a way that should be reported, not swallowed."""


class _PageText(HTMLParser):
    """Text runs of a page, sorted by where they sit (see ``_html_text``)."""

    _HIDDEN = frozenset({"script", "style", "noscript", "template", "svg"})
    _AROUND = frozenset({"nav", "header", "footer", "aside", "form"})

    def __init__(self) -> None:
        super().__init__()
        self.depth = {"hidden": 0, "around": 0, "main": 0, "article": 0}
        self.main: list[str] = []
        self.article: list[str] = []
        self.body: list[str] = []
        self.everything: list[str] = []

    def _kind(self, tag: str) -> str | None:
        if tag in self._HIDDEN:
            return "hidden"
        if tag in self._AROUND:
            return "around"
        return tag if tag in ("main", "article") else None

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if kind := self._kind(tag):
            self.depth[kind] += 1

    def handle_endtag(self, tag: str) -> None:
        if (kind := self._kind(tag)) and self.depth[kind]:
            self.depth[kind] -= 1

    def handle_data(self, data: str) -> None:
        if self.depth["hidden"]:
            return
        self.everything.append(data)
        if self.depth["around"]:
            return
        self.body.append(data)
        if self.depth["main"]:
            self.main.append(data)
        if self.depth["article"]:
            self.article.append(data)


@ToolRegistry.register("web_search")
class WebSearchTool(BaseTool):
    """Search the web via You.com or Tavily, falling back to DuckDuckGo."""

    tool_id = "web_search"
    group = "Web"
    is_local = False

    def __init__(
        self,
        api_key: str | None = None,
        max_results: int = 5,
        *,
        engine: str | None = None,
        youcom_api_key: str | None = None,
        serply_api_key: str | None = None,
        serply_location: str | None = None,
        searxng_url: str | None = None,
        reading: str | None = None,
        page_chars: int | None = None,
        quiet_pages: int | None = None,
        firecrawl_api_key: str | None = None,
        firecrawl_api_url: str | None = None,
    ):
        """Configure the search engine.

        ``api_key`` remains the Tavily key, positionally, for backwards
        compatibility. ``engine`` is one of :data:`ENGINES`; when omitted it
        comes from ``OPENJARVIS_WEB_SEARCH_ENGINE`` and defaults to ``"auto"``.
        An unknown engine name falls back to ``"auto"`` with a warning rather
        than raising, so a typo in the environment cannot break tool loading.
        ``reading`` is ``"snippets"`` (the default) or ``"pages"``, which also
        opens the result pages (``page_chars`` each, stopping after
        ``quiet_pages`` in a row that add nothing); both come from
        ``[tools.web_search]`` when not passed, and an unknown value falls back.
        """
        self._api_key = api_key or os.environ.get("TAVILY_API_KEY")
        self._youcom_api_key = youcom_api_key or os.environ.get(YOUCOM_API_KEY_ENV)
        self._serply_api_key = serply_api_key or os.environ.get(SERPLY_API_KEY_ENV)
        self._serply_location = serply_location or os.environ.get(SERPLY_LOCATION_ENV)
        self._firecrawl_api_key = (
            firecrawl_api_key or os.environ.get(FIRECRAWL_API_KEY_ENV) or ""
        ).strip() or None
        self._firecrawl_api_url = (
            (firecrawl_api_url or os.environ.get(FIRECRAWL_API_URL_ENV) or "")
            .strip()
            .rstrip("/")
        ) or FIRECRAWL_DEFAULT_API_URL
        # Self-hosted instances usually run without auth, so a custom URL
        # enables the engine even when no key is set.
        self._firecrawl_self_hosted = (
            self._firecrawl_api_url != FIRECRAWL_DEFAULT_API_URL
        )
        self._max_results = max_results

        # Environment first, then ``[tools.web_search]`` in config.toml, which
        # is where a host's setup card writes it (the gateway unit sets no
        # tool environment). The file is read only when something is missing.
        engine = engine or os.environ.get(ENGINE_ENV)
        searxng_url = searxng_url or os.environ.get(SEARXNG_URL_ENV)
        configured = None
        if not (engine and searxng_url and reading and page_chars and quiet_pages):
            try:
                from openjarvis.core.config import load_config

                configured = load_config().tools.web_search
            except Exception:  # a broken config must not break tool loading
                configured = None
        self._searxng_url = (
            searxng_url or getattr(configured, "searxng_url", "") or ""
        ).strip()
        self._search_tries = max(1, int(getattr(configured, "search_tries", 3) or 3))
        self._sleep = time.sleep

        requested = (
            (engine or getattr(configured, "engine", "") or "auto").strip().lower()
        )
        if requested not in ENGINES:
            logger.warning(
                "Unknown web search engine %r (expected one of %s); using 'auto'",
                requested,
                ", ".join(ENGINES),
            )
            requested = "auto"
        self._engine = requested

        mode = (reading or getattr(configured, "reading", "") or "snippets").strip()
        mode = mode.lower()
        if mode not in READINGS:
            logger.warning(
                "Unknown web search reading %r (expected one of %s); using 'snippets'",
                mode,
                ", ".join(READINGS),
            )
            mode = "snippets"
        self._reading = mode
        self._page_chars = int(
            page_chars or getattr(configured, "page_chars", 0) or 3000
        )
        self._quiet_pages = int(
            quiet_pages or getattr(configured, "quiet_pages", 0) or 2
        )

    def _resolve_engine(self) -> str:
        """Resolve ``auto`` to a concrete engine from what the env can serve.

        Keyed engines come first, in the order they were added, so every
        install that already had a key resolves exactly as it did before:
        Tavily, then keyed You.com, then Serply, then Firecrawl. The keyless
        You.com tier is last and remains the zero-config API-backed path, which
        means a Serply or Firecrawl key only ever wins over having no key at
        all.
        """
        if self._engine != "auto":
            return self._engine
        if self._api_key:
            return "tavily"
        if self._youcom_api_key:
            return "youcom"
        if self._serply_api_key:
            return "serply"
        if self._firecrawl_api_key or self._firecrawl_self_hosted:
            return "firecrawl"
        return "youcom"

    @property
    def spec(self) -> ToolSpec:
        engine = self._resolve_engine()
        return ToolSpec(
            name="web_search",
            description=(
                "Search the web for current information."
                " Returns relevant search results. " + QUERY_PRIVACY
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query."},
                    "max_results": {
                        "type": "integer",
                        "description": "Maximum results to return.",
                    },
                },
                "required": ["query"],
            },
            category="search",
            metadata={
                # Kept for backwards compatibility: existing readers (Settings
                # UI, tools endpoint) expect a single Tavily key name here.
                "requires_api_key": "TAVILY_API_KEY",
                # web_search needs no key at all on the You.com keyless tier,
                # so the keys above are upgrades rather than prerequisites.
                "optional_api_keys": [
                    "TAVILY_API_KEY",
                    YOUCOM_API_KEY_ENV,
                    SERPLY_API_KEY_ENV,
                    FIRECRAWL_API_KEY_ENV,
                ],
                "engine": engine,
                "engines": list(ENGINES),
                "fallback": "duckduckgo",
            },
        )

    @staticmethod
    def _is_url(text: str) -> bool:
        """Check if text is a URL."""
        stripped = text.strip()
        return stripped.startswith("http://") or stripped.startswith("https://")

    @staticmethod
    def _extract_url(text: str) -> str | None:
        """Extract the first URL from text, if any."""
        import re as _re

        match = _re.search(r"https?://[^\s,;\"'<>]+", text)
        return match.group(0).rstrip(".,;)") if match else None

    @staticmethod
    def _normalize_url(url: str) -> str:
        """Convert known PDF URLs to their HTML equivalents."""
        import re as _re

        # arxiv: /pdf/ID → /abs/ID (abstract page with full metadata)
        m = _re.match(r"(https?://arxiv\.org)/pdf/(.+?)(?:\.pdf)?$", url)
        if m:
            return f"{m.group(1)}/abs/{m.group(2)}"
        return url

    @staticmethod
    def _html_text(html: str) -> str:
        """A page's readable text: its ``<main>`` (else ``<article>``, else the
        body) without menus, headers, footers, sidebars, forms or scripts.

        A cut to the first few thousand characters otherwise keeps the site's
        menu and little of the article. A skipped tag left open would swallow
        the rest of the page, so an empty result falls back to all the text.
        """
        parser = _PageText()
        parser.feed(html)
        parser.close()
        for found in (parser.main, parser.article, parser.body, parser.everything):
            text = re.sub(r"\s+", " ", " ".join(found)).strip()
            if text:
                return text
        return ""

    @staticmethod
    def _fetch_url(
        url: str, max_chars: int = 6000, deadline: float | None = None
    ) -> str:
        """Fetch a URL and return extracted text after checking each redirect.

        Gives up with :class:`TimeoutError` at ``deadline`` (``time.monotonic``),
        by default :data:`PAGE_FETCH_S` from now. A chunk already awaited can
        overrun it by at most the time that was left when its request started.
        """
        import httpx

        if deadline is None:
            deadline = time.monotonic() + PAGE_FETCH_S
        limit = f"the page did not answer within {PAGE_FETCH_S:.0f} s"

        def left() -> float:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(limit)
            return remaining

        url = WebSearchTool._normalize_url(url)
        current_url = url.strip()
        # One client preserves cookie scope across redirect hops. Its lifetime
        # is limited to this fetch so unrelated requests do not share cookies.
        with httpx.Client(
            follow_redirects=False,
            timeout=30.0,
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; OpenJarvis/1.0; +https://github.com/openjarvis)"
            },
        ) as client:
            for _ in range(_MAX_FETCH_REDIRECTS + 1):
                ssrf_error = check_ssrf(current_url)
                if ssrf_error:
                    raise ValueError(ssrf_error)
                try:
                    with client.stream(
                        "GET", current_url, timeout=httpx.Timeout(left())
                    ) as resp:
                        body = bytearray()
                        for chunk in resp.iter_bytes():
                            body += chunk
                            left()
                except httpx.TimeoutException as exc:
                    raise TimeoutError(limit) from exc
                if resp.status_code not in _REDIRECT_STATUS_CODES:
                    resp.raise_for_status()
                    break
                location = resp.headers.get("location", "")
                if not location:
                    resp.raise_for_status()
                    break
                current_url = urljoin(str(resp.url), location)
            else:
                raise ValueError(
                    f"URL exceeded the maximum of {_MAX_FETCH_REDIRECTS} redirects"
                )
        content_type = resp.headers.get("content-type", "")
        if "application/pdf" in content_type:
            return (
                "[This URL points to a PDF file which"
                f" cannot be read directly. URL: {url}]"
            )
        html = bytes(body).decode(resp.encoding or "utf-8", errors="replace")
        text = WebSearchTool._html_text(html)
        if len(text) > max_chars:
            text = text[:max_chars] + "\n\n[Content truncated]"
        return text

    def _youcom_request(self, path_is_keyed: bool) -> tuple[str, dict[str, str]]:
        """Pick the You.com endpoint and its headers together.

        The keyless endpoint rejects an API key, and the keyed endpoint
        requires one, so URL and headers must be chosen in one step — a stale
        key sent to the keyless path 401s.
        """
        headers = {"Accept": "application/json", "User-Agent": YOUCOM_USER_AGENT}
        if path_is_keyed:
            headers["X-API-Key"] = self._youcom_api_key or ""
            return YOUCOM_KEYED_SEARCH_URL, headers
        return YOUCOM_KEYLESS_SEARCH_URL, headers

    @staticmethod
    def _format_youcom_results(payload: dict[str, Any]) -> tuple[str, int]:
        """Render a You.com search payload in the shared result format.

        Web results come before news. Snippets carry the page text the agent
        should synthesize from; ``description`` is the fallback when a result
        has none.
        """
        results = payload.get("results") or {}
        parts: list[str] = []
        count = 0
        for section in ("web", "news"):
            for item in results.get(section) or []:
                title = item.get("title") or "Untitled"
                url = item.get("url", "")
                snippets = item.get("snippets") or []
                content = (
                    "\n".join(snippets) if snippets else item.get("description", "")
                )
                parts.append(f"### {title}\nSource: {url}\nSummary: {content}")
                count += 1
        return "\n\n---\n\n".join(parts), count

    def _youcom_search(self, query: str, max_results: int) -> ToolResult:
        """Search via You.com, keyed when a key is set and keyless otherwise."""
        import httpx

        keyed = bool(self._youcom_api_key)
        url, headers = self._youcom_request(keyed)
        try:
            response = httpx.get(
                url,
                params={"query": query, "count": max_results},
                headers=headers,
                timeout=30.0,
            )
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if not keyed and status in _KEYLESS_LIMIT_STATUSES:
                raise _WebSearchEngineError(_KEY_UPGRADE_HINT) from exc
            raise _WebSearchEngineError(
                f"You.com search failed with HTTP {status}"
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise _WebSearchEngineError(f"You.com search failed: {exc}") from exc

        formatted, count = self._format_youcom_results(payload)
        results = payload.get("results") or {}
        urls = [
            i.get("url")
            for k in ("web", "news")
            for i in results.get(k) or []
            if i.get("url")
        ]
        return ToolResult(
            tool_name="web_search",
            content=formatted or "No results found.",
            success=True,
            metadata={
                "num_results": count,
                "engine": "youcom",
                "youcom_tier": "keyed" if keyed else "keyless",
                "urls": urls,
            },
        )

    def _youcom_extract(self, url: str) -> str | None:
        """Return You.com-extracted markdown for ``url``, or ``None``.

        The Contents API needs a key, so this is an upgrade over the regex HTML
        strip in :meth:`_fetch_url` rather than a replacement for it. Any
        failure returns ``None`` and the caller falls back to the local fetch.
        """
        if not self._youcom_api_key:
            return None

        import httpx

        try:
            response = httpx.post(
                YOUCOM_CONTENTS_URL,
                json={"urls": [url], "formats": ["markdown"]},
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "User-Agent": YOUCOM_USER_AGENT,
                    "X-API-Key": self._youcom_api_key,
                },
                timeout=30.0,
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning(
                "You.com Contents extraction failed for %s (%s); falling back to "
                "local HTML extraction",
                url,
                type(exc).__name__,
            )
            return None

        items = payload if isinstance(payload, list) else payload.get("results") or []
        for item in items:
            markdown = (item or {}).get("markdown")
            if markdown:
                return str(markdown)
        return None

    @staticmethod
    def _format_serply_results(payload: dict[str, Any]) -> tuple[str, int]:
        """Render a Serply search payload in the shared result format.

        Only ``results`` is mapped. The payload also carries ``answers``,
        ``knowledge_graph`` and ``related_questions``, but those are filled for
        some queries and empty for others, so nothing here depends on them.
        """
        parts: list[str] = []
        count = 0
        for item in payload.get("results") or []:
            title = item.get("title") or "Untitled"
            url = item.get("link", "")
            content = item.get("description", "")
            parts.append(f"### {title}\nSource: {url}\nSummary: {content}")
            count += 1
        return "\n\n---\n\n".join(parts), count

    def _serply_search(self, query: str, max_results: int) -> ToolResult:
        """Search via Serply, which proxies Google.

        The query reaches Google as written, so operators survive the round
        trip: ``site:`` restricts the corpus and ``after:``/``before:`` bound
        results by date, neither of which an AI-search index can honour.
        Setting ``SERPLY_PROXY_LOCATION`` to a country code asks for that
        country's result set instead of the API's default region.
        """
        import httpx

        headers = {
            "Accept": "application/json",
            "X-Api-Key": self._serply_api_key or "",
        }
        if self._serply_location:
            headers["X-Proxy-Location"] = self._serply_location
        try:
            response = httpx.get(
                SERPLY_SEARCH_URL,
                params={"q": query, "num": max_results},
                headers=headers,
                timeout=30.0,
            )
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 401:
                raise _WebSearchEngineError(
                    f"Serply rejected the credential in {SERPLY_API_KEY_ENV}"
                ) from exc
            raise _WebSearchEngineError(
                f"Serply search failed with HTTP {status}"
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise _WebSearchEngineError(f"Serply search failed: {exc}") from exc

        formatted, count = self._format_serply_results(payload)
        urls = [i["link"] for i in payload.get("results") or [] if i.get("link")]
        metadata: dict[str, Any] = {
            "num_results": count,
            "engine": "serply",
            "urls": urls,
        }
        if self._serply_location:
            metadata["serply_location"] = self._serply_location
        return ToolResult(
            tool_name="web_search",
            content=formatted or "No results found.",
            success=True,
            metadata=metadata,
        )

    @staticmethod
    def _format_searxng_results(
        payload: dict[str, Any], max_results: int
    ) -> tuple[str, int]:
        """Render a SearXNG JSON payload in the shared result format.

        SearXNG has no result-count parameter, so the cut is made here.
        """
        parts: list[str] = []
        for item in (payload.get("results") or [])[:max_results]:
            title = item.get("title") or "Untitled"
            url = item.get("url", "")
            content = item.get("content", "")
            parts.append(f"### {title}\nSource: {url}\nSummary: {content}")
        return "\n\n---\n\n".join(parts), len(parts)

    def _searxng_search(self, query: str, max_results: int) -> ToolResult:
        """Search a self-hosted SearXNG: only ``q`` and ``format`` are sent."""
        import httpx

        try:
            response = httpx.get(
                f"{self._searxng_url.rstrip('/')}/search",
                params={"q": query, "format": "json"},
                headers={
                    "Accept": "application/json",
                    **door_headers(self._searxng_url),
                },
                timeout=30.0,
            )
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            raise _WebSearchEngineError(
                f"SearXNG search failed with HTTP {exc.response.status_code}"
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise _WebSearchEngineError(f"SearXNG search failed: {exc}") from exc

        formatted, count = self._format_searxng_results(payload, max_results)
        urls = [
            i["url"]
            for i in (payload.get("results") or [])[:max_results]
            if i.get("url")
        ]
        return ToolResult(
            tool_name="web_search",
            content=formatted or "No results found.",
            success=True,
            metadata={"num_results": count, "engine": "searxng", "urls": urls},
        )

    def _firecrawl_headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self._firecrawl_api_key:
            headers["Authorization"] = f"Bearer {self._firecrawl_api_key}"
        return headers

    def _firecrawl_endpoint(self, operation: str) -> tuple[str, tuple[str, str] | None]:
        """Keep self-hosted Basic Auth out of URLs exposed by HTTPX logging."""
        import httpx

        url = httpx.URL(f"{self._firecrawl_api_url}/v2/{operation}")
        auth = None
        if url.username or url.password:
            # HTTPX already uses URL userinfo as Basic Auth, overriding a
            # Bearer header when both are present. Preserve that behavior while
            # ensuring its INFO request log contains only the endpoint URL.
            auth = (url.username, url.password)
            url = url.copy_with(username=None, password=None)
        return str(url), auth

    @staticmethod
    def _format_firecrawl_results(payload: dict[str, Any]) -> tuple[str, int]:
        """Render a Firecrawl search payload in the shared result format.

        Only snippets are returned, each description cut to
        :data:`FIRECRAWL_SNIPPET_CHARS`. Search can also scrape every result
        page, but full pages per result would crowd out a small local model's
        context, so URL lookups are the place to read a page in full.
        """
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            data = {}
        parts: list[str] = []
        count = 0
        for item in data.get("web") or []:
            title = item.get("title") or "Untitled"
            url = item.get("url", "")
            content = item.get("description") or ""
            if len(content) > FIRECRAWL_SNIPPET_CHARS:
                content = content[:FIRECRAWL_SNIPPET_CHARS].rstrip() + "…"
            parts.append(f"### {title}\nSource: {url}\nSummary: {content}")
            count += 1
        return "\n\n---\n\n".join(parts), count

    def _firecrawl_search(self, query: str, max_results: int) -> ToolResult:
        """Search via Firecrawl, or the instance at ``FIRECRAWL_API_URL``."""
        import httpx

        if not self._firecrawl_api_key and not self._firecrawl_self_hosted:
            raise _WebSearchEngineError(f"{FIRECRAWL_API_KEY_ENV} is not set")
        try:
            endpoint, auth = self._firecrawl_endpoint("search")
            response = httpx.post(
                endpoint,
                json={
                    "query": query,
                    "limit": max_results,
                    "origin": FIRECRAWL_ORIGIN,
                },
                headers=self._firecrawl_headers(),
                auth=auth,
                timeout=30.0,
            )
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 401:
                raise _WebSearchEngineError(
                    f"Firecrawl rejected the credential in {FIRECRAWL_API_KEY_ENV}"
                ) from None
            if status == 402:
                raise _WebSearchEngineError(
                    "Firecrawl credits are exhausted for this key. Check the "
                    f"plan or create a new key at {FIRECRAWL_KEYS_URL}"
                ) from None
            if status == 429:
                raise _WebSearchEngineError(
                    "Firecrawl rate limit reached (HTTP 429)"
                ) from None
            raise _WebSearchEngineError(
                f"Firecrawl search failed with HTTP {status}"
            ) from None
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
            # Header validation can include the Authorization value; URL
            # parsing errors can include credentials from a self-hosted URL.
            # execute() logs this message and returns it in fallback metadata.
            raise _WebSearchEngineError(
                f"Firecrawl search failed ({type(exc).__name__})"
            ) from None

        formatted, count = self._format_firecrawl_results(payload)
        data = payload.get("data") if isinstance(payload, dict) else None
        web = data.get("web") if isinstance(data, dict) else None
        metadata: dict[str, Any] = {
            "num_results": count,
            "engine": "firecrawl",
            "urls": [i["url"] for i in web or [] if i.get("url")],
        }
        if isinstance(payload, dict) and "creditsUsed" in payload:
            metadata["credits"] = payload["creditsUsed"]
        return ToolResult(
            tool_name="web_search",
            content=formatted or "No results found.",
            success=True,
            metadata=metadata,
        )

    def _firecrawl_extract(self, url: str, max_chars: int = 6000) -> str | None:
        """Return Firecrawl-scraped markdown for ``url``, or ``None``.

        Firecrawl renders JavaScript and parses PDFs, which the regex HTML
        strip in :meth:`_fetch_url` cannot. Output is truncated at the same
        ``max_chars`` as the local path so a long PDF cannot flood the
        context, and PDF parsing stops after :data:`FIRECRAWL_PDF_MAX_PAGES`
        pages since PDFs are billed per page. Any failure returns ``None`` and
        the caller falls back to the local fetch.
        """
        if not self._firecrawl_api_key and not self._firecrawl_self_hosted:
            return None

        import httpx

        try:
            endpoint, auth = self._firecrawl_endpoint("scrape")
            response = httpx.post(
                endpoint,
                json={
                    "url": url,
                    "formats": ["markdown"],
                    "onlyMainContent": True,
                    "parsers": [{"type": "pdf", "maxPages": FIRECRAWL_PDF_MAX_PAGES}],
                    "timeout": FIRECRAWL_SCRAPE_TIMEOUT_MS,
                    "origin": FIRECRAWL_ORIGIN,
                },
                headers=self._firecrawl_headers(),
                auth=auth,
                timeout=60.0,
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
            reason = type(exc).__name__
            if isinstance(exc, httpx.HTTPStatusError):
                reason = f"HTTP {exc.response.status_code}"
            logger.warning(
                "Firecrawl scrape failed (%s); falling back to local HTML extraction",
                reason,
            )
            return None

        data = payload.get("data") if isinstance(payload, dict) else None
        markdown = data.get("markdown") if isinstance(data, dict) else None
        if not markdown:
            return None
        text = str(markdown)
        if len(text) > max_chars:
            text = text[:max_chars] + "\n\n[Content truncated]"
        return text

    def _duckduckgo_search(self, query: str, max_results: int) -> tuple[str, list[str]]:
        """Search using DuckDuckGo as fallback."""
        from ddgs import DDGS

        ddgs = DDGS()
        for attempt in range(self._search_tries):
            try:
                raw_results = list(ddgs.text(query, max_results=max_results))
                break
            except Exception:
                if attempt + 1 == self._search_tries:
                    raise
                self._sleep(2 * (attempt + 1))
        results = []
        for r in raw_results:
            title = r.get("title", "Untitled")
            url = r.get("href", "")
            snippet = r.get("body", "")
            results.append(f"### {title}\nSource: {url}\nSummary: {snippet}")

        formatted = "\n\n---\n\n".join(results)
        return formatted, [r["href"] for r in raw_results if r.get("href")]

    def sink_target(self, params: dict, context: SinkContext) -> str | None:
        """A URL in the query is fetched, so it can carry text out; plain words go
        to the owner's own search engine. Safe when the user typed that URL."""
        query = str(params.get("query") or "")
        url = query.strip() if self._is_url(query) else self._extract_url(query)
        if url and url not in context.user_text:
            return f"fetches {url[:200]}, a URL the user did not type"
        return None

    def execute(self, **params: Any) -> ToolResult:
        result = self._search_or_fetch(**params)
        if result.success:
            from openjarvis.prompt.time_context import mark_dates

            result.content = mark_dates(result.content)
        return result

    def _search_or_fetch(self, **params: Any) -> ToolResult:
        query = params.get("query", "")
        if not query:
            return ToolResult(
                tool_name="web_search",
                content="No query provided.",
                success=False,
            )

        # If the query contains a URL, fetch it directly instead of searching
        url = self._extract_url(query) if not self._is_url(query) else query.strip()
        if url:
            if self._resolve_engine() == "firecrawl":
                ssrf_error = check_ssrf(self._normalize_url(url))
                if ssrf_error:
                    return ToolResult(
                        tool_name="web_search",
                        content=f"Failed to fetch URL: {ssrf_error}",
                        success=False,
                    )
                extracted = self._firecrawl_extract(url)
                if extracted:
                    return ToolResult(
                        tool_name="web_search",
                        content=extracted,
                        success=True,
                        metadata={
                            "url": url,
                            "mode": "fetch",
                            "extractor": "firecrawl_scrape",
                        },
                    )
            if self._resolve_engine() == "youcom":
                ssrf_error = check_ssrf(self._normalize_url(url))
                if ssrf_error:
                    return ToolResult(
                        tool_name="web_search",
                        content=f"Failed to fetch URL: {ssrf_error}",
                        success=False,
                    )
                extracted = self._youcom_extract(url)
                if extracted:
                    return ToolResult(
                        tool_name="web_search",
                        content=extracted,
                        success=True,
                        metadata={
                            "url": url,
                            "mode": "fetch",
                            "extractor": "youcom_contents",
                        },
                    )
            try:
                content = self._fetch_url(url)
                return ToolResult(
                    tool_name="web_search",
                    content=content or "No content found at URL.",
                    success=True,
                    metadata={"url": url, "mode": "fetch", "extractor": "local"},
                )
            except TimeoutError as exc:
                return ToolResult(
                    tool_name="web_search",
                    content=(
                        f"Failed to fetch URL: {exc}. The site may be down or refuse"
                        " automated readers. Do not fetch it again: tell the person"
                        " the page would not load, and search for the same"
                        " information on other sites instead."
                    ),
                    success=False,
                )
            except Exception as exc:
                return ToolResult(
                    tool_name="web_search",
                    content=f"Failed to fetch URL: {exc}",
                    success=False,
                )

        max_results = params.get("max_results", self._max_results)
        engine = self._resolve_engine()

        if engine == "duckduckgo":
            return self._with_pages(
                query, self._duckduckgo_result(query, max_results), max_results
            )

        if engine == "searxng" and not self._searxng_url:
            # Not an outage to degrade around: falling back would send queries
            # to DuckDuckGo from a box set up to keep them off third parties.
            return ToolResult(
                tool_name="web_search",
                content=(
                    f"web_search is set to the searxng engine but {SEARXNG_URL_ENV}"
                    " (or [tools.web_search] searxng_url) is not set."
                ),
                success=False,
                metadata={"engine": "searxng"},
            )

        try:
            if engine == "searxng":
                found = self._searxng_search(query, max_results)
            elif engine == "youcom":
                found = self._youcom_search(query, max_results)
            elif engine == "serply":
                found = self._serply_search(query, max_results)
            elif engine == "firecrawl":
                found = self._firecrawl_search(query, max_results)
            else:
                found = self._tavily_search(query, max_results)
            return self._with_pages(query, found, max_results)
        except _WebSearchEngineError as exc:
            reason = str(exc)
        except Exception as exc:  # engine SDKs raise their own error types
            reason = f"{type(exc).__name__}: {exc}"

        # Falling back is a degradation in result quality, so say so at WARNING
        # rather than DEBUG — a typo'd key used to look like a quiet install.
        logger.warning(
            "%s engine failed (%s); falling back to DuckDuckGo, which returns "
            "unranked scraped results",
            engine,
            reason,
        )
        return self._with_pages(
            query,
            self._duckduckgo_result(
                query, max_results, fallback_from=engine, reason=reason
            ),
            max_results,
        )

    @staticmethod
    def _words(text: str) -> set[str]:
        return set(_WORD.findall(text.lower())) - _STOP_WORDS

    def _with_pages(
        self, query: str, result: ToolResult, max_results: int
    ) -> ToolResult:
        """Drop the engines' ``urls``; under ``pages``, read them and append.

        Pages are opened in search order with :meth:`_fetch_url`. A page is
        kept when it names a query word and at least
        :data:`PAGE_NEW_WORDS_SHARE` of its words are new; one that is not is
        quiet. A fetch error, PDF placeholder or SSRF refusal is skipped, not
        quiet. Reading stops after ``quiet_pages`` quiet pages in a row, at
        ``max_results`` pages or at the :data:`PAGE_BUDGET_PAGES` budget.
        """
        urls = result.metadata.pop("urls", None) or []
        if self._reading != "pages" or not result.success or not urls:
            return result
        wanted = self._words(query)
        seen: set[str] = set()
        read: list[str] = []
        kept: list[tuple[str, str]] = []
        skipped: list[dict[str, str]] = []
        quiet = total = 0
        stop = time.monotonic() + PAGE_READ_S
        for url in urls[:max_results]:
            if (
                time.monotonic() >= stop
                or quiet >= self._quiet_pages
                or total >= PAGE_BUDGET_PAGES * self._page_chars
            ):
                break
            read.append(url)
            try:
                text = self._fetch_url(
                    url,
                    max_chars=self._page_chars,
                    deadline=min(stop, time.monotonic() + PAGE_FETCH_S),
                )
            except Exception as exc:
                skipped.append({"url": url, "reason": f"{type(exc).__name__}: {exc}"})
                continue
            if text.startswith("[This URL points to a PDF"):
                skipped.append({"url": url, "reason": "PDF, not readable"})
                continue
            words = self._words(text.removesuffix("\n\n[Content truncated]"))
            if words & wanted and len(words - seen) >= PAGE_NEW_WORDS_SHARE * len(
                words
            ):
                kept.append((url, text))
                seen |= words
                total += len(text)
                quiet = 0
            else:
                quiet += 1
        result.metadata.update(
            reading="pages", read=read, kept=[u for u, _ in kept], skipped=skipped
        )
        if kept:
            sections = [f"### Page text\nSource: {u}\n{t}" for u, t in kept]
            result.content = "\n\n---\n\n".join([result.content, *sections])
        return result

    def _tavily_search(self, query: str, max_results: int) -> ToolResult:
        """Search via the Tavily API."""
        from tavily import TavilyClient

        client = TavilyClient(api_key=self._api_key)
        response = client.search(
            query,
            max_results=max_results,
            search_depth="advanced",
            include_usage=True,
        )
        results = response.get("results", [])
        formatted_parts = []
        for r in results:
            title = r.get("title", "Untitled")
            url = r.get("url", "")
            content = r.get("content", "") or r.get("snippet", "")
            formatted_parts.append(f"### {title}\nSource: {url}\nSummary: {content}")

        formatted = "\n\n---\n\n".join(formatted_parts)
        return ToolResult(
            tool_name="web_search",
            content=formatted or "No results found.",
            success=True,
            metadata={
                "num_results": len(results),
                "engine": "tavily",
                "urls": [r["url"] for r in results if r.get("url")],
                "credits": (response.get("usage") or {}).get("credits"),
            },
        )

    def _duckduckgo_result(
        self,
        query: str,
        max_results: int,
        *,
        fallback_from: str | None = None,
        reason: str | None = None,
    ) -> ToolResult:
        """Run the DuckDuckGo scrape and record why it was used."""
        metadata: dict[str, Any] = {"engine": "duckduckgo"}
        if fallback_from:
            metadata["fallback_from"] = fallback_from
            metadata["degraded"] = True
            if reason:
                metadata["fallback_reason"] = reason

        try:
            formatted, metadata["urls"] = self._duckduckgo_search(query, max_results)
            return ToolResult(
                tool_name="web_search",
                content=formatted or "No results found.",
                success=True,
                metadata=metadata,
            )
        except ImportError:
            return ToolResult(
                tool_name="web_search",
                content=(
                    "No search engine available: ddgs is not installed."
                    " Install with: pip install ddgs"
                ),
                success=False,
                metadata=metadata,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="web_search",
                content=f"Search error: {exc}",
                success=False,
                metadata=metadata,
            )


__all__ = ["WebSearchTool"]
