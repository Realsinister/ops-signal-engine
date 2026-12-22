from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import List, Optional, Tuple
from urllib.parse import urlparse

import requests

from src.models import MarketSignal

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

FUNDING_FEEDS: List[Tuple[str, str]] = [
    ("EU-Startups", "https://www.eu-startups.com/feed/"),
    ("Tech.eu", "https://tech.eu/feed/"),
    ("Deutsche Startups", "https://www.deutsche-startups.de/feed/"),
    ("Silicon Allee", "https://www.siliconallee.com/feed/"),
    ("TechCrunch Startups", "https://techcrunch.com/category/startups/feed/"),
    ("TechCrunch Climate", "https://techcrunch.com/category/climate/feed/"),
    ("Sifted", "https://sifted.eu/feed"),
    ("Startup Insider", "https://www.startup-insider.com/feed"),
]

FUNDING_KEYWORDS_RE = re.compile(
    r"\b(raises?|raised|secures?|secured|lands?|closes?|closed|nabs?|bags?|"
    r"collects?|snags?|funding|pre-seed|preseed|seed round|seed funding|"
    r"series a|millionen|sichert sich|erhält|sammelt|finanzierungsrunde|"
    r"kapitalrunde|€\s?\d|£\s?\d|\$\s?\d|\d+(?:\.\d+)?\s?(?:m|million|mio))\b",
    re.IGNORECASE,
)

AMOUNT_RE = re.compile(
    r"((?:€|\$|£|EUR|USD|CHF)\s?\d+(?:[.,]\d+)?\s?(?:[mkb]|million|mio\.?|billion)?|"
    r"\d+(?:[.,]\d+)?\s?(?:million|mio\.?|m)\s?(?:euros?|€|dollars?|\$|£|chf|eur))",
    re.IGNORECASE,
)

STAGE_RE = re.compile(
    r"\b(pre-seed|preseed|seed\+?|series\s*a|angel|grant)\b",
    re.IGNORECASE,
)

NON_COMPANY_DOMAINS = {
    "eu-startups.com", "tech.eu", "deutsche-startups.de", "siliconallee.com",
    "techcrunch.com", "sifted.eu", "startup-insider.com", "linkedin.com",
    "twitter.com", "x.com", "facebook.com", "instagram.com", "youtube.com",
    "youtu.be", "crunchbase.com", "pitchbook.com", "bloomberg.com", "reuters.com",
    "ft.com", "wsj.com", "forbes.com", "medium.com", "substack.com", "google.com",
    "apple.com", "wordpress.org", "wp.com", "gravatar.com", "w3.org", "schema.org",
    "googletagmanager.com", "doubleclick.net", "cloudfront.net", "amazonaws.com",
    "wikipedia.org", "github.com", "mailto", "t.co", "bit.ly", "tinyurl.com",
    "feedburner.com", "feeds.feedburner.com", "mailchimp.com", "hubspot.com",
}

