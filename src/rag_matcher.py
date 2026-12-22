from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

import numpy as np

from src.models import EnrichedAccount, MarketSignal

TOKEN_RE = re.compile(r"[a-zA-ZäöüßÄÖÜ0-9+#§]{2,}")

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "our", "your", "their", "will", "can", "into", "over",
    "about", "more", "also", "been", "being", "they", "them", "you", "who",
    "der", "die", "das", "und", "mit", "für", "von", "auf", "ist", "sind",
    "ein", "eine", "wir", "ihr", "als", "bei", "aus", "durch", "über", "sich",
}

GERMAN_SIGNAL_WORDS = {
    "und", "für", "mit", "wir", "suchen", "gmbh", "geschäftsführer", "unternehmen",
    "entwickler", "automatisierung", "erneuerbare", "energie", "münchen", "köln",
    "finanzierungsrunde", "sichert", "erhält", "millionen", "standort", "deutschland",
}


def _tokenize(text: str) -> List[str]:
    """Tokenize into unigrams + bigrams so technical phrases ('ai agent', 'energy storage') score accurately."""
    raw = [t.lower() for t in TOKEN_RE.findall(text or "")]
    unigrams = [t for t in raw if t not in STOPWORDS and len(t) >= 2]
    bigrams = [f"{unigrams[i]}_{unigrams[i + 1]}" for i in range(len(unigrams) - 1)]
    return unigrams + bigrams


