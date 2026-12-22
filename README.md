# Ops Signal Engine ⚡ (`ops-signal-engine`)
### *Autonomous B2B Market, Funding & Expansion Signal Intelligence Engine*

![Release](https://img.shields.io/badge/Release-v0.5.0-38BDF8?style=for-the-badge)
![Python](https://img.shields.io/badge/Python-3.10%2B%20%7C%203.13%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![NumPy](https://img.shields.io/badge/Hybrid_RAG-NumPy_TF--IDF-013243?style=for-the-badge&logo=numpy&logoColor=white)
![Streamlit](https://img.shields.io/badge/UI-Streamlit-FF4B4B?style=for-the-badge&logo=streamlit&logoColor=white)
![Tests](https://img.shields.io/badge/PyTest-8%2F8_Passing-10B981?style=for-the-badge)
![License](https://img.shields.io/badge/License-MIT-009688?style=for-the-badge)

---

## 🌟 Overview

**Ops Signal Engine (`v0.5.0`)** is a zero-cost, deterministic-first **B2B Market & Account Signal Intelligence Engine** engineered for **AI Operations, RevOps, and Forward Deployed Solutions teams** operating across DACH and Europe.

Instead of paying EUR 300+/month for black-box enrichment SaaS or blasting LLM-generated outreach that trips enterprise spam gateways, `ops-signal-engine` automates the **80% data-ingestion, ICP scoring, and mail-infrastructure verification pipeline** while intentionally stopping at **3 deterministic factual hooks per account**:

- **Concurrent Multi-Feed Ingestion (`ThreadPoolExecutor`):** Ingests 8 European venture/funding RSS streams (*EU-Startups, Tech.eu, Deutsche Startups, Sifted, Startup Insider, Silicon Allee, TechCrunch*) alongside live technical expansion APIs (*Hacker News Algolia, Arbeitnow EU, YC EU Directory*).
- **Sub-10ms Local Hybrid RAG & ICP Scorer (`src/rag_matcher.py`):** Combines a vectorized **NumPy unigram + bigram TF-IDF cosine-similarity index** over `config/icp_playbook.json` capability chunks with a weighted lexical domain rubric.
- **DACH `/impressum` & Cloudflare DoH MX Waterfall (`src/email_waterfall.py`):** Politely inspects `/impressum`, `/imprint`, `/about`, and `/team` pages to extract `Geschäftsführer` / Founders / CTOs, normalizes German umlauts (`ä -> ae`, `ü -> ue`, `ß -> ss`), strips generic role inboxes (`info@`, `datenschutz@`, `hr@`), and fingerprints corporate mail infrastructure (`Google Workspace` vs. `Microsoft 365`) via **Cloudflare DNS-over-HTTPS (`1.1.1.1`)**.
- **Balanced Multi-Track CRM & SLA State Machine (`src/crm.py`):** Deduplicates accounts across daily runs, enforces configurable vertical track quotas (default `60%` Industrial/Energy Systems · `40%` Horizontal B2B AI Workflows), and surfaces Day-4 / Day-9 follow-up queues.

---

## ⚙️ Architectural Trade-offs & Benchmarks

Why not pipe every raw RSS item straight into an external embedding + LLM API?

| Engineering Dimension | Naive External Embedding + LLM Pipeline | `ops-signal-engine` (`v0.5.0` Hybrid Kernel) |
| :--- | :--- | :--- |
| **Scoring Latency (200 signals)** | `~3.8 – 6.5 s` (network RTT + rate limits) | **`3.4 ms`** (local contiguous NumPy `@` matmul) |
| **Marginal Cost (10,000 signals)** | Recurring token & embedding API spend | **`$0.00`** (zero API keys required) |
| **Technical Acronym Precision** | Dense embeddings often blur short acronyms (`MCP`, `BESS`, `CBAM`) | **Exact whole-word regex + bigram TF-IDF cosine hybrid** |
| **DNS MX Verification** | Requires UDP port-53 / C-extensions (`dnspython`), often blocked on corporate networks | **HTTPS JSON via `1.1.1.1/dns-query`** (`Google Workspace` vs `Microsoft 365` fingerprinting) |
| **Outbound Safety Boundary** | Auto-writes robotic LLM emails that get quarantined by M365 Defender | **Deterministic 3-bullet factual brief** (human writes final plain-text note) |

---

## 🏗️ System Architecture

```mermaid
flowchart TD
    A["Channel 1: Live Technical Expansion APIs (HN Algolia, Arbeitnow EU)"] --> C["Local Hybrid RAG & ICP Scorer (NumPy Unigram+Bigram TF-IDF)"]
    B["Channel 2: DACH/EU Funding Feeds (8 Venture RSS Streams + YC EU)"] --> C
    C -->|"Hard Geo & Agency Exclusions"| X["Discard"]
    C -->|"Top ICP Pool (Balanced Track A / Track B)"| D["Decision-Maker & DoH MX Waterfall"]
    D --> D1["1. Direct Signal Contacts"]
    D --> D2["2. German /impressum & Team Crawl + Umlaut Normalization"]
    D --> D3["3. Pattern Inference + Cloudflare 1.1.1.1 DoH MX Fingerprinting"]
    D1 & D2 & D3 --> E["Persistent CSV Account Store + Daily Markdown Brief + Streamlit UI"]
```

---

## 💻 Sample CLI Execution

```text
$ python run_engine.py --limit 20 --days-back 14
[1/4] Ingesting concurrent DACH/EU funding & expansion feeds...
ops-signal-engine v0.5.0: shortlisted 20 accounts (14 newly added).

$ python run_engine.py --enrich-url https://trawa.de --name "trawa" --note "AI power procurement & BESS optimization"
trawa (trawa.de) | Score: 92.4/100
  - Max Lueddemann (Managing Director / Founder) -> max.lueddemann@trawa.de [PATTERN_HIGH | MX: Google Workspace]
  - David Budde (Managing Director / Founder) -> david.budde@trawa.de [PATTERN_HIGH | MX: Google Workspace]
```

---

## 📂 Repository Structure

```text
ops-signal-engine/
├── config/
│   └── icp_playbook.json        # Customizable 2-track ICP rubric, geo rules & RAG capability chunks
├── src/
│   ├── sources/
│   │   ├── funding_radar.py     # RSS/Atom parser + article outbound homepage resolver
│   │   └── expansion_radar.py   # HN Algolia, Arbeitnow EU & YC EU connectors + Boolean links
│   ├── crm.py                   # Persistent CSV store, 60/40 batch balancer & Day-4/9 SLA engine
│   ├── email_waterfall.py       # /impressum parser, umlaut normalizer & Cloudflare DoH MX verifier
│   ├── models.py                # Typed dataclasses (MarketSignal, ContactCandidate, EnrichedAccount)
│   ├── pipeline.py              # Concurrent ThreadPoolExecutor orchestrator
│   └── rag_matcher.py           # Vectorized NumPy unigram+bigram TF-IDF + lexical ICP scorer
├── tests/
│   └── test_signal_engine.py    # 8 unit tests covering Impressum parsing, umlauts, RAG & CRM SLAs
├── app.py                       # Interactive Streamlit Command Center
├── run_engine.py                # CLI entry point (--version, --limit, --enrich-url, --followups)
└── pyproject.toml               # Package & pytest configuration (v0.5.0)
```

---

## ⚡ Quickstart

```bash
# 1. Install minimal dependencies
pip install -r requirements.txt

# 2. Verify CLI version
python run_engine.py --version

# 3. Run the daily B2B signal & DoH-MX verification pipeline
python run_engine.py --limit 20 --days-back 21

# 4. Launch the interactive Streamlit Command Center
streamlit run app.py

# 5. Run the automated test suite
pytest -v
```

---

## 🔗 Unified `v0.5.0` Systems & AI Operations Suite

Architected by **Yash Gupta** ([@Realsinister](https://github.com/Realsinister) · [LinkedIn](https://www.linkedin.com/in/yashjgupta/)):

- **[`epc-solar-engine` (`v0.5.0`)](https://github.com/Realsinister/epc-solar-engine):** Full-stack PV & BESS Techno-Economic MCDA, 8,760-Hour L3-Cache Vectorized Physics (`34.1M` cells in `461 ms`), and Scope 3 Carbon Decision Platform ([Live Browser Sandbox](https://realsinister.github.io/epc-solar-landing-page/sandbox.html)).
- **`ops-signal-engine` (`v0.5.0`):** Autonomous B2B Market, Funding & Expansion Signal Intelligence Engine *(this repository)*.

---

## 📄 License

Distributed under the **MIT License**. See [`LICENSE`](LICENSE) for details.
