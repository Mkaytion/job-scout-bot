"""Pure-Python Okapi BM25 skill ranker + Rocchio relevance feedback booster (zero external ML deps)."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

_TOKEN_RE = re.compile(r"[a-z0-9à-ỹäöå+#/]{2,}")
_STOPWORDS = {
    "the", "and", "for", "with", "you", "your", "our", "are", "will", "that", "this",
    "from", "have", "has", "been", "not", "all", "can", "into", "about", "more", "work",
    "team", "role", "position", "company", "job", "we", "in", "on", "of", "to", "at", "as",
    "by", "or", "be", "is", "an", "it", "us", "ja", "tai", "sekä", "että", "kun",
    "của", "và", "các", "cho", "tại", "với", "trong", "là", "được", "có",
}


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS]


class BM25SkillScorer:
    """Okapi BM25 scorer with IDF weighting, TF saturation, and length normalization."""

    def __init__(self, corpus_texts: list[str] | None = None, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.doc_count = 0
        self.avg_dl = 120.0
        self.df: Counter[str] = Counter()

        if corpus_texts:
            self.fit(corpus_texts)

    def fit(self, corpus_texts: list[str]) -> None:
        self.doc_count = len(corpus_texts)
        if self.doc_count == 0:
            self.avg_dl = 120.0
            self.df = Counter()
            return
        total_len = 0
        df: Counter[str] = Counter()
        for text in corpus_texts:
            toks = tokenize(text)
            total_len += len(toks)
            df.update(set(toks))
        self.avg_dl = max(20.0, total_len / self.doc_count)
        self.df = df

    def idf(self, term: str) -> float:
        if self.doc_count == 0:
            # Smooth default IDF when scoring a standalone job without a batch corpus
            return 1.5
        n_q = self.df.get(term, 0)
        return math.log(1.0 + (self.doc_count - n_q + 0.5) / (n_q + 0.5))

    def score_terms(self, doc_text: str, weighted_terms: dict[str, float]) -> float:
        """Compute Okapi BM25 relevance of `doc_text` for weighted query terms."""
        tokens = tokenize(doc_text)
        if not tokens or not weighted_terms:
            return 0.0

        dl = len(tokens)
        tf_counts = Counter(tokens)
        doc_lower = doc_text.lower()
        total = 0.0

        for phrase, weight in weighted_terms.items():
            p_lower = phrase.strip().lower()
            if not p_lower:
                continue
            if " " in p_lower:
                # Multi-word skill phrase (e.g., "solidworks", "cloud security", "burp suite")
                freq = doc_lower.count(p_lower)
                if freq <= 0:
                    continue
                sub_toks = tokenize(p_lower)
                phrase_idf = sum(self.idf(t) for t in sub_toks) / max(1, len(sub_toks))
            else:
                freq = tf_counts.get(p_lower, 0)
                if freq <= 0:
                    continue
                phrase_idf = self.idf(p_lower)

            denom = freq + self.k1 * (1.0 - self.b + self.b * (dl / self.avg_dl))
            bm25_term = phrase_idf * ((freq * (self.k1 + 1.0)) / max(1e-9, denom))
            total += weight * bm25_term

        return total


class RocchioFeedbackBooster:
    """Classic Rocchio relevance feedback built directly from 👍 (+1) / 👎 (-1) Discord clicks.

    Adjusts scores in [-max_adjustment, +max_adjustment] based on cosine similarity to the
    liked-jobs centroid minus the disliked-jobs centroid. Works cleanly with as few as 1-5 clicks.
    """

    def __init__(
        self,
        feedback_rows: list[dict[str, Any]] | None = None,
        alpha: float = 1.0,
        beta: float = 0.85,
        max_adjustment: int = 15,
    ) -> None:
        self.alpha = alpha
        self.beta = beta
        self.max_adjustment = max_adjustment
        self.df: Counter[str] = Counter()
        self.num_feedback = 0
        self.liked_centroid: dict[str, float] = {}
        self.disliked_centroid: dict[str, float] = {}

        if feedback_rows:
            self.fit(feedback_rows)

    @staticmethod
    def _row_to_text(row: dict[str, Any]) -> str:
        parts = [
            str(row.get("title") or ""),
            str(row.get("company") or ""),
            str(row.get("track") or ""),
            str(row.get("location") or ""),
            str(row.get("description_snippet") or ""),
        ]
        return " ".join(p for p in parts if p)

    def _tfidf_vector(self, text: str) -> dict[str, float]:
        tokens = tokenize(text)
        if not tokens:
            return {}
        counts = Counter(tokens)
        vec: dict[str, float] = {}
        n_docs = max(1, self.num_feedback)
        for tok, cnt in counts.items():
            tf = 1.0 + math.log(cnt)
            idf = math.log((n_docs + 1.0) / (self.df.get(tok, 0) + 1.0)) + 1.0
            vec[tok] = tf * idf
        return self._l2_normalize(vec)

    @staticmethod
    def _l2_normalize(vec: dict[str, float]) -> dict[str, float]:
        norm = math.sqrt(sum(v * v for v in vec.values()))
        if norm <= 1e-12:
            return {}
        return {k: v / norm for k, v in vec.items()}

    @staticmethod
    def _cosine(a: dict[str, float], b: dict[str, float]) -> float:
        if not a or not b:
            return 0.0
        if len(a) > len(b):
            a, b = b, a
        return sum(val * b.get(k, 0.0) for k, val in a.items())

    @classmethod
    def _mean_centroid(cls, vectors: list[dict[str, float]]) -> dict[str, float]:
        if not vectors:
            return {}
        acc: dict[str, float] = {}
        for vec in vectors:
            for k, v in vec.items():
                acc[k] = acc.get(k, 0.0) + v
        inv = 1.0 / len(vectors)
        return cls._l2_normalize({k: v * inv for k, v in acc.items()})

    def fit(self, feedback_rows: list[dict[str, Any]]) -> None:
        self.num_feedback = len(feedback_rows)
        self.df = Counter()
        if not feedback_rows:
            self.liked_centroid = {}
            self.disliked_centroid = {}
            return

        texts = [self._row_to_text(r) for r in feedback_rows]
        for txt in texts:
            self.df.update(set(tokenize(txt)))

        liked_vecs: list[dict[str, float]] = []
        disliked_vecs: list[dict[str, float]] = []
        for row, txt in zip(feedback_rows, texts, strict=False):
            label = int(row.get("label", 0))
            if label == 0:
                # Logistics/timing dismissals (label=0) do not penalize the role's domain or company
                continue
            vec = self._tfidf_vector(txt)
            if not vec:
                continue
            if label > 0:
                liked_vecs.append(vec)
            else:
                disliked_vecs.append(vec)

        self.liked_centroid = self._mean_centroid(liked_vecs)
        self.disliked_centroid = self._mean_centroid(disliked_vecs)

    def score_adjustment(self, job_text: str) -> int:
        """Return integer score nudge in [-max_adjustment, +max_adjustment]."""
        if not self.liked_centroid and not self.disliked_centroid:
            return 0
        vec = self._tfidf_vector(job_text)
        if not vec:
            return 0
        sim_pos = self._cosine(vec, self.liked_centroid)
        sim_neg = self._cosine(vec, self.disliked_centroid)
        delta = (self.alpha * sim_pos) - (self.beta * sim_neg)
        # Scale smoothly; strong cosine match (~0.45+) approaches full ±max_adjustment
        scaled = round(delta * (self.max_adjustment / 0.45))
        return max(-self.max_adjustment, min(self.max_adjustment, scaled))
