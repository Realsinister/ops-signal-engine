from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from src import __version__
from src.crm import SignalCRM
from src.pipeline import enrich_single_account, run_daily_pipeline
from src.sources.expansion_radar import generate_boolean_radar_links

st.set_page_config(page_title=f"Ops Signal Engine v{__version__}", page_icon="⚡", layout="wide")
st.title(f"⚡ Ops Signal Engine v{__version__}")
st.caption("Autonomous B2B Market, Funding & Expansion Signal Intelligence · Hybrid TF-IDF/Bigram RAG · Cloudflare DoH MX Verification")

crm = SignalCRM(BASE_DIR / "data")

with st.sidebar:
    st.header("Signal Pipeline Controls")
    daily_limit = st.slider("Daily Account Shortlist", 10, 35, 20)
    track_a_pct = st.slider("Track A (Energy/Industrial) %", 20, 80, 60, step=5)
    days_back = st.slider("RSS Funding Lookback (days)", 7, 30, 21)

    if st.button("Run Signal Pipeline", type="primary", use_container_width=True):
        with st.spinner("Ingesting EU funding & expansion feeds, scoring Hybrid RAG ICP, and verifying DoH MX..."):
            res = run_daily_pipeline(BASE_DIR, daily_limit=daily_limit, track_a_ratio=track_a_pct / 100.0, days_back=days_back, verbose=False)
        st.success(f"Shortlisted {res['selected_count']} accounts ({res['newly_added']} new)!")
        st.rerun()

    st.divider()
    st.subheader("Single-Domain Impressum & MX Enricher")
    manual_url = st.text_input("Company Domain URL", placeholder="https://example-tech.de")
    manual_name = st.text_input("Company Name", placeholder="Example Tech")
    manual_note = st.text_input("Signal Context", placeholder="Series A industrial AI automation")
    if st.button("Enrich Account", use_container_width=True) and manual_url.strip():
        acct = enrich_single_account(BASE_DIR, manual_url.strip(), manual_name.strip(), manual_note.strip())
        st.success(f"Enriched {acct.company_name} ({len(acct.contacts)} verified contacts)")
        st.rerun()

df = pd.DataFrame(crm.rows) if crm.rows else pd.DataFrame()
due = crm.get_due_followups()
c1, c2, c3 = st.columns(3)
c1.metric("Tracked Accounts", len(df))
c2.metric("Contacted", int((df["status"] == "CONTACTED").sum()) if len(df) else 0)
c3.metric("Follow-Ups Due", len(due))

if not df.empty:
    st.dataframe(df[["company_name", "track", "icp_score", "stage", "location", "contact_1_name", "contact_1_email", "contact_1_mx", "status"]], use_container_width=True)
else:
    st.info("Click **Run Signal Pipeline** in the sidebar to ingest live DACH & EU B2B signals.")
