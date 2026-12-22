from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Tuple

from src.crm import SignalCRM
from src.email_waterfall import enrich_contacts_for_account
from src.models import EnrichedAccount, MarketSignal
from src.rag_matcher import HybridRAGMatcher
from src.sources.funding_radar import fetch_funding_signals
from src.sources.expansion_radar import (
    fetch_arbeitnow_eu_signals,
    fetch_hn_expansion_signals,
    fetch_yc_eu_companies,
)


def _dedupe_signals(signals: List[MarketSignal]) -> List[MarketSignal]:
    seen = set()
    unique: List[MarketSignal] = []
    for s in signals:
        key = s.company_name.strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(s)
    return unique


def run_daily_pipeline(
    base_dir: Path | str,
    daily_limit: int = 20,
    track_a_ratio: float = 0.60,
    days_back: int = 21,
    enrich_pool_size: int = 35,
    verbose: bool = True,
) -> Dict:
    base = Path(base_dir)
    kb_path = base / "config" / "icp_playbook.json"
    data_dir = base / "data"

    matcher = HybridRAGMatcher(kb_path)
    crm = SignalCRM(data_dir)
    already_known = crm.known_company_keys()

    if verbose:
        print("[1/4] Ingesting concurrent DACH/EU funding & expansion feeds...")

    raw_signals: List[MarketSignal] = []
    source_stats: Dict[str, int] = {}

    fetchers = {
        "Funding RSS (DACH/EU)": lambda: fetch_funding_signals(days_back=days_back, max_per_feed=20, resolve_urls=True),
        "HN Algolia Expansion": lambda: fetch_hn_expansion_signals(max_comments=90),
        "Arbeitnow EU API": lambda: fetch_arbeitnow_eu_signals(max_pages=2, max_age_hours=120),
        "YC EU Directory": lambda: fetch_yc_eu_companies(max_results=45),
    }

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(fn): name for name, fn in fetchers.items()}
        for fut in as_completed(futures):
            name = futures[fut]
            try:
                res = fut.result()
                source_stats[name] = len(res)
                raw_signals.extend(res)
            except Exception:
                source_stats[name] = 0

    unique_signals = _dedupe_signals(raw_signals)
    scored_pairs: List[Tuple[MarketSignal, EnrichedAccount]] = []
    for sig in unique_signals:
        if sig.company_name.strip().lower() in already_known:
            continue
        acct = matcher.score_signal(sig)
        if acct is None:
            continue
        if acct.company_domain and acct.company_domain.lower() in already_known:
            continue
        scored_pairs.append((sig, acct))

    scored_pairs.sort(key=lambda x: x[1].icp_score, reverse=True)
    pool_a = [p for p in scored_pairs if p[1].track == "TRACK_A"][: max(int(enrich_pool_size * 0.65), 15)]
    pool_b = [p for p in scored_pairs if p[1].track == "TRACK_B"][: max(int(enrich_pool_size * 0.55), 15)]
    to_enrich = pool_a + pool_b

    enriched_accounts: List[EnrichedAccount] = []

    def _enrich_one(pair: Tuple[MarketSignal, EnrichedAccount]) -> EnrichedAccount:
        sig, acct = pair
        domain, contacts = enrich_contacts_for_account(
            company_name=acct.company_name,
            company_url=acct.company_url,
            direct_post_emails=sig.direct_emails_in_post,
            max_contacts=3,
        )
        if domain and not acct.company_domain:
            acct.company_domain = domain
            acct.company_url = f"https://{domain}"
        acct.contacts = contacts
        return acct

    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(_enrich_one, p) for p in to_enrich]
        for fut in as_completed(futs):
            try:
                enriched_accounts.append(fut.result())
            except Exception:
                continue

    selected = crm.select_balanced_batch(enriched_accounts, daily_limit=daily_limit, track_a_ratio=track_a_ratio)
    newly_added = crm.upsert_accounts(selected)
    brief_path = crm.export_daily_brief(selected)

    return {
        "source_stats": source_stats,
        "raw_count": len(raw_signals),
        "icp_matched_count": len(scored_pairs),
        "enriched_count": len(enriched_accounts),
        "selected_count": len(selected),
        "newly_added": newly_added,
        "brief_path": str(brief_path),
        "crm_path": str(crm.csv_path),
        "selected_accounts": selected,
    }


def enrich_single_account(
    base_dir: Path | str,
    company_url: str,
    company_name: str = "",
    note: str = "",
    trigger_url: str = "",
) -> EnrichedAccount:
    base = Path(base_dir)
    matcher = HybridRAGMatcher(base / "config" / "icp_playbook.json")
    crm = SignalCRM(base / "data")

    clean_url = company_url if company_url.startswith("http") else f"https://{company_url}"
    inferred_name = company_name or clean_url.split("//")[-1].split("/")[0].replace("www.", "").split(".")[0].title()

    sig = MarketSignal(
        source="Manual Signal Input",
        channel="CHANNEL_1_EXPANSION",
        company_name=inferred_name,
        title=note or f"B2B expansion signal @ {inferred_name}",
        summary=note or f"AI workflow automation & operations software {inferred_name} in Europe",
        trigger_url=trigger_url or clean_url,
        company_url=clean_url,
        published_at=datetime.now(timezone.utc).isoformat(),
        location="DACH / EU",
        stage="Active Signal",
    )

    acct = matcher.score_signal(sig)
    if acct is None:
        acct = EnrichedAccount(
            account_id=f"man_{inferred_name.lower()[:6]}",
            discovered_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            company_name=inferred_name,
            company_domain="",
            company_url=clean_url,
            channel="CHANNEL_1_EXPANSION",
            source="Manual Signal Input",
            trigger_title=sig.title,
            trigger_url=sig.trigger_url,
            published_at=sig.published_at,
            location="DACH / EU",
            stage="Active Signal",
            funding_amount="",
            track="TRACK_B",
            track_label="Applied AI Workflows, Document Ops & B2B Automation",
            icp_score=75.0,
            rag_similarity=0.0,
            matched_capabilities=["Deterministic Document-to-SQL & Guardrail Pipelines"],
            recommended_language="EN",
            fact_hooks=[f"Signal Trigger: {sig.title}", "Manual B2B signal", "Solution Alignment: AI Workflow & Data Ops"],
        )

    domain, contacts = enrich_contacts_for_account(inferred_name, clean_url, max_contacts=3)
    acct.company_domain = domain
    acct.contacts = contacts
    crm.upsert_accounts([acct])
    return acct