LOCATION_HINTS = [
    "Berlin", "Munich", "München", "Hamburg", "Frankfurt", "Stuttgart", "Cologne",
    "Köln", "Düsseldorf", "Leipzig", "Karlsruhe", "Aachen", "Erlangen", "Nuremberg",
    "Zurich", "Zürich", "Basel", "Geneva", "Lausanne", "Zug", "Switzerland",
    "Vienna", "Wien", "Austria", "Germany", "German", "Amsterdam", "Netherlands",
    "Dutch", "London", "Cambridge", "UK", "Paris", "France", "French", "Stockholm",
    "Sweden", "Swedish", "Copenhagen", "Denmark", "Danish", "Oslo", "Norway",
    "Helsinki", "Finland", "Finnish", "Barcelona", "Madrid", "Spain", "Dublin",
    "Ireland", "Brussels", "Belgium", "Tallinn", "Estonia", "Europe", "European", "DACH",
]


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = re.sub(r"<script[^>]*>.*?</script>", " ", raw, flags=re.I | re.S)
    text = re.sub(r"<style[^>]*>.*?</style>", " ", text, flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _parse_pub_date(date_str: str) -> Optional[datetime]:
    if not date_str:
        return None
    try:
        dt = parsedate_to_datetime(date_str.strip())
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass
    try:
        cleaned = date_str.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def extract_company_name_from_headline(title: str) -> str:
    """Extract likely company name from English or German funding headlines."""
    clean = html.unescape(title).strip()
    verb_pattern = re.compile(
        r"^(?:(?:Berlin|Munich|Hamburg|Zurich|Vienna|London|Paris|Amsterdam|"
        r"Stockholm|Copenhagen|German|Swiss|Austrian|Dutch|French|Swedish|"
        r"Norwegian|Finnish|UK|European|AI|ClimateTech|CleanTech|EnergyTech|"
        r"DeepTech|B2B|SaaS|Start-?up|Startup|Ex-\w+)[- ]+(?:based|startup|scaleup|firm|company)?\s*)*"
        r"([A-Z0-9][\w&\.\-+]*(?:\s+[A-Z0-9][\w&\.\-+]*){0,2}?)\s+"
        r"(?:raises?|raised|secures?|secured|lands?|closes?|closed|nabs?|bags?|"
        r"collects?|snags?|announces?|gets?|wins?|sichert\s+sich|erhält|sammelt|"
        r"bekommt|hol[te]|schließt|streicht)",
        re.IGNORECASE,
    )
    m = verb_pattern.search(clean)
    if m:
        candidate = m.group(1).strip(" ,:–—-’'\"")
        candidate = re.sub(
            r"^(?:The|A|An|Startup|Start-up|Berlin-based|Munich-based|Hamburg-based|"
            r"Zurich-based|London-based|German|Swiss|Dutch|French|European|How|Why)\s+",
            "",
            candidate,
            flags=re.IGNORECASE,
        ).strip()
        if 2 <= len(candidate) <= 45:
            return candidate

    colon_m = re.match(r"^([A-Z0-9][\w&\.\- ]{1,35})[:–—]", clean)
    if colon_m:
        cand = colon_m.group(1).strip()
        if len(cand.split()) <= 3:
            return cand

    words = [w.strip(",:()\"'") for w in clean.split()[:3] if w]
    return " ".join(words)[:40]


def _extract_company_url_from_html(html_text: str, company_name: str, source_url: str) -> str:
    if not html_text:
        return ""
    source_host = urlparse(source_url).netloc.lower().lstrip("www.")
    tokens = [
        t.lower()
        for t in re.findall(r"[a-zA-Z0-9]{3,}", company_name)
        if t.lower() not in {"the", "inc", "gmbh", "labs", "tech", "energy", "ai", "io"}
    ]

    anchor_re = re.compile(r'<a[^>]+href=["\'](https?://[^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)
    scored_candidates: List[Tuple[int, str]] = []

    for href, inner in anchor_re.findall(html_text):
        parsed = urlparse(href)
        host = parsed.netloc.lower().lstrip("www.")
        if not host or "." not in host:
            continue
        if host == source_host or any(host == d or host.endswith("." + d) for d in NON_COMPANY_DOMAINS):
            continue
        path = parsed.path.strip("/")
        if len(path.split("/")) > 2:
            continue

        anchor_txt = _strip_html(inner).lower()
        score = 3 if not path else 0
        for tok in tokens:
            if tok in host:
                score += 8
            if tok in anchor_txt:
                score += 5
        if company_name.lower() in anchor_txt:
            score += 6
        if score >= 5:
            scored_candidates.append((score, f"{parsed.scheme}://{parsed.netloc}"))

    if not scored_candidates:
        return ""
    scored_candidates.sort(key=lambda x: x[0], reverse=True)
    return scored_candidates[0][1]


def _extract_location(text: str) -> str:
    found = []
    for loc in LOCATION_HINTS:
        if re.search(rf"\b{re.escape(loc)}\b", text, re.IGNORECASE):
            if loc not in found:
                found.append(loc)
        if len(found) >= 2:
            break
    return ", ".join(found)


def resolve_article_company_url(article_url: str, company_name: str, timeout: int = 7) -> str:
    try:
        resp = requests.get(
            article_url,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9,de;q=0.8"},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return ""
        body_match = re.search(r"<article[^>]*>(.*?)</article>", resp.text, re.I | re.S)
        snippet = body_match.group(1) if body_match else resp.text[:80000]
        return _extract_company_url_from_html(snippet, company_name, article_url)
    except Exception:
        return ""


def fetch_funding_signals(days_back: int = 21, max_per_feed: int = 25, resolve_urls: bool = True) -> List[MarketSignal]:
    """Fetch recent DACH & European startup funding signals from public RSS feeds."""
    signals: List[MarketSignal] = []
    cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)

    for feed_name, feed_url in FUNDING_FEEDS:
        try:
            resp = requests.get(
                feed_url,
                headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/xml, text/xml"},
                timeout=10,
            )
            if resp.status_code != 200:
                continue
            root = ET.fromstring(resp.content)
        except Exception:
            continue

        items = root.findall(".//item")
        is_atom = False
        if not items:
            items = root.findall(".//{http://www.w3.org/2005/Atom}entry")
            is_atom = True

        count = 0
        for item in items:
            if count >= max_per_feed:
                break

            if not is_atom:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                pub_raw = item.findtext("pubDate") or item.findtext("{http://purl.org/dc/elements/1.1/}date") or ""
                desc_html = item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or item.findtext("description") or ""
            else:
                ns = "{http://www.w3.org/2005/Atom}"
                title = (item.findtext(f"{ns}title") or "").strip()
                link_el = item.find(f"{ns}link")
                link = link_el.attrib.get("href", "").strip() if link_el is not None else ""
                pub_raw = item.findtext(f"{ns}published") or item.findtext(f"{ns}updated") or ""
                desc_html = item.findtext(f"{ns}content") or item.findtext(f"{ns}summary") or ""

            if not title or not link:
                continue

            pub_dt = _parse_pub_date(pub_raw)
            if pub_dt and pub_dt < cutoff:
                continue

            clean_summary = _strip_html(desc_html)[:700]
            combined = f"{title} {clean_summary}"
            if not FUNDING_KEYWORDS_RE.search(combined):
                continue

            company_name = extract_company_name_from_headline(title)
            if not company_name or len(company_name) < 2:
                continue

            amount_m = AMOUNT_RE.search(combined)
            stage_m = STAGE_RE.search(combined)
            stage = stage_m.group(1).title() if stage_m else "Early Funding"
            if stage.lower() in {"preseed", "pre-seed"}:
                stage = "Pre-Seed"
            elif "series" in stage.lower():
                stage = "Series A"

            company_url = _extract_company_url_from_html(desc_html, company_name, link)
            if not company_url and resolve_urls and count < 20:
                company_url = resolve_article_company_url(link, company_name)

            location = _extract_location(combined)
            if not location and feed_name in {"Deutsche Startups", "Silicon Allee", "Startup Insider"}:
                location = "Germany / DACH"
            elif not location and feed_name in {"EU-Startups", "Tech.eu", "Sifted"}:
                location = "Europe"

            signals.append(
                MarketSignal(
                    source=f"{feed_name} RSS",
                    channel="CHANNEL_2_FUNDING",
                    company_name=company_name,
                    title=html.unescape(title),
                    summary=clean_summary,
                    trigger_url=link,
                    company_url=company_url,
                    published_at=pub_dt.isoformat() if pub_dt else "",
                    location=location,
                    stage=stage,
                    funding_amount=amount_m.group(1).strip() if amount_m else "",
                )
            )
            count += 1

    return signals