class HybridRAGMatcher:
    """
    Zero-cost local Hybrid RAG & ICP Scoring Engine (v0.5.0).

    Combines:
    1. Vectorized NumPy TF-IDF + bigram cosine similarity over `config/icp_playbook.json` capability chunks (<10ms).
    2. Weighted lexical domain rubric classifying Track A (Energy/Industrial/ClimateTech)
       vs. Track B (Applied AI Workflows, Document Ops & B2B Automation).
    3. Growth-stage, recency (<24h), and DACH/EU geography weighting.
    """

    def __init__(self, kb_path: Path | str):
        self.kb_path = Path(kb_path)
        with self.kb_path.open("r", encoding="utf-8") as f:
            self.kb: Dict = json.load(f)

        self.capability_chunks: List[Dict] = self.kb.get("capability_chunks", [])
        self._build_vector_index()

    def _build_vector_index(self) -> None:
        docs_tokens = [_tokenize(f"{c['title']} {c['text']}") for c in self.capability_chunks]
        vocab: Dict[str, int] = {}
        df: Counter = Counter()
        for tokens in docs_tokens:
            for tok in set(tokens):
                df[tok] += 1
                if tok not in vocab:
                    vocab[tok] = len(vocab)

        self.vocab = vocab
        n_docs = max(len(docs_tokens), 1)
        self.idf = np.zeros(len(vocab), dtype=np.float64)
        for tok, idx in vocab.items():
            self.idf[idx] = math.log((n_docs + 1) / (df[tok] + 1)) + 1.0

        matrix = np.zeros((n_docs, len(vocab)), dtype=np.float64)
        for row_idx, tokens in enumerate(docs_tokens):
            counts = Counter(tokens)
            for tok, cnt in counts.items():
                col = vocab[tok]
                matrix[row_idx, col] = (1.0 + math.log(cnt)) * self.idf[col]
            norm = np.linalg.norm(matrix[row_idx])
            if norm > 0:
                matrix[row_idx] /= norm
        self.chunk_matrix = matrix

    def retrieve_capabilities(self, query_text: str, top_k: int = 2) -> List[Tuple[Dict, float]]:
        if not self.vocab or not self.capability_chunks:
            return []
        tokens = _tokenize(query_text)
        counts = Counter(tokens)
        q_vec = np.zeros(len(self.vocab), dtype=np.float64)
        for tok, cnt in counts.items():
            col = self.vocab.get(tok)
            if col is not None:
                q_vec[col] = (1.0 + math.log(cnt)) * self.idf[col]
        norm = np.linalg.norm(q_vec)
        if norm == 0:
            return [(self.capability_chunks[0], 0.0)]
        q_vec /= norm
        sims = self.chunk_matrix @ q_vec
        ranked_indices = np.argsort(sims)[::-1][:top_k]
        return [(self.capability_chunks[i], float(sims[i])) for i in ranked_indices]

    def _score_keywords(self, text_lower: str, kw_weights: Dict[str, float]) -> Tuple[float, List[str]]:
        total = 0.0
        hits: List[str] = []
        for kw, weight in kw_weights.items():
            if " " not in kw and "-" not in kw:
                matched = bool(re.search(rf"\b{re.escape(kw)}\b", text_lower))
            else:
                matched = kw in text_lower
            if matched:
                total += weight
                hits.append(kw)
        return total, hits

    def detect_language(self, signal: MarketSignal) -> str:
        text = f"{signal.title} {signal.summary}".lower()
        words = re.findall(r"[a-zäöüß]+", text)
        de_hits = sum(1 for w in words if w in GERMAN_SIGNAL_WORDS)
        if de_hits >= 3 or signal.source.startswith("Deutsche Startups") or signal.source.startswith("Startup Insider"):
            return "DE"
        if signal.company_url and urlparse(signal.company_url).netloc.endswith(".de") and de_hits >= 1:
            return "DE"
        return "EN"

    def _build_fact_hooks(
        self,
        signal: MarketSignal,
        track: str,
        matched_kws: List[str],
        retrieved_chunks: List[Tuple[Dict, float]],
    ) -> List[str]:
        hooks: List[str] = []
        if signal.channel == "CHANNEL_2_FUNDING":
            amt = f" ({signal.funding_amount})" if signal.funding_amount else ""
            loc = f" in {signal.location}" if signal.location else ""
            hooks.append(f"Signal Trigger: {signal.stage}{amt}{loc} — \"{signal.title[:95]}\"")
        else:
            age = signal.age_hours()
            age_str = f" (~{int(age)}h old)" if age is not None and age <= 72 else ""
            hooks.append(f"Signal Trigger: Expansion signal{age_str} via {signal.source} — \"{signal.title[:95]}\"")

        top_kws = ", ".join(matched_kws[:5]) if matched_kws else ("energy/industrial systems" if track == "TRACK_A" else "AI workflow automation")
        hooks.append(f"Technical Overlap: {top_kws}")

        if retrieved_chunks:
            hooks.append(f"Solution Alignment: {retrieved_chunks[0][0]['value_hook']}")
        else:
            hooks.append("Solution Alignment: Automated document-to-SQL & decision pipeline engineering.")
        return hooks

    def score_signal(self, signal: MarketSignal) -> Optional[EnrichedAccount]:
        combined = f"{signal.company_name} {signal.title} {signal.summary} {signal.location} {signal.stage}"
        text_lower = combined.lower()

        for bad in self.kb.get("enterprise_exclude", []):
            if bad.lower() in text_lower:
                return None
        for bad_geo in self.kb.get("geography", {}).get("exclude_regions", []):
            if bad_geo.lower() in text_lower:
                return None

        tracks_cfg = self.kb["tracks"]
        score_a, hits_a = self._score_keywords(text_lower, tracks_cfg["TRACK_A"]["keywords"])
        score_b, hits_b = self._score_keywords(text_lower, tracks_cfg["TRACK_B"]["keywords"])

        if score_a < 2.0 and score_b < 2.5:
            return None

        if score_a >= 3.0 and score_a >= (score_b * 0.8):
            track = "TRACK_A"
            primary_kw_score = score_a + min(score_b * 0.4, 6.0)
            matched_kws = hits_a + [k for k in hits_b if k not in hits_a]
        else:
            track = "TRACK_B"
            primary_kw_score = score_b + min(score_a * 0.3, 4.0)
            matched_kws = hits_b + [k for k in hits_a if k not in hits_b]

        retrieved = self.retrieve_capabilities(combined, top_k=2)
        best_sim = retrieved[0][1] if retrieved else 0.0

        geo_cfg = self.kb.get("geography", {})
        dach_hit = any(g in text_lower for g in geo_cfg.get("priority_dach", []))
        eu_hit = any(g in text_lower for g in geo_cfg.get("eu_remote", []))
        geo_score = 18.0 if dach_hit else (12.0 if eu_hit else 3.0)

        stage_hits = sum(1 for kw in self.kb.get("growth_stage_boost", []) if kw in text_lower)
        stage_score = min(stage_hits * 5.0, 15.0)
        if signal.channel == "CHANNEL_2_FUNDING":
            stage_score = max(stage_score, 10.0)
        if signal.direct_emails_in_post:
            stage_score += 8.0

        age_h = signal.age_hours()
        recency_score = 12.0 if (age_h is not None and age_h <= 24) else (8.0 if (age_h is not None and age_h <= 72) else 4.0)

        domain_component = min(primary_kw_score * 3.0, 42.0)
        rag_component = min(best_sim * 35.0, 15.0)
        composite = min(round(domain_component + rag_component + geo_score + stage_score + recency_score, 1), 100.0)

        domain = ""
        if signal.company_url:
            domain = urlparse(signal.company_url).netloc.lower().lstrip("www.")
        elif signal.direct_emails_in_post:
            dom = signal.direct_emails_in_post[0].split("@")[1]
            if dom not in {"gmail.com", "outlook.com", "yahoo.com", "proton.me"}:
                domain = dom

        acct_key = re.sub(r"[^a-z0-9]", "", signal.company_name.lower()) or domain
        account_id = hashlib.sha1(f"{acct_key}:{domain}:{signal.channel}".encode("utf-8")).hexdigest()[:10]
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        return EnrichedAccount(
            account_id=account_id,
            discovered_date=today,
            company_name=signal.company_name,
            company_domain=domain,
            company_url=signal.company_url or (f"https://{domain}" if domain else ""),
            channel=signal.channel,
            source=signal.source,
            trigger_title=signal.title,
            trigger_url=signal.trigger_url,
            published_at=signal.published_at,
            location=signal.location or ("DACH" if dach_hit else "Europe"),
            stage=signal.stage,
            funding_amount=signal.funding_amount,
            track=track,
            track_label=tracks_cfg[track]["label"],
            icp_score=composite,
            rag_similarity=round(best_sim, 3),
            matched_capabilities=[c["title"] for c, _ in retrieved],
            recommended_language=self.detect_language(signal),
            fact_hooks=self._build_fact_hooks(signal, track, matched_kws, retrieved),
            contacts=[],
            status="NEW",
        )
