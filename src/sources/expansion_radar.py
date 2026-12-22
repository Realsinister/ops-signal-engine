from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List
from urllib.parse import quote_plus, urlparse

import requests

from src.models import MarketSignal

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

EMAIL_RE = re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b")
URL_RE = re.compile(r"https?://[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(?:/[^\s<>\"')]*)*")

EU_GEO_RE = re.compile(
    r"\b(germany|deutschland|berlin|munich|münchen|hamburg|frankfurt|stuttgart|"
    r"zurich|zürich|switzerland|vienna|austria|dach|europe|eu\b|emea|cet|cest|"
    r"amsterdam|netherlands|london|uk|paris|france|stockholm|sweden|copenhagen|"
    r"denmark|oslo|norway|helsinki|finland|barcelona|madrid|spain|dublin|ireland|"
    r"remote\s*\(?(?:eu|europe|emea|global|worldwide)|worldwide)\b",
    re.IGNORECASE,
)

EXCLUDED_EMAIL_PREFIXES = ("noreply", "no-reply", "donotreply", "privacy", "legal", "support", "abuse")
EXCLUDED_URL_HOSTS = {
    "news.ycombinator.com", "ycombinator.com", "linkedin.com", "twitter.com",
    "x.com", "github.com", "greenhouse.io", "lever.co", "ashbyhq.com",
    "workable.com", "notion.site", "forms.gle", "docs.google.com", "typeform.com",
    "arbeitnow.com", "arbeitnow.de", "personio.de", "personio.com", "join.com",
    "recruitee.com", "stepstone.de", "indeed.com", "xing.com", "glassdoor.com",
}

TITLE_INCLUDE_RE = re.compile(
    r"\b(ai|ml|llm|rag|agent|automation|python|fastapi|data|engineer|developer|"
    r"architect|solutions|forward deployed|founding|software|backend|fullstack|"
    r"analytics|energy|solar|wind|grid|battery|bess|climate|lca|esg|operations|ops|ki|"
    r"automatisierung|entwickler|daten|energie)\b",
    re.IGNORECASE,
)

TITLE_EXCLUDE_RE = re.compile(
    r"\b(accountant|accounting|payroll|recruiter|talent acquisition|legal counsel|"
    r"lawyer|office manager|receptionist|executive assistant|graphic designer)\b",
    re.IGNORECASE,
)


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = re.sub(r"<p>", "\n", raw, flags=re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"[ \t]+", " ", text).strip()


def _clean_emails(text: str) -> List[str]:
    normalized = re.sub(r"\s*[\[(]\s*at\s*[\])]\s*", "@", text, flags=re.I)
    normalized = re.sub(r"\s*[\[(]\s*dot\s*[\])]\s*", ".", normalized, flags=re.I)
    found = EMAIL_RE.findall(normalized)
    out = []
    for e in found:
        low = e.lower().strip(".,;:")
        local = low.split("@")[0]
        if any(local.startswith(p) for p in EXCLUDED_EMAIL_PREFIXES):
            continue
        if low not in out:
            out.append(low)
    return out


def _pick_company_url(urls: List[str]) -> str:
    for u in urls:
        cleaned = u.rstrip(".,;:)")
        parsed = urlparse(cleaned)
        host = parsed.netloc.lower().lstrip("www.")
        if not host or "arbeitnow." in host or any(host == h or host.endswith("." + h) for h in EXCLUDED_URL_HOSTS):
            continue
        return f"{parsed.scheme}://{parsed.netloc}"
    return ""


