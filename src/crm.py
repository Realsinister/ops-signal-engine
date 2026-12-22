from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from src.models import EnrichedAccount
from src.sources.expansion_radar import generate_boolean_radar_links

CSV_COLUMNS = [
    "account_id", "discovered_date", "company_name", "company_domain", "company_url",
    "track", "icp_score", "rag_similarity", "channel", "source", "stage",
    "funding_amount", "location", "language", "trigger_title", "trigger_url",
    "published_at", "contact_1_name", "contact_1_role", "contact_1_email",
    "contact_1_confidence", "contact_1_mx", "contact_2", "contact_3",
    "matched_capabilities", "fact_hook_1", "fact_hook_2", "fact_hook_3",
    "status", "contacted_date", "notes",
]


class SignalCRM:
    """Persistent CSV Account & Signal Pipeline Store with Day-4/Day-9 follow-up state tracking."""

    def __init__(self, data_dir: Path | str):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.csv_path = self.data_dir / "accounts_crm.csv"
        self.rows: List[Dict[str, str]] = self._load_csv()

    def _load_csv(self) -> List[Dict[str, str]]:
        if not self.csv_path.exists():
            return []
        with self.csv_path.open("r", encoding="utf-8", newline="") as f:
            return [dict(r) for r in csv.DictReader(f)]

    def save(self) -> None:
        with self.csv_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
            writer.writeheader()
            for row in self.rows:
                writer.writerow(row)

    def known_company_keys(self) -> set:
        keys = set()
        for r in self.rows:
            if r.get("company_domain"):
                keys.add(r["company_domain"].strip().lower())
            if r.get("company_name"):
                keys.add(r["company_name"].strip().lower())
        return keys

    def upsert_accounts(self, accounts: List[EnrichedAccount]) -> int:
        existing = self.known_company_keys()
        added = 0
        for acct in accounts:
            dom_key = acct.company_domain.strip().lower()
            name_key = acct.company_name.strip().lower()
            if (dom_key and dom_key in existing) or (name_key and name_key in existing):
                continue
            self.rows.append({k: str(v) for k, v in acct.to_flat_dict().items()})
            if dom_key:
                existing.add(dom_key)
            if name_key:
                existing.add(name_key)
            added += 1
        self.save()
        return added

    def update_status(self, account_id_or_company: str, new_status: str, notes: str = "") -> bool:
        valid = {"NEW", "CONTACTED", "FOLLOWUP_1", "FOLLOWUP_2", "REPLIED", "QUALIFIED", "BOUNCED", "SKIPPED"}
        status_up = new_status.strip().upper()
        if status_up not in valid:
            raise ValueError(f"Invalid status '{new_status}'. Choose from: {sorted(valid)}")

        target = account_id_or_company.strip().lower()
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        for r in self.rows:
            if r.get("account_id", "").lower() == target or r.get("company_name", "").lower() == target:
                r["status"] = status_up
                if status_up == "CONTACTED" and not r.get("contacted_date"):
                    r["contacted_date"] = today
                if notes:
                    existing_notes = r.get("notes", "").strip()
                    r["notes"] = f"{existing_notes} | {notes}".strip(" |")
                self.save()
                return True
        return False

    def get_due_followups(self, followup_1_days: int = 4, followup_2_days: int = 9, as_of: Optional[datetime] = None) -> List[Tuple[Dict[str, str], str]]:
        now = as_of or datetime.now(timezone.utc)
        due: List[Tuple[Dict[str, str], str]] = []
        for r in self.rows:
            status = r.get("status", "")
            sent_raw = r.get("contacted_date", "").strip()
            if not sent_raw or status not in {"CONTACTED", "FOLLOWUP_1"}:
                continue
            try:
                sent_dt = datetime.strptime(sent_raw, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            elapsed = (now.date() - sent_dt.date()).days
            if status == "CONTACTED" and elapsed >= followup_1_days:
                due.append((r, f"Follow-Up #1 (Day {elapsed})"))
            elif status == "FOLLOWUP_1" and elapsed >= followup_2_days:
                due.append((r, f"Follow-Up #2 Final Check-In (Day {elapsed})"))
        return due

    @staticmethod
    def select_balanced_batch(
        accounts: List[EnrichedAccount],
        daily_limit: int = 20,
        track_a_ratio: float = 0.60,
    ) -> List[EnrichedAccount]:
        def sort_key(acct: EnrichedAccount) -> Tuple[int, float]:
            p = acct.primary_contact()
            email_rank = 0
            if p and p.confidence in {"VERIFIED_PUBLIC", "VERIFIED_API"}:
                email_rank = 3
            elif p and p.confidence == "PATTERN_HIGH":
                email_rank = 2
            elif p and p.confidence == "PATTERN_GUESS":
                email_rank = 1
            return (email_rank, acct.icp_score)

        track_a = sorted([a for a in accounts if a.track == "TRACK_A"], key=sort_key, reverse=True)
        track_b = sorted([a for a in accounts if a.track == "TRACK_B"], key=sort_key, reverse=True)

        target_a = int(round(daily_limit * track_a_ratio))
        target_b = daily_limit - target_a

        selected_a = track_a[:target_a]
        selected_b = track_b[:target_b]

        remaining = daily_limit - (len(selected_a) + len(selected_b))
        if remaining > 0:
            leftovers = track_a[target_a:] + track_b[target_b:]
            leftovers.sort(key=sort_key, reverse=True)
            selected = selected_a + selected_b + leftovers[:remaining]
        else:
            selected = selected_a + selected_b

        selected.sort(key=lambda a: (0 if a.channel == "CHANNEL_1_EXPANSION" else 1, -a.icp_score))
        return selected

    def export_daily_brief(self, selected: List[EnrichedAccount], date_str: Optional[str] = None) -> Path:
        day = date_str or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        out_path = self.data_dir / f"daily_signals_{day}.md"
        due_followups = self.get_due_followups()

        lines: List[str] = [
            f"# Ops Signal Engine v0.5.0 — Daily Account Intelligence Brief ({day})",
            "",
            f"- **Shortlisted Accounts:** {len(selected)}",
            f"- **Follow-Ups Due Today:** {len(due_followups)}",
            "",
            "## 1. Live `<24h` Boolean Signal Links",
        ]
        for s in generate_boolean_radar_links():
            lines.append(f"- [{s['label']}]({s['url']})")
        lines.append("\n## 2. Ranked & Verified B2B Signal Targets\n")

        for idx, acct in enumerate(selected, start=1):
            lines.append(f"### {idx}. {acct.company_name} — `{acct.track_label}` · Score **{acct.icp_score}/100** (RAG `{acct.rag_similarity}`)")
            lines.append(f"- **Signal:** {acct.source} | **Stage:** {acct.stage} {acct.funding_amount} | **Location:** {acct.location} | **Lang:** `{acct.recommended_language}`")
            if acct.contacts:
                for c in acct.contacts:
                    lines.append(f"  - **{c.name}** ({c.role}) — `{c.email}` [{c.confidence} | MX: `{c.mx_provider}`]")
            for h in acct.fact_hooks:
                lines.append(f"  - {h}")
            lines.append("")

        out_path.write_text("\n".join(lines), encoding="utf-8")
        return out_path
