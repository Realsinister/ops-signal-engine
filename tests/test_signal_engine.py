from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src import __version__
from src.crm import SignalCRM
from src.email_waterfall import (
    extract_founders_and_emails_from_html,
    generate_email_candidates,
    infer_email_pattern,
    is_personal_work_email,
    normalize_ascii,
)
from src.models import ContactCandidate, MarketSignal
from src.rag_matcher import HybridRAGMatcher
from src.sources.funding_radar import extract_company_name_from_headline

KB_PATH = Path(__file__).resolve().parent.parent / "config" / "icp_playbook.json"


def test_engine_version_is_0_5_0():
    assert __version__ == "0.5.0"


def test_german_umlaut_email_normalization():
    assert normalize_ascii("Lüddemann") == "lueddemann"
    assert normalize_ascii("Groß") == "gross"
    cands = generate_email_candidates("Max Lüddemann", "trawa.de", preferred_pattern="first.last")
    assert cands[0] == "max.lueddemann@trawa.de"
    assert "max@trawa.de" in cands


def test_role_inbox_filtering():
    assert not is_personal_work_email("info@startup.de", "startup.de")
    assert not is_personal_work_email("datenschutz@startup.de", "startup.de")
    assert not is_personal_work_email("jobs@startup.de", "startup.de")
    assert is_personal_work_email("felix@startup.de", "startup.de")


def test_german_impressum_executive_extraction():
    sample_html = """
    <html><body>
      <h1>Impressum</h1>
      <p>Angaben gemäß § 5 TMG: GridFlow AI GmbH</p>
      <p>Vertreten durch die Geschäftsführer: Dr. Lukas Müller und Anna Schäfer</p>
      <p>Kontakt: info@gridflow.de | lukas.mueller@gridflow.de</p>
    </body></html>
    """
    people, emails = extract_founders_and_emails_from_html(sample_html, "gridflow.de", "/impressum")
    names = [p[0] for p in people]
    assert "Lukas Müller" in names
    assert "Anna Schäfer" in names
    assert emails == ["lukas.mueller@gridflow.de"]
    assert infer_email_pattern(emails) == "first.last"


def test_funding_headline_company_extraction():
    assert extract_company_name_from_headline("Berlin-based Trawa raises €10M Seed round for industrial energy") == "Trawa"
    assert extract_company_name_from_headline("Parsewise: £4.2M Pre-Seed for verifiable document AI") == "Parsewise"


def test_hybrid_rag_track_a_and_track_b_classification():
    matcher = HybridRAGMatcher(KB_PATH)

    sig_energy = MarketSignal(
        source="EU-Startups RSS",
        channel="CHANNEL_2_FUNDING",
        company_name="VoltGrid",
        title="Munich-based VoltGrid raises €6M Seed for BESS energy storage and solar LCOE optimization",
        summary="Building battery storage dispatch and CBAM carbon analytics in Germany.",
        trigger_url="https://example.com/news",
        company_url="https://voltgrid.de",
        published_at=datetime.now(timezone.utc).isoformat(),
        location="Munich, Germany",
        stage="Seed",
        funding_amount="€6M",
    )
    acct_a = matcher.score_signal(sig_energy)
    assert acct_a is not None
    assert acct_a.track == "TRACK_A"
    assert acct_a.icp_score >= 60.0

    sig_ai = MarketSignal(
        source="HN Algolia Signal",
        channel="CHANNEL_1_EXPANSION",
        company_name="DocFlowAI",
        title="DocFlowAI | Berlin / Remote EU | Hiring AI Operations & FastAPI Workflow Engineer",
        summary="Building multi-agent RAG pipelines, unstructured PDF extraction, and PostgreSQL automations.",
        trigger_url="https://news.ycombinator.com/item?id=1",
        company_url="https://docflow.ai",
        published_at=datetime.now(timezone.utc).isoformat(),
        location="Berlin",
        stage="Active Tech Expansion",
    )
    acct_b = matcher.score_signal(sig_ai)
    assert acct_b is not None
    assert acct_b.track == "TRACK_B"
    assert len(acct_b.matched_capabilities) >= 1


def test_hard_exclusion_of_staffing_and_us_only():
    matcher = HybridRAGMatcher(KB_PATH)
    us_only = MarketSignal(
        source="HN",
        channel="CHANNEL_1_EXPANSION",
        company_name="BayAgents",
        title="AI Agent Engineer (US Citizens Only - SF Bay Area Only)",
        summary="FastAPI and LLM workflow automation.",
        trigger_url="https://example.com",
    )
    assert matcher.score_signal(us_only) is None


def test_crm_deduplication_balanced_batch_and_followups(tmp_path):
    matcher = HybridRAGMatcher(KB_PATH)
    crm = SignalCRM(tmp_path)

    accts = []
    for i in range(6):
        s = MarketSignal(
            source="RSS",
            channel="CHANNEL_2_FUNDING",
            company_name=f"SolarGrid{i}",
            title=f"SolarGrid{i} raises €4M Seed for BESS battery storage in Berlin",
            summary="Solar PV and grid decarbonization.",
            trigger_url="https://example.com",
            company_url=f"https://solargrid{i}.de",
        )
        a = matcher.score_signal(s)
        a.contacts = [ContactCandidate("Max Mustermann", "CEO", f"max@solargrid{i}.de", "VERIFIED_PUBLIC", "Impressum", "Google Workspace", True)]
        accts.append(a)

    for j in range(4):
        s = MarketSignal(
            source="HN",
            channel="CHANNEL_1_EXPANSION",
            company_name=f"AgentOps{j}",
            title=f"AgentOps{j} hiring FastAPI RAG multi-agent workflow engineer in Munich",
            summary="Unstructured PDF extraction to PostgreSQL.",
            trigger_url="https://example.com",
            company_url=f"https://agentops{j}.ai",
        )
        b = matcher.score_signal(s)
        b.contacts = [ContactCandidate("Anna Weber", "CTO", f"anna@agentops{j}.ai", "PATTERN_HIGH", "Team", "Microsoft 365", True)]
        accts.append(b)

    batch = crm.select_balanced_batch(accts, daily_limit=5, track_a_ratio=0.60)
    assert len(batch) == 5
    assert sum(1 for x in batch if x.track == "TRACK_A") == 3
    assert sum(1 for x in batch if x.track == "TRACK_B") == 2

    added_1 = crm.upsert_accounts(batch)
    added_2 = crm.upsert_accounts(batch)
    assert added_1 == 5
    assert added_2 == 0  # Deduplicated!

    first_id = batch[0].account_id
    crm.update_status(first_id, "CONTACTED")
    future_day_5 = datetime.now(timezone.utc) + timedelta(days=5)
    due = crm.get_due_followups(as_of=future_day_5)
    assert len(due) == 1
    assert "Follow-Up #1" in due[0][1]