def fetch_hn_expansion_signals(max_comments: int = 120) -> List[MarketSignal]:
    """Fetch recent European technical expansion signals from Hacker NewsAlgolia API."""
    signals: List[MarketSignal] = []
    try:
        story_resp = requests.get(
            "https://hn.algolia.com/api/v1/search_by_date",
            params={"tags": "story,author_whoishiring", "hitsPerPage": 10},
            headers={"User-Agent": USER_AGENT},
            timeout=10,
        )
        story_resp.raise_for_status()
        hits = story_resp.json().get("hits", [])
        story_id = next((h.get("objectID") for h in hits if "who is hiring" in (h.get("title") or "").lower()), None)
        if not story_id:
            return signals

        comments_resp = requests.get(
            "https://hn.algolia.com/api/v1/search_by_date",
            params={"tags": f"comment,story_{story_id}", "hitsPerPage": max_comments},
            headers={"User-Agent": USER_AGENT},
            timeout=10,
        )
        comments_resp.raise_for_status()
        comments = comments_resp.json().get("hits", [])
    except Exception:
        return signals

    for c in comments:
        if str(c.get("parent_id")) != str(story_id):
            continue
        raw_html = c.get("comment_text") or ""
        text = _strip_html(raw_html)
        if len(text) < 60 or not EU_GEO_RE.search(text):
            continue

        first_line = text.split("\n")[0].strip()
        if re.match(r"^(?:location|seeking|technologies|résumé|resume|remote)\s*:", first_line, re.I):
            continue
        parts = [p.strip() for p in first_line.split("|") if p.strip()]
        company_name = re.sub(r"\(?https?://\S+\)?", "", (parts[0][:45] if parts else first_line[:40])).strip(" -–|()")
        if not company_name or len(company_name) < 2:
            continue

        urls = URL_RE.findall(raw_html)
        company_url = _pick_company_url(urls)
        emails = _clean_emails(text)
        if not company_url and emails:
            dom = emails[0].split("@")[1]
            if dom not in {"gmail.com", "outlook.com", "yahoo.com", "proton.me", "icloud.com"}:
                company_url = f"https://{dom}"

        location_part = " | ".join(parts[1:3])[:90] if len(parts) > 1 else "Europe / Remote"
        obj_id = c.get("objectID", "")

        signals.append(
            MarketSignal(
                source="HN Algolia Signal",
                channel="CHANNEL_1_EXPANSION",
                company_name=company_name,
                title=first_line[:130],
                summary=text[:650],
                trigger_url=f"https://news.ycombinator.com/item?id={obj_id}",
                company_url=company_url,
                published_at=c.get("created_at") or "",
                location=location_part,
                stage="Active Tech Expansion",
                direct_emails_in_post=emails,
            )
        )

    return signals


def fetch_arbeitnow_eu_signals(max_pages: int = 2, max_age_hours: int = 96) -> List[MarketSignal]:
    """Fetch fresh DACH & EU technical team expansion signals from Arbeitnow JSON API."""
    signals: List[MarketSignal] = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=max_age_hours)

    for page in range(1, max_pages + 1):
        try:
            resp = requests.get(
                "https://www.arbeitnow.com/api/job-board-api",
                params={"page": page},
                headers={"User-Agent": USER_AGENT},
                timeout=10,
            )
            if resp.status_code != 200:
                break
            data = resp.json().get("data", [])
            if not data:
                break
        except Exception:
            break

        for item in data:
            title = (item.get("title") or "").strip()
            company = (item.get("company_name") or "").strip()
            desc = _strip_html(item.get("description") or "")
            if not title or not company:
                continue

            created_ts = item.get("created_at")
            pub_dt = datetime.fromtimestamp(created_ts, tz=timezone.utc) if isinstance(created_ts, (int, float)) else None
            if pub_dt and pub_dt < cutoff:
                continue

            if TITLE_EXCLUDE_RE.search(title) or not TITLE_INCLUDE_RE.search(title):
                continue

            emails = _clean_emails(desc)
            urls = URL_RE.findall(item.get("description") or "")
            company_url = _pick_company_url(urls)
            if not company_url and emails:
                dom = emails[0].split("@")[1]
                if dom not in {"gmail.com", "outlook.com", "yahoo.com"}:
                    company_url = f"https://{dom}"

            location = (item.get("location") or "Germany").strip()
            if item.get("remote") and "remote" not in location.lower():
                location = f"{location} (Remote)"

            signals.append(
                MarketSignal(
                    source="Arbeitnow EU API",
                    channel="CHANNEL_1_EXPANSION",
                    company_name=company,
                    title=f"{title} @ {company}",
                    summary=desc[:650],
                    trigger_url=item.get("url") or "",
                    company_url=company_url,
                    published_at=pub_dt.isoformat() if pub_dt else "",
                    location=location,
                    stage="EU Team Expansion",
                    direct_emails_in_post=emails,
                )
            )

    return signals


