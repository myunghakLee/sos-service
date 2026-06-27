"""법령 RAG 검색기.

대상 코퍼스: 법제처 국가법령정보센터 법령 조문 (legal_documents.jsonl, ~11k건).
방식: BM25 (순수 Python, GPU/임베딩 모델 미사용 — 구현계획서 §8-1 합의).

한국어 토크나이저는 외부 형태소 분석기 없이도 동작하도록
'공백/구두점 분리 + 한글 음절 bigram' 혼합 방식을 쓴다. 법령 검색에서
조사·어미 변형에 어느 정도 강건하다.
"""
from __future__ import annotations

import json
import math
import pickle
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from . import config

_TOKEN_RE = re.compile(r"[0-9A-Za-z]+|[가-힣]+")
_HANGUL_RUN = re.compile(r"[가-힣]{2,}")


def tokenize(text: str) -> List[str]:
    """단어 토큰 + 한글 bigram 혼합."""
    text = text.lower()
    tokens: List[str] = _TOKEN_RE.findall(text)
    # 한글 연속 음절은 bigram 으로 추가 분해 (부분 매칭 강화)
    for run in _HANGUL_RUN.findall(text):
        for i in range(len(run) - 1):
            tokens.append(run[i : i + 2])
    return tokens


@dataclass
class Doc:
    id: str
    title: str
    text: str
    topic: List[str]
    source_name: str
    source_url: str
    legal_basis: List[str]


@dataclass
class BM25Index:
    docs: List[Doc]
    doc_tokens: List[List[str]]
    df: Dict[str, int]
    doc_len: List[int]
    avgdl: float
    n: int
    k1: float = 1.5
    b: float = 0.75
    _tf: List[Counter] = field(default_factory=list)

    def search(
        self, query: str, top_k: int = 5, topics: Optional[List[str]] = None
    ) -> List[Dict]:
        q_tokens = [t for t in tokenize(query) if t in self.df]
        if not q_tokens:
            return []
        idf: Dict[str, float] = {}
        for t in set(q_tokens):
            n_t = self.df[t]
            idf[t] = math.log(1 + (self.n - n_t + 0.5) / (n_t + 0.5))
        topic_set = set(topics) if topics else None
        scored: List[tuple] = []
        for i, doc in enumerate(self.docs):
            if topic_set and not (topic_set & set(doc.topic)):
                continue
            tf = self._tf[i]
            dl = self.doc_len[i]
            score = 0.0
            for t in q_tokens:
                f = tf.get(t, 0)
                if f == 0:
                    continue
                denom = f + self.k1 * (1 - self.b + self.b * dl / self.avgdl)
                score += idf[t] * (f * (self.k1 + 1)) / denom
            if score > 0:
                scored.append((score, i))
        scored.sort(reverse=True)
        results = []
        for score, i in scored[:top_k]:
            d = self.docs[i]
            results.append(
                {
                    "id": d.id,
                    "title": d.title,
                    "text": d.text,
                    "topic": d.topic,
                    "source_name": d.source_name,
                    "source_url": d.source_url,
                    "legal_basis": d.legal_basis,
                    "score": round(score, 4),
                }
            )
        return results


def build_index(corpus_path: Optional[Path] = None) -> BM25Index:
    corpus_path = corpus_path or config.LEGAL_CORPUS_PATH
    docs: List[Doc] = []
    doc_tokens: List[List[str]] = []
    tfs: List[Counter] = []
    df: Counter = Counter()
    doc_len: List[int] = []

    with open(corpus_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            title = rec.get("title") or ""
            text = rec.get("text") or ""
            # title 을 본문에 가중 (조문 제목 매칭 강화)
            tokens = tokenize(title + " " + title + " " + text)
            if not tokens:
                continue
            doc = Doc(
                id=rec.get("id", ""),
                title=title,
                text=text,
                topic=rec.get("topic") or [],
                source_name=rec.get("source_name") or "",
                source_url=rec.get("source_url") or "",
                legal_basis=rec.get("legal_basis") or [],
            )
            docs.append(doc)
            doc_tokens.append(tokens)
            tf = Counter(tokens)
            tfs.append(tf)
            doc_len.append(len(tokens))
            for t in tf.keys():
                df[t] += 1

    n = len(docs)
    avgdl = (sum(doc_len) / n) if n else 0.0
    idx = BM25Index(
        docs=docs,
        doc_tokens=doc_tokens,
        df=dict(df),
        doc_len=doc_len,
        avgdl=avgdl,
        n=n,
        _tf=tfs,
    )
    return idx


def save_index(idx: BM25Index, path: Optional[Path] = None) -> Path:
    path = path or config.RAG_INDEX_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    # doc_tokens 는 검색에 불필요하므로 직렬화에서 제외해 용량 절약
    slim = BM25Index(
        docs=idx.docs,
        doc_tokens=[],
        df=idx.df,
        doc_len=idx.doc_len,
        avgdl=idx.avgdl,
        n=idx.n,
        k1=idx.k1,
        b=idx.b,
        _tf=idx._tf,
    )
    with open(path, "wb") as f:
        pickle.dump(slim, f, protocol=pickle.HIGHEST_PROTOCOL)
    return path


_index: Optional[BM25Index] = None


def load_index(path: Optional[Path] = None) -> BM25Index:
    path = path or config.RAG_INDEX_PATH
    with open(path, "rb") as f:
        return pickle.load(f)


def get_index() -> BM25Index:
    """캐시된 인덱스 반환. 없으면 디스크에서 로드, 그것도 없으면 빌드+저장."""
    global _index
    if _index is not None:
        return _index
    if config.RAG_INDEX_PATH.exists():
        _index = load_index()
    else:
        _index = build_index()
        save_index(_index)
    return _index


def warmup() -> None:
    """Prefer the unified hybrid retriever; fall back to the legacy BM25 index."""
    from . import unified_rag

    if unified_rag.warmup():
        return
    get_index()


def search(query: str, top_k: int = 5, topics: Optional[List[str]] = None) -> List[Dict]:
    from . import unified_rag

    unified_results = unified_rag.search_legal(query, top_k=top_k, topics=topics)
    if unified_results:
        return unified_results
    # When the unified retriever is loaded, an empty result is more honest than the
    # legacy BM25 index (a strict subset corpus) returning topically unrelated statutes.
    if unified_rag.get_retriever() is not None:
        return []
    return get_index().search(query, top_k=top_k, topics=topics)
