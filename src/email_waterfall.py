from __future__ import annotations

import html
import os
import re
import unicodedata
from typing import List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import requests

from src.models import ContactCandidate

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

EMAIL_RE = re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b")

ROLE_INBOX_PREFIXES = {
    "info", "hello", "hi", "contact", "kontakt", "support", "help", "sales",
    "press", "media", "pr", "marketing", "legal", "privacy", "datenschutz",
    "impressum", "admin", "webmaster", "office", "team", "jobs", "careers",
    "career", "hr", "recruiting", "talent", "people", "noreply", "no-reply",
    "billing", "finance", "invoice", "security", "abuse", "service", "mail",
    "post", "hallo", "anfrage", "bewerbung", "karriere", "partner",
}

DISCOVERY_PATHS = [
    "",
    "/impressum",
    "/imprint",
    "/about",
    "/about-us",
    "/team",
    "/company",
    "/ueber-uns",
    "/contact",
]

IMPRESSUM_EXEC_RE = re.compile(
    r"(?:Geschäftsführer(?:in|innen)?|Vertreten durch|Vorstand|Gründer(?:in|innen)?|"
    r"Managing Directors?|Founders?|Co-Founders?|Chief Executive Officer|CEO|CTO)"
    r"[ \t:–—-]+((?:(?:Dr\.|Prof\.|Dipl\.-Ing\.)[ \t]*)?[A-ZÄÖÜ][a-zäöüß\-]+(?:[ \t]+[A-ZÄÖÜ][a-zäöüß\-]+){1,2}"
    r"(?:[ \t]*(?:,|und|&|and)[ \t]*(?:(?:Dr\.|Prof\.)[ \t]*)?[A-ZÄÖÜ][a-zäöüß\-]+(?:[ \t]+[A-ZÄÖÜ][a-zäöüß\-]+){1,2}){0,2})",
    re.MULTILINE,
)

NAME_THEN_ROLE_RE = re.compile(
    r"\b([A-ZÄÖÜ][a-zäöüß]{2,18}[ \t]+[A-ZÄÖÜ][a-zäöüß\-]{2,22})[ \t]*(?:,|\||-|–|—|\n)[ \t]*"
    r"(Co-?Founder(?:[ \t]*(?:&|and)[ \t]*(?:CEO|CTO|COO|CPO))?|Founder(?:[ \t]*(?:&|and)[ \t]*(?:CEO|CTO))?|"
    r"CEO|CTO|Chief Technology Officer|Chief Executive Officer|Managing Director|"
    r"Head of AI|Head of Engineering|VP Engineering|Geschäftsführer(?:in)?)\b"
)

NOT_A_PERSON_WORDS = {
    "gmbh", "ug", "ag", "inc", "ltd", "llc", "berlin", "munich", "münchen",
    "hamburg", "germany", "deutschland", "privacy", "policy", "terms", "cookie",
    "register", "amtsgericht", "handelsregister", "street", "straße", "strasse",
    "platz", "allee", "weg", "copyright", "rights", "reserved", "about", "team",
    "contact", "kontakt", "careers", "solutions", "platform", "technology", "energy",
    "climate", "systems", "digital", "capital", "ventures", "partners", "email",
    "telefon", "phone", "address", "adresse", "website", "impressum", "imprint",
    "company", "product", "pricing", "blog", "news", "login", "founder", "ceo", "cto",
}


def normalize_ascii(name_part: str) -> str:
    """Convert German umlauts & accents into corporate email ASCII (ä->ae, ö->oe, ü->ue, ß->ss)."""
    s = name_part.strip().lower()
    for src, dst in [("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")]:
        s = s.replace(src, dst)
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z]", "", s)


def is_personal_work_email(email: str, domain: str) -> bool:
    """Return True if email belongs to target domain and is NOT a generic role inbox."""
    e = email.strip().lower()
    if "@" not in e:
        return False
    local, dom = e.split("@", 1)
    if domain and dom != domain and not dom.endswith("." + domain):
        return False
    base_local = re.split(r"[._+-]", local)[0]
    if local in ROLE_INBOX_PREFIXES or base_local in ROLE_INBOX_PREFIXES:
        return False
    return 2 <= len(local) <= 32


