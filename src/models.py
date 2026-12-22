from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import List, Optional, Dict, Any


@dataclass
class MarketSignal:
    """Raw B2B funding announcement or technical expansion signal discovered from a feed."""
    source: str
    channel: str                     # "CHANNEL_1_EXPANSION" or "CHANNEL_2_FUNDING"
    company_name: str
    title: str
    summary: str
    trigger_url: str
    company_url: str = ""
    published_at: str = ""
    location: str = ""
    stage: str = ""
    funding_amount: str = ""
    direct_emails_in_post: List[str] = field(default_factory=list)
    remote_or_region_hint: str = ""

    def age_hours(self) -> Optional[float]:
        if not self.published_at:
            return None
        try:
            dt = datetime.fromisoformat(self.published_at.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            delta = datetime.now(timezone.utc) - dt
            return round(max(delta.total_seconds() / 3600.0, 0.0), 1)
        except Exception:
            return None


@dataclass
class ContactCandidate:
    """Decision-maker discovered via German Impressum, Team page, GitHub org, or signal text."""
    name: str
    role: str
    email: str
    confidence: str                  # VERIFIED_PUBLIC, VERIFIED_API, PATTERN_HIGH, PATTERN_GUESS, NO_MX
    source: str
    mx_provider: str = ""            # Google Workspace, Microsoft 365, Proton Mail, Custom MX
    mx_valid: bool = False
    fallback_emails: List[str] = field(default_factory=list)


@dataclass
class EnrichedAccount:
    """Scored & enriched B2B account signal ready for human operator review."""
    account_id: str
    discovered_date: str
    company_name: str
    company_domain: str
    company_url: str
    channel: str
    source: str
    trigger_title: str
    trigger_url: str
    published_at: str
    location: str
    stage: str
    funding_amount: str
    track: str                       # TRACK_A or TRACK_B
    track_label: str
    icp_score: float                 # 0-100 composite ICP score
    rag_similarity: float            # 0-1 cosine similarity to best capability chunk
    matched_capabilities: List[str]
    recommended_language: str        # "EN" or "DE"
    fact_hooks: List[str]            # 3 deterministic factual context bullets
    contacts: List[ContactCandidate] = field(default_factory=list)
    status: str = "NEW"              # NEW, CONTACTED, FOLLOWUP_1, FOLLOWUP_2, REPLIED, QUALIFIED, BOUNCED, SKIPPED
    contacted_date: str = ""
    notes: str = ""

    def primary_contact(self) -> Optional[ContactCandidate]:
        return self.contacts[0] if self.contacts else None

    def to_flat_dict(self) -> Dict[str, Any]:
        primary = self.primary_contact()
        secondary = self.contacts[1] if len(self.contacts) > 1 else None
        tertiary = self.contacts[2] if len(self.contacts) > 2 else None
        return {
            "account_id": self.account_id,
            "discovered_date": self.discovered_date,
            "company_name": self.company_name,
            "company_domain": self.company_domain,
            "company_url": self.company_url,
            "track": self.track,
            "icp_score": round(self.icp_score, 1),
            "rag_similarity": round(self.rag_similarity, 3),
            "channel": self.channel,
            "source": self.source,
            "stage": self.stage,
            "funding_amount": self.funding_amount,
            "location": self.location,
            "language": self.recommended_language,
            "trigger_title": self.trigger_title,
            "trigger_url": self.trigger_url,
            "published_at": self.published_at,
            "contact_1_name": primary.name if primary else "",
            "contact_1_role": primary.role if primary else "",
            "contact_1_email": primary.email if primary else "",
            "contact_1_confidence": primary.confidence if primary else "NONE",
            "contact_1_mx": primary.mx_provider if primary else "",
            "contact_2": f"{secondary.name} ({secondary.role}) <{secondary.email}>" if secondary else "",
            "contact_3": f"{tertiary.name} ({tertiary.role}) <{tertiary.email}>" if tertiary else "",
            "matched_capabilities": " | ".join(self.matched_capabilities),
            "fact_hook_1": self.fact_hooks[0] if len(self.fact_hooks) > 0 else "",
            "fact_hook_2": self.fact_hooks[1] if len(self.fact_hooks) > 1 else "",
            "fact_hook_3": self.fact_hooks[2] if len(self.fact_hooks) > 2 else "",
            "status": self.status,
            "contacted_date": self.contacted_date,
            "notes": self.notes,
        }

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
