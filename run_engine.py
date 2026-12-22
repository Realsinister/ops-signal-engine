#!/usr/bin/env python3
"""
Ops Signal Engine (v0.5.0) — Autonomous B2B Market, Funding & Expansion Signal CLI.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from src import __version__
from src.crm import SignalCRM
from src.pipeline import enrich_single_account, run_daily_pipeline
from src.sources.expansion_radar import generate_boolean_radar_links


def main() -> int:
    parser = argparse.ArgumentParser(description=f"ops-signal-engine v{__version__}")
    parser.add_argument("--version", action="version", version=f"ops-signal-engine v{__version__}")
    parser.add_argument("--limit", type=int, default=20, help="Balanced daily account shortlist size")
    parser.add_argument("--track-a-ratio", type=float, default=0.60, help="Target share of Track A signals")
    parser.add_argument("--days-back", type=int, default=21, help="Days lookback for RSS funding feeds")
    parser.add_argument("--enrich-url", type=str, help="Run Impressum/Team/DoH-MX enrichment on a target domain URL")
    parser.add_argument("--name", type=str, default="", help="Optional company name for --enrich-url")
    parser.add_argument("--note", type=str, default="", help="Optional signal context for --enrich-url")
    parser.add_argument("--followups", action="store_true", help="List Day-4 and Day-9 follow-ups due today")
    parser.add_argument("--mark-contacted", type=str, help="Mark account ID or name as CONTACTED")
    parser.add_argument("--radar-links", action="store_true", help="Print live <24h Boolean signal URLs")

    args = parser.parse_args()
    crm = SignalCRM(BASE_DIR / "data")

    if args.radar_links:
        for s in generate_boolean_radar_links():
            print(f"- {s['label']}\n  {s['url']}\n")
        return 0

    if args.followups:
        due = crm.get_due_followups()
        print(f"Follow-Ups Due Today ({len(due)}):")
        for row, label in due:
            print(f"  - [{row['account_id']}] {row['company_name']} | {row['contact_1_email']} -> {label}")
        return 0

    if args.mark_contacted:
        ok = crm.update_status(args.mark_contacted, "CONTACTED")
        print(f"Marked '{args.mark_contacted}' as CONTACTED." if ok else "Account not found.")
        return 0 if ok else 1

    if args.enrich_url:
        acct = enrich_single_account(BASE_DIR, args.enrich_url, args.name, args.note)
        print(f"{acct.company_name} ({acct.company_domain}) | Score: {acct.icp_score}/100")
        for c in acct.contacts:
            print(f"  - {c.name} ({c.role}) -> {c.email} [{c.confidence} | MX: {c.mx_provider}]")
        return 0

    res = run_daily_pipeline(BASE_DIR, daily_limit=args.limit, track_a_ratio=args.track_a_ratio, days_back=args.days_back)
    print(f"ops-signal-engine v{__version__}: shortlisted {res['selected_count']} accounts ({res['newly_added']} newly added).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