def _clean_person_name(raw_name: str) -> Optional[str]:
    cleaned = re.sub(r"^(?:Dr\.|Prof\.|Dipl\.-Ing\.|Mr\.|Ms\.|Herr|Frau)\s+", "", raw_name.strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.;:–—-")
    parts = cleaned.split()
    if len(parts) < 2 or len(parts) > 3:
        return None
    for p in parts:
        if p.lower() in NOT_A_PERSON_WORDS or len(p) < 2 or not p[0].isupper():
            return None
    return cleaned


def extract_founders_and_emails_from_html(page_html: str, domain: str, source_label: str) -> Tuple[List[Tuple[str, str]], List[str]]:
    if not page_html:
        return [], []
    cleaned = re.sub(r"<script[^>]*>.*?</script>", " ", page_html, flags=re.I | re.S)
    cleaned = re.sub(r"<style[^>]*>.*?</style>", " ", cleaned, flags=re.I | re.S)
    cleaned = re.sub(r"</(?:p|div|li|br|h[1-6]|tr|td)>", "\n", cleaned, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", cleaned))
    text = re.sub(r"[ \t]+", " ", text)

    deobf = re.sub(r"\s*[\[(]\s*at\s*[\])]\s*", "@", text, flags=re.I)
    raw_emails = EMAIL_RE.findall(page_html) + EMAIL_RE.findall(deobf)
    personal_emails: List[str] = []
    for e in raw_emails:
        low = e.lower().strip(".,;:")
        if is_personal_work_email(low, domain) and low not in personal_emails:
            personal_emails.append(low)

    people: List[Tuple[str, str]] = []
    seen_names = set()

    for m in IMPRESSUM_EXEC_RE.finditer(text):
        role_hint = "Managing Director / Founder" if "impressum" in source_label.lower() else "Founder / Exec"
        for chunk in re.split(r",|\bund\b|\band\b|&", m.group(1)):
            person = _clean_person_name(chunk)
            if person and person.lower() not in seen_names:
                seen_names.add(person.lower())
                people.append((person, role_hint))

    for m in NAME_THEN_ROLE_RE.finditer(text):
        person = _clean_person_name(m.group(1))
        role = m.group(2).strip()
        if person and person.lower() not in seen_names:
            seen_names.add(person.lower())
            people.append((person, role))

    return people[:6], personal_emails[:6]


def infer_email_pattern(observed_emails: List[str]) -> Optional[str]:
    for e in observed_emails:
        local = e.split("@")[0].lower()
        if "." in local:
            parts = local.split(".")
            if len(parts) == 2 and len(parts[0]) == 1 and len(parts[1]) >= 2:
                return "f.last"
            if len(parts) == 2 and len(parts[0]) >= 2 and len(parts[1]) >= 2:
                return "first.last"
        elif "_" in local:
            return "first_last"
        elif local.isalpha() and 2 <= len(local) <= 14:
            return "first"
    return None


def generate_email_candidates(full_name: str, domain: str, preferred_pattern: Optional[str] = None) -> List[str]:
    parts = full_name.strip().split()
    if len(parts) < 2 or not domain:
        return []
    first = normalize_ascii(parts[0])
    last = normalize_ascii(parts[-1])
    if not first or not last:
        return []

    patterns = {
        "first": f"{first}@{domain}",
        "first.last": f"{first}.{last}@{domain}",
        "f.last": f"{first[0]}.{last}@{domain}",
        "flast": f"{first[0]}{last}@{domain}",
        "first_last": f"{first}_{last}@{domain}",
    }
    order = ["first", "first.last", "f.last", "flast"]
    if preferred_pattern and preferred_pattern in patterns:
        order = [preferred_pattern] + [p for p in order if p != preferred_pattern]

    return [patterns[k] for k in order]


def check_mx_via_doh(domain: str, timeout: int = 5) -> Tuple[bool, str]:
    """Verify domain MX records via Cloudflare DNS-over-HTTPS (1.1.1.1)."""
    if not domain or "." not in domain:
        return False, "Invalid Domain"
    try:
        resp = requests.get(
            "https://cloudflare-dns.com/dns-query",
            params={"name": domain, "type": "MX"},
            headers={"Accept": "application/dns-json", "User-Agent": USER_AGENT},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return False, "DNS Lookup Failed"
        answers = resp.json().get("Answer") or []
        mx_hosts = [str(a.get("data", "")).lower() for a in answers if a.get("type") == 15]
        if not mx_hosts:
            return False, "No MX Records"
        joined = " ".join(mx_hosts)
        if "google.com" in joined or "googlemail.com" in joined:
            return True, "Google Workspace"
        if "outlook.com" in joined or "protection.outlook.com" in joined:
            return True, "Microsoft 365"
        if "protonmail" in joined:
            return True, "Proton Mail"
        if "ionos" in joined or "kundenserver" in joined or "strato" in joined or "hetzner" in joined:
            return True, "DACH Mail Host"
        return True, "Custom MX"
    except Exception:
        return False, "DNS Unreachable"


def enrich_contacts_for_account(
    company_name: str,
    company_url: str,
    direct_post_emails: Optional[List[str]] = None,
    max_contacts: int = 3,
) -> Tuple[str, List[ContactCandidate]]:
    direct_post_emails = direct_post_emails or []
    domain = ""
    if company_url:
        parsed = urlparse(company_url if company_url.startswith("http") else f"https://{company_url}")
        domain = parsed.netloc.lower().lstrip("www.")
    if not domain and direct_post_emails:
        cand_dom = direct_post_emails[0].split("@")[1].lower()
        if cand_dom not in {"gmail.com", "outlook.com", "yahoo.com", "proton.me"}:
            domain = cand_dom

    if not domain:
        return "", []

    mx_valid, mx_provider = check_mx_via_doh(domain)
    contacts: List[ContactCandidate] = []
    seen_emails = set()
    observed_personal_emails: List[str] = []
    discovered_people: List[Tuple[str, str]] = []

    for e in direct_post_emails:
        low = e.lower().strip()
        if low not in seen_emails:
            seen_emails.add(low)
            if is_personal_work_email(low, domain):
                observed_personal_emails.append(low)
            contacts.append(
                ContactCandidate(
                    name=low.split("@")[0].replace(".", " ").title(),
                    role="Direct Signal Contact",
                    email=low,
                    confidence="VERIFIED_PUBLIC" if mx_valid else "NO_MX",
                    source="Signal Post",
                    mx_provider=mx_provider,
                    mx_valid=mx_valid,
                )
            )

    base_url = f"https://{domain}"
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9,de;q=0.8"})

    for path in DISCOVERY_PATHS:
        if len(discovered_people) >= 4 and len(observed_personal_emails) >= 2:
            break
        try:
            resp = session.get(urljoin(base_url, path), timeout=5, allow_redirects=True)
            if resp.status_code != 200 or "text/html" not in resp.headers.get("Content-Type", "").lower():
                continue
            people, emails = extract_founders_and_emails_from_html(resp.text[:150000], domain, path or "homepage")
            for p in people:
                if not any(ex[0].lower() == p[0].lower() for ex in discovered_people):
                    discovered_people.append(p)
            for em in emails:
                if em not in observed_personal_emails:
                    observed_personal_emails.append(em)
        except Exception:
            continue

    for em in observed_personal_emails:
        if em not in seen_emails:
            seen_emails.add(em)
            contacts.append(
                ContactCandidate(
                    name=em.split("@")[0].replace(".", " ").title(),
                    role="Executive / Team",
                    email=em,
                    confidence="VERIFIED_PUBLIC" if mx_valid else "NO_MX",
                    source="Company Site / Impressum",
                    mx_provider=mx_provider,
                    mx_valid=mx_valid,
                )
            )

    learned_pattern = infer_email_pattern(observed_personal_emails)
    for pname, prole in discovered_people:
        if len(contacts) >= max_contacts:
            break
        candidates = generate_email_candidates(pname, domain, preferred_pattern=learned_pattern)
        if not candidates or candidates[0] in seen_emails:
            continue
        seen_emails.add(candidates[0])
        conf = "NO_MX" if not mx_valid else ("PATTERN_HIGH" if learned_pattern else "PATTERN_GUESS")
        contacts.append(
            ContactCandidate(
                name=pname,
                role=prole,
                email=candidates[0],
                confidence=conf,
                source=f"Impressum/Team + Pattern ({learned_pattern or 'first@'})",
                mx_provider=mx_provider,
                mx_valid=mx_valid,
                fallback_emails=candidates[1:3],
            )
        )

    rank = {"VERIFIED_PUBLIC": 0, "VERIFIED_API": 1, "PATTERN_HIGH": 2, "PATTERN_GUESS": 3, "NO_MX": 4}
    contacts.sort(key=lambda c: rank.get(c.confidence, 5))
    return domain, contacts[:max_contacts]