def fetch_yc_eu_companies(max_results: int = 40) -> List[MarketSignal]:
    """Fetch early-stage (<45 headcount) European YC companies in AI, Automation, or Climate/Energy."""
    signals: List[MarketSignal] = []
    try:
        resp = requests.get(
            "https://yc-oss.github.io/api/companies/hiring.json",
            headers={"User-Agent": USER_AGENT},
            timeout=12,
        )
        if resp.status_code != 200:
            return signals
        companies = resp.json()
    except Exception:
        return signals

    domain_re = re.compile(
        r"\b(ai|agent|rag|automation|workflow|climate|energy|solar|wind|grid|battery|"
        r"carbon|esg|lca|industrial|data|saas|supply chain|logistics)\b",
        re.IGNORECASE,
    )

    for comp in companies:
        team_size = comp.get("team_size") or 0
        if team_size > 45:
            continue

        batch = comp.get("batch") or ""
        year_m = re.search(r"20(\d{2})", batch)
        if year_m and int(year_m.group(1)) < 21:
            continue

        loc = (comp.get("all_locations") or "").strip()
        regions = " ".join(comp.get("regions") or [])
        if not EU_GEO_RE.search(f"{loc} {regions}"):
            continue

        name = (comp.get("name") or "").strip()
        one_liner = (comp.get("one_liner") or "").strip()
        long_desc = (comp.get("long_description") or "").strip()
        industries = ", ".join(comp.get("industries") or [])
        if not domain_re.search(f"{name} {one_liner} {industries} {long_desc[:300]}"):
            continue

        signals.append(
            MarketSignal(
                source="YC EU Directory",
                channel="CHANNEL_2_FUNDING",
                company_name=name,
                title=f"{name} ({batch}) — {one_liner}",
                summary=f"{one_liner}. Industries: {industries}. Team size: {team_size or 'Early-stage'}. {long_desc[:400]}",
                trigger_url=comp.get("url") or f"https://www.ycombinator.com/companies/{comp.get('slug', '')}",
                company_url=(comp.get("website") or "").strip(),
                published_at="",
                location=loc or regions,
                stage=f"YC {batch} (Team ~{team_size or '<20'})",
            )
        )
        if len(signals) >= max_results:
            break

    return signals


def generate_boolean_radar_links() -> List[Dict[str, str]]:
    """Generate 1-click <24h Boolean search links for real-time B2B founder signal discovery."""
    return [
        {
            "label": "LinkedIn (<24h) — Track A: Climate / Energy / Grid / Industrial AI Signals (DACH & EU)",
            "platform": "LinkedIn Live (24h)",
            "url": (
                "https://www.linkedin.com/search/results/content/?datePosted=%22past-24h%22&sortBy=%22date_posted%22&keywords="
                + quote_plus('("we\'re hiring" OR "wir suchen" OR "seed round") AND ("energy" OR "solar" OR "grid" OR "BESS" OR "carbon" OR "industrial") AND ("Python" OR "AI" OR "data")')
            ),
        },
        {
            "label": "LinkedIn (<24h) — Track B: AI Agents / Workflow Automation / Document Ops (DACH & EU)",
            "platform": "LinkedIn Live (24h)",
            "url": (
                "https://www.linkedin.com/search/results/content/?datePosted=%22past-24h%22&sortBy=%22date_posted%22&keywords="
                + quote_plus('("we\'re hiring" OR "wir suchen" OR "building") AND ("AI agent" OR "RAG" OR "workflow automation" OR "FastAPI" OR "AI Operations") AND ("Berlin" OR "Munich" OR "Hamburg" OR "Zurich" OR "Europe")')
            ),
        },
        {
            "label": "X / Twitter (Live) — European AI & ClimateTech Expansion Signals",
            "platform": "X Live",
            "url": (
                "https://x.com/search?f=live&q="
                + quote_plus('("we\'re hiring" OR "just raised") ("AI" OR "FastAPI" OR "agents" OR "energy" OR "automation") (Berlin OR Munich OR London OR Europe OR EU) -filter:retweets')
            ),
        },
    ]
