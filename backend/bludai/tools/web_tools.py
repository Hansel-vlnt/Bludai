import ipaddress
import re
import socket
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from langchain_core.tools import tool

from bludai.core.settings_manager import settings_manager

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024  # 2 MB cap for web_fetch
SKIP_HTML_TAGS = {"script", "style", "noscript", "svg", "nav", "footer"}
BLOCK_HTML_TAGS = {
    "p", "div", "br", "li", "tr", "section", "article", "main",
    "header", "blockquote", "pre", "h1", "h2", "h3", "h4", "h5", "h6",
}


class SSRFBlockedError(ValueError):
    """Raised when a URL targets a disallowed scheme, localhost, or private IP."""


def _is_blocked_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_url(url: str) -> str:
    """Validate scheme and confirm DNS resolves exclusively to public IPs (anti-SSRF)."""
    cleaned = (url or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise SSRFBlockedError(f"Unsupported URL scheme '{parsed.scheme}'. Only http and https are allowed.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise SSRFBlockedError("URL is missing a valid hostname.")

    if hostname == "localhost" or hostname.endswith((".localhost", ".local", ".internal")):
        raise SSRFBlockedError(f"Blocked local/internal hostname: '{hostname}'.")

    # Fast check if hostname is already an IP literal
    try:
        if _is_blocked_ip(hostname):
            raise SSRFBlockedError(f"Blocked private or loopback IP address: '{hostname}'.")
        return cleaned
    except ValueError:
        pass  # Not a literal IP; resolve via DNS

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as err:
        raise ValueError(f"Could not resolve hostname '{hostname}': {err}") from err

    if not addr_infos:
        raise ValueError(f"No IP addresses resolved for hostname '{hostname}'.")

    for info in addr_infos:
        ip_str = info[4][0]
        # Strip IPv6 scope ID if present (e.g. fe80::1%eth0)
        ip_str = ip_str.split("%", 1)[0]
        if _is_blocked_ip(ip_str):
            raise SSRFBlockedError(
                f"Blocked SSRF target: '{hostname}' resolved to non-public address '{ip_str}'."
            )

    return cleaned


def _ssrf_request_hook(request: httpx.Request) -> None:
    validate_public_url(str(request.url))


class _DDGLiteParser(HTMLParser):
    """Stdlib HTMLParser for DuckDuckGo HTML Lite search results."""

    def __init__(self, max_results: int = 5):
        super().__init__(convert_charrefs=True)
        self.max_results = max_results
        self.results: List[Dict[str, str]] = []
        self._in_title = False
        self._in_snippet = False
        self._curr_title: List[str] = []
        self._curr_url: str = ""
        self._curr_snippet: List[str] = []

    @staticmethod
    def _decode_ddg_url(href: str) -> str:
        href = (href or "").strip()
        if href.startswith("//"):
            href = "https:" + href
        parsed = urlparse(href)
        if "duckduckgo.com" in (parsed.hostname or "") and parsed.path.startswith("/l/"):
            uddg = parse_qs(parsed.query).get("uddg")
            if uddg:
                return unquote(uddg[0])
        return href

    def _flush_current(self) -> None:
        title = " ".join("".join(self._curr_title).split()).strip()
        snippet = " ".join("".join(self._curr_snippet).split()).strip()
        url = self._curr_url.strip()
        if title and url and len(self.results) < self.max_results:
            self.results.append({"title": title, "url": url, "snippet": snippet})
        self._curr_title = []
        self._curr_url = ""
        self._curr_snippet = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr_map = dict(attrs)
        cls = attr_map.get("class") or ""
        classes = set(cls.split())
        if tag == "a" and "result__a" in classes:
            if self._curr_title:
                self._flush_current()
            self._in_title = True
            self._curr_url = self._decode_ddg_url(attr_map.get("href") or "")
        elif "result__snippet" in classes:
            self._in_snippet = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_title:
            self._in_title = False
        elif self._in_snippet and tag in ("a", "div", "td", "span", "p"):
            self._in_snippet = False
            self._flush_current()

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._curr_title.append(data)
        elif self._in_snippet:
            self._curr_snippet.append(data)

    def close(self) -> None:
        super().close()
        if self._curr_title:
            self._flush_current()


class _ReadableHTMLParser(HTMLParser):
    """Stdlib HTMLParser that extracts title and readable text, stripping boilerplate tags."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self._title_parts: List[str] = []
        self._chunks: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in SKIP_HTML_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = True
        elif t in BLOCK_HTML_TAGS:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in SKIP_HTML_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if t == "title":
            self._in_title = False
        elif self._skip_depth == 0 and t in BLOCK_HTML_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self._title_parts.append(data)
        else:
            self._chunks.append(data)

    def extract(self) -> Tuple[str, str]:
        title = " ".join("".join(self._title_parts).split()).strip()
        raw_text = "".join(self._chunks)
        # Normalize horizontal whitespace per line and collapse excessive blank lines
        cleaned_lines = []
        blank_run = 0
        for line in raw_text.splitlines():
            compact = " ".join(line.split()).strip()
            if not compact:
                blank_run += 1
                if blank_run <= 1 and cleaned_lines:
                    cleaned_lines.append("")
            else:
                blank_run = 0
                cleaned_lines.append(compact)
        return title, "\n".join(cleaned_lines).strip()


def _search_tavily(query: str, max_results: int, api_key: str) -> List[Dict[str, str]]:
    if not api_key:
        return []
    try:
        with httpx.Client(timeout=12.0) as client:
            resp = client.post(
                "https://api.tavily.com/search",
                json={"api_key": api_key, "query": query, "max_results": max_results},
            )
            if resp.status_code != 200:
                return []
            data = resp.json()
            return [
                {
                    "title": str(item.get("title") or "").strip(),
                    "url": str(item.get("url") or "").strip(),
                    "snippet": str(item.get("content") or "").strip(),
                }
                for item in data.get("results", [])[:max_results]
                if item.get("url") or item.get("title")
            ]
    except Exception:
        return []


def _search_brave(query: str, max_results: int, api_key: str) -> List[Dict[str, str]]:
    if not api_key:
        return []
    try:
        headers = {
            "Accept": "application/json",
            "X-Subscription-Token": api_key,
        }
        with httpx.Client(timeout=12.0, headers=headers) as client:
            resp = client.get(
                "https://api.search.brave.com/res/v1/web/search",
                params={"q": query, "count": max_results},
            )
            if resp.status_code != 200:
                return []
            data = resp.json()
            web_results = data.get("web", {}).get("results", [])
            return [
                {
                    "title": str(item.get("title") or "").strip(),
                    "url": str(item.get("url") or "").strip(),
                    "snippet": str(item.get("description") or "").strip(),
                }
                for item in web_results[:max_results]
                if item.get("url") or item.get("title")
            ]
    except Exception:
        return []


def _search_searxng(query: str, max_results: int, base_url: str) -> List[Dict[str, str]]:
    if not base_url:
        return []
    endpoint = base_url.rstrip("/") + "/search"
    try:
        with httpx.Client(timeout=12.0, headers=HEADERS) as client:
            resp = client.get(endpoint, params={"q": query, "format": "json"})
            if resp.status_code != 200:
                return []
            data = resp.json()
            return [
                {
                    "title": str(item.get("title") or "").strip(),
                    "url": str(item.get("url") or "").strip(),
                    "snippet": str(item.get("content") or "").strip(),
                }
                for item in data.get("results", [])[:max_results]
                if item.get("url") or item.get("title")
            ]
    except Exception:
        return []


def _search_duckduckgo_lite(query: str, max_results: int) -> List[Dict[str, str]]:
    try:
        with httpx.Client(timeout=10.0, headers=HEADERS, follow_redirects=True) as client:
            resp = client.post(
                "https://html.duckduckgo.com/html/",
                data={"q": query},
            )
            if resp.status_code != 200:
                return []
            parser = _DDGLiteParser(max_results=max_results)
            parser.feed(resp.text)
            parser.close()
            return parser.results
    except Exception:
        return []


def _search_wikipedia(query: str, max_results: int = 3) -> List[Dict[str, str]]:
    try:
        with httpx.Client(timeout=8.0, headers=HEADERS) as client:
            resp = client.get(
                "https://en.wikipedia.org/w/api.php",
                params={
                    "action": "opensearch",
                    "search": query,
                    "limit": max_results,
                    "namespace": 0,
                    "format": "json",
                },
            )
            if resp.status_code != 200:
                return []
            data = resp.json()
            titles = data[1] if len(data) > 1 else []
            snippets = data[2] if len(data) > 2 else []
            urls = data[3] if len(data) > 3 else []
            results = []
            for i in range(min(len(titles), len(urls))):
                snippet = snippets[i] if i < len(snippets) else ""
                results.append({"title": titles[i], "url": urls[i], "snippet": snippet})
            return results[:max_results]
    except Exception:
        return []


@tool
def web_search(query: str, max_results: int = 5) -> str:
    """
    Search the live internet for up-to-date information, documentation, releases, and facts.
    Automatically selects Tavily, Brave Search, or SearXNG if configured, otherwise falls back
    to zero-config DuckDuckGo HTML Lite and Wikipedia OpenSearch.
    """
    query = (query or "").strip()
    if not query:
        return "Search query cannot be empty."

    limit = max(1, min(int(max_results), 15))
    settings = settings_manager.get_settings()
    provider = (settings.get("search_provider") or "auto").strip().lower()
    searxng_url = (settings.get("searxng_url") or "").strip()
    tavily_key = settings_manager.get_tavily_api_key()
    brave_key = settings_manager.get_brave_api_key()

    results: List[Dict[str, str]] = []
    source_label = ""

    if provider in ("auto", "tavily") and tavily_key:
        results = _search_tavily(query, limit, tavily_key)
        source_label = "Tavily"
    if not results and provider in ("auto", "brave") and brave_key:
        results = _search_brave(query, limit, brave_key)
        source_label = "Brave Search"
    if not results and provider in ("auto", "searxng") and searxng_url:
        results = _search_searxng(query, limit, searxng_url)
        source_label = "SearXNG"
    if not results:
        results = _search_duckduckgo_lite(query, limit)
        source_label = "DuckDuckGo"
    if not results:
        results = _search_wikipedia(query, min(limit, 3))
        source_label = "Wikipedia"

    if not results:
        return f"No live search results found for: '{query}'."

    output = [f"### Live Web Search Results ({source_label}) for: '{query}'\n"]
    for idx, r in enumerate(results, 1):
        output.append(f"**[{idx}] {r['title']}**")
        if r.get("url"):
            output.append(f"Link: {r['url']}")
        if r.get("snippet"):
            output.append(f"Summary: {r['snippet']}\n")
        else:
            output.append("")

    return "\n".join(output)


@tool
def web_fetch(url: str, max_chars: int = 12000) -> str:
    """
    Fetches and extracts readable text from a public http/https webpage.
    Blocks localhost, private LAN IPs, and non-HTTP schemes to prevent SSRF.
    """
    try:
        validated_url = validate_public_url(url)
    except SSRFBlockedError as err:
        return f"Error: {err}"
    except Exception as err:
        return f"Error validating URL: {err}"

    char_limit = max(500, min(int(max_chars), 50000))

    try:
        with httpx.Client(
            follow_redirects=True,
            max_redirects=5,
            timeout=15.0,
            headers=HEADERS,
            event_hooks={"request": [_ssrf_request_hook]},
        ) as client:
            with client.stream("GET", validated_url) as resp:
                if resp.status_code >= 400:
                    return f"Error: HTTP {resp.status_code} while fetching {resp.url}"

                content_type = (resp.headers.get("content-type") or "").lower()
                is_text_like = (
                    not content_type
                    or "text/" in content_type
                    or "json" in content_type
                    or "xml" in content_type
                    or "javascript" in content_type
                )
                if not is_text_like:
                    return f"Error: Unsupported binary Content-Type '{content_type}' at {resp.url}"

                chunks = []
                downloaded = 0
                for chunk in resp.iter_bytes(chunk_size=16384):
                    if downloaded + len(chunk) > MAX_DOWNLOAD_BYTES:
                        chunks.append(chunk[: MAX_DOWNLOAD_BYTES - downloaded])
                        break
                    chunks.append(chunk)
                    downloaded += len(chunk)

                encoding = resp.encoding or "utf-8"
                raw_text = b"".join(chunks).decode(encoding, errors="replace")
                final_url = str(resp.url)
    except SSRFBlockedError as err:
        return f"Error: {err}"
    except httpx.TimeoutException:
        return f"Error: Request timed out after 15s while fetching {validated_url}"
    except Exception as err:
        return f"Error fetching URL '{validated_url}': {err}"

    is_html = "html" in content_type or bool(re.search(r"<\s*(?:!doctype|html|head|body)\b", raw_text[:512], re.I))
    if is_html:
        parser = _ReadableHTMLParser()
        parser.feed(raw_text)
        parser.close()
        title, extracted = parser.extract()
    else:
        title = ""
        extracted = raw_text.strip()

    total_chars = len(extracted)
    truncated = total_chars > char_limit
    body = extracted[:char_limit]
    if truncated:
        body += f"\n\n... [Truncated: showing {char_limit:,} of {total_chars:,} chars]"

    header_lines = [
        f"Title: {title or '(untitled)'}",
        f"URL: {final_url}",
        f"Length: {min(total_chars, char_limit)} / {total_chars} chars",
    ]
    return "\n".join(header_lines) + "\n\n" + body


web_tools = [web_search, web_fetch]
