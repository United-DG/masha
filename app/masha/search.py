import html
import ipaddress
import re
import socket
from urllib.parse import urlparse, parse_qs, unquote

import httpx

from . import config

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"


def _strip_tags(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def parse_bing(page: str, limit=6):
    results = []
    for block in re.findall(r'<li class="b_algo".*?</li>', page, flags=re.S):
        m = re.search(r'<h2[^>]*><a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, flags=re.S)
        if not m:
            continue
        url, title = html.unescape(m.group(1)), _strip_tags(m.group(2))
        # Bing wraps urls in /ck/a?...&u=a1<base64>
        if "bing.com/ck/a" in url:
            q = parse_qs(urlparse(url).query)
            u = (q.get("u") or [""])[0]
            if u.startswith("a1"):
                import base64
                try:
                    url = base64.urlsafe_b64decode(u[2:] + "==").decode()
                except Exception:
                    pass
        snip = ""
        sm = re.search(r'<p[^>]*>(.*?)</p>', block, flags=re.S)
        if sm:
            snip = _strip_tags(sm.group(1))
        results.append({"title": title, "url": url, "snippet": snip})
        if len(results) >= limit:
            break
    return results


async def web_search(query: str, limit=6):
    provider = config.SEARCH_PROVIDER
    if provider == "tavily" and config.SEARCH_API_KEY:
        async with httpx.AsyncClient(timeout=30) as http:
            r = await http.post("https://api.tavily.com/search",
                                json={"api_key": config.SEARCH_API_KEY, "query": query,
                                      "max_results": limit})
            r.raise_for_status()
            return [{"title": x.get("title", ""), "url": x.get("url", ""),
                     "snippet": x.get("content", "")[:400]}
                    for x in r.json().get("results", [])]
    if provider == "brave" and config.SEARCH_API_KEY:
        async with httpx.AsyncClient(timeout=30) as http:
            r = await http.get("https://api.search.brave.com/res/v1/web/search",
                               params={"q": query, "count": limit},
                               headers={"X-Subscription-Token": config.SEARCH_API_KEY,
                                        "Accept": "application/json"})
            r.raise_for_status()
            return [{"title": x.get("title", ""), "url": x.get("url", ""),
                     "snippet": _strip_tags(x.get("description", ""))[:400]}
                    for x in r.json().get("web", {}).get("results", [])]
    # default: Bing HTML (DDG blocks datacenter IPs)
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as http:
        r = await http.get("https://www.bing.com/search",
                           params={"q": query}, headers={"User-Agent": UA})
        r.raise_for_status()
        return parse_bing(r.text, limit)


def _host_is_public(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved \
                or ip.is_multicast or ip.is_unspecified:
            return False
    return bool(infos)


async def fetch_url(url: str, max_chars=12000):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("only http/https URLs")
    if not _host_is_public(parsed.hostname):
        raise ValueError("host resolves to a non-public address — blocked")
    async with httpx.AsyncClient(timeout=30, follow_redirects=False) as http:
        for _ in range(4):
            r = await http.get(url, headers={"User-Agent": UA})
            if r.status_code in (301, 302, 303, 307, 308) and "location" in r.headers:
                url = str(httpx.URL(url).join(r.headers["location"]))
                p = urlparse(url)
                if p.scheme not in ("http", "https") or not _host_is_public(p.hostname or ""):
                    raise ValueError("redirect to non-public address — blocked")
                continue
            break
        r.raise_for_status()
        ctype = r.headers.get("content-type", "")
        text = r.text[:400_000]
    if "html" in ctype:
        text = re.sub(r"(?is)<(script|style|nav|footer|header).*?</\1>", " ", text)
        text = _strip_tags(text)
        text = re.sub(r"\s+", " ", text)
    return text[:max_chars]
