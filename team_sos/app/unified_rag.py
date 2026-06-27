"""Adapter for the DocumentParser unified corpus.

The app historically expected separate legal/casebook BM25 indexes with small
dict result schemas. The unified corpus already contains dense FAISS vectors,
BM25 sparse retrieval, normalized metadata, raw source paths, and case-law
cross-links. This module keeps the public app schemas stable while allowing the
runtime to use the richer hybrid retriever first.
"""
from __future__ import annotations

import json
import pickle
import re
import sys
import math
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from . import config

_retriever: Any = None
_load_error: Optional[str] = None
_chunk_offsets: Optional[Dict[str, int]] = None
_statute_title_cache: Optional[List[tuple[str, str, str, str]]] = None
_TOKEN_RE = re.compile(r"[0-9A-Za-z]+|[가-힣]+")
_HANGUL_RUN = re.compile(r"[가-힣]{2,}")
_TITLE_MATCH_STOPWORDS = {
    "거래",
    "물건",
    "피해",
    "피해자",
    "지원",
    "신고",
    "처리",
    "업무",
    "제한",
    "책임",
    "정보",
    "제공",
    "확인",
    "폐업",
    "환급",
    "금지",
    "보호",
    "관리",
}


def enabled() -> bool:
    return bool(config.UNIFIED_RAG_ENABLED and config.UNIFIED_RAG_BASE_PATH.exists())


def load_error() -> Optional[str]:
    return _load_error


def get_retriever() -> Any:
    """Return the singleton unified retriever, or None if unavailable."""
    global _retriever, _load_error
    if _retriever is not None:
        return _retriever
    if not enabled():
        return None

    try:
        base = config.UNIFIED_RAG_BASE_PATH
        base_str = str(base)
        if base_str not in sys.path:
            sys.path.insert(0, base_str)
        from rag_retrieve import Retriever  # type: ignore

        _retriever = Retriever(base_dir=base)
        _load_error = None
        return _retriever
    except Exception as exc:  # noqa: BLE001 - fallback is handled by callers.
        _load_error = f"{type(exc).__name__}: {exc}"
        _retriever = None
        return None


def warmup() -> bool:
    """Eagerly pay the retrieval cold-start cost at boot instead of on the first user query.

    Loading the retriever, building the 1.3GB chunk-offset map, and the first bge-m3
    encode together took ~10s+ on the first request. Doing it here keeps the first
    real query as fast as subsequent ones (~0.6s).
    """
    if get_retriever() is None:
        return False
    try:
        _build_chunk_offsets()
        _search_ids("워밍업", top_k=1, candidates=8)
    except Exception:  # noqa: BLE001 - warmup is best-effort; retrieval still works lazily.
        pass
    return True


def _chunk_path() -> Path:
    return config.UNIFIED_RAG_BASE_PATH / "rag_chunks.jsonl"


def _offset_cache_path() -> Path:
    """App-owned disk cache for chunk offsets (avoids rescanning rag_chunks.jsonl)."""
    return config.RAG_INDEX_PATH.parent / "unified_chunk_offsets.pkl"


def _scan_chunk_offsets() -> Dict[str, int]:
    offsets: Dict[str, int] = {}
    path = _chunk_path()
    with path.open("rb") as f:
        while True:
            pos = f.tell()
            line = f.readline()
            if not line:
                break
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            chunk_id = rec.get("chunk_id")
            if chunk_id:
                offsets[str(chunk_id)] = pos
    return offsets


def _load_cached_offsets(signature: tuple[int, int]) -> Optional[Dict[str, int]]:
    cache_path = _offset_cache_path()
    if not cache_path.exists():
        return None
    try:
        with cache_path.open("rb") as f:
            payload = pickle.load(f)
    except Exception:  # noqa: BLE001 - corrupt cache falls back to a fresh scan.
        return None
    if payload.get("signature") != list(signature) and payload.get("signature") != signature:
        return None
    offsets = payload.get("offsets")
    return offsets if isinstance(offsets, dict) else None


def _save_cached_offsets(signature: tuple[int, int], offsets: Dict[str, int]) -> None:
    cache_path = _offset_cache_path()
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with cache_path.open("wb") as f:
            pickle.dump(
                {"signature": signature, "offsets": offsets},
                f,
                protocol=pickle.HIGHEST_PROTOCOL,
            )
    except Exception:  # noqa: BLE001 - cache is an optimization; ignore write errors.
        pass


def _build_chunk_offsets() -> Dict[str, int]:
    global _chunk_offsets
    if _chunk_offsets is not None:
        return _chunk_offsets

    # The offset map is valid as long as rag_chunks.jsonl is byte-identical, so the
    # (size, mtime_ns) of the source file is a sufficient cache signature.
    try:
        stat = _chunk_path().stat()
        signature = (stat.st_size, stat.st_mtime_ns)
    except OSError:
        signature = None

    if signature is not None:
        cached = _load_cached_offsets(signature)
        if cached is not None:
            _chunk_offsets = cached
            return _chunk_offsets

    offsets = _scan_chunk_offsets()
    if signature is not None:
        _save_cached_offsets(signature, offsets)
    _chunk_offsets = offsets
    return offsets


def _chunk_record(chunk_id: str) -> Dict[str, Any]:
    try:
        offset = _build_chunk_offsets().get(chunk_id)
        if offset is None:
            return {}
        with _chunk_path().open("rb") as f:
            f.seek(offset)
            return json.loads(f.readline())
    except Exception:  # noqa: BLE001 - metadata snippet remains available.
        return {}


def _meta_for(chunk_id: str) -> Dict[str, Any]:
    retriever = get_retriever()
    if retriever is None:
        return {}
    return dict(getattr(retriever, "by_id", {}).get(chunk_id) or {})


def _merged_record(chunk_id: str) -> Dict[str, Any]:
    meta = _meta_for(chunk_id)
    raw = _chunk_record(chunk_id)
    merged = dict(meta)
    merged.update({k: v for k, v in raw.items() if v not in (None, "", [])})
    return merged


def _search_ids(query: str, top_k: int, candidates: int) -> List[str]:
    retriever = get_retriever()
    if retriever is None:
        return []
    try:
        return list(
            retriever.search(
                query,
                top_k=top_k,
                candidates=candidates,
                hybrid=True,
                latest_only=True,
            )
        )
    except Exception:  # noqa: BLE001 - callers fall back to legacy indexes.
        return []


def _search_ids_by_group(query: str, group: str, top_k: int, candidates: int) -> List[str]:
    """Search the unified index broadly, then keep only one document group.

    The corpus mixes statutes, precedents, 생활법령 pages, and consumer cases in one
    rank list. A plain top-k can be dominated by one group, so statute/case callers
    need a wider retrieval pass before filtering.
    """
    retriever = get_retriever()
    if retriever is None:
        return []
    try:
        dense = retriever._dense(query, candidates)  # type: ignore[attr-defined]  # noqa: SLF001
        sparse = retriever._bm25(query, candidates)  # type: ignore[attr-defined]  # noqa: SLF001
        fused = retriever._rrf(dense, sparse)  # type: ignore[attr-defined]  # noqa: SLF001
    except Exception:  # noqa: BLE001 - fall back to public search if internals change.
        fused = _search_ids(query, top_k=candidates, candidates=candidates)

    out: List[str] = []
    seen: set[str] = set()
    for chunk_id in fused:
        if chunk_id in seen:
            continue
        meta = _meta_for(chunk_id)
        if meta.get("group") != group:
            continue
        if group == "statute" and meta.get("is_latest") is False:
            continue
        seen.add(chunk_id)
        out.append(chunk_id)
        if len(out) >= top_k:
            break
    return out


def _as_list(value: Any) -> List[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _score(rank: int) -> float:
    return round(1.0 / (rank + 1), 4)


def _tokens(text: str) -> List[str]:
    text = str(text or "").lower()
    tokens = _TOKEN_RE.findall(text)
    for run in _HANGUL_RUN.findall(text):
        for i in range(len(run) - 1):
            tokens.append(run[i : i + 2])
    return tokens


def _lexical_relevance(query: str, title: str, text: str) -> float:
    q_tokens = _tokens(query)
    if not q_tokens:
        return 0.0
    q_tf = Counter(q_tokens)
    title_tf = Counter(_tokens(title))
    text_tf = Counter(_tokens(text[:2400]))
    score = 0.0
    for token, q_count in q_tf.items():
        title_count = title_tf.get(token, 0)
        text_count = text_tf.get(token, 0)
        if not title_count and not text_count:
            continue
        weight = 1.0 + min(len(token), 4) / 4
        score += weight * min(q_count, 2) * (3.0 * min(title_count, 2) + min(text_count, 3))
    return score / math.sqrt(max(len(q_tokens), 1))


def _domain_mismatch_penalty(query: str, title: str) -> float:
    q = str(query or "")
    t = str(title or "")
    penalty = 0.0
    mismatch_groups = [
        (("자동차", "차량", "하자차량"), ("자동차", "차량", "중고차")),
        (("전세사기", "전세피해", "주택임대차"), ("전세", "임대차", "보증금", "집주인", "임대인")),
        (("전기통신금융사기", "금융사기", "사기이용계좌", "피해금 환급"), ("보이스피싱", "메신저피싱", "금융", "계좌", "피해금", "지급정지")),
        (("보험사기", "보험"), ("보험",)),
        (("의약품", "약사법", "의료법", "환자"), ("병원", "의료", "시술", "수술", "의약품", "약", "환자")),
        (("부동산", "공인중개사"), ("부동산", "공인중개사", "전세", "월세", "매매")),
    ]
    for title_terms, query_terms in mismatch_groups:
        if any(term in t for term in title_terms) and not any(term in q for term in query_terms):
            penalty += 18.0
    if any(term in t for term in ("전환사채", "신주인수권부사채", "사채관리회사", "회사채", "사채의 발행", "사채원부")) and any(
        term in q for term in ("사채", "사채업자", "불법대부", "불법사금융", "고금리", "최고이자율", "과도한 이자", "이자 과다")
    ):
        penalty += 22.0
    return penalty


def _domain_match_boost(query: str, title: str) -> float:
    q = str(query or "")
    t = str(title or "")
    boost = 0.0
    if any(term in q for term in ("사채", "고금리", "불법대부", "불법사금융", "최고이자율", "과도한 이자", "이자 과다")):
        if any(term in t for term in ("대부업", "불법사금융", "이자제한", "채권의 공정한 추심", "불법적 채권추심")):
            boost += 20.0
    if any(term in q for term in ("중고거래", "미배송", "물건을 안 보내", "돈만 받고")):
        if "형법 제347조" in t or "제347조(사기)" in t:
            boost += 14.0
        if any(term in t for term in ("전자상거래", "통신판매중개", "개인 간 거래")):
            boost += 6.0
    if any(term in q for term in ("헬스장", "PT", "회원권", "계속거래")):
        if any(term in t for term in ("방문판매", "계속거래", "할부거래", "항변권")):
            boost += 12.0
    if any(term in q for term in ("임금", "월급", "급여", "체불", "알바")):
        if any(term in t for term in ("근로기준법", "임금채권보장", "체불 임금", "미지급 임금")):
            boost += 12.0
    return boost


def _law_title(rec: Dict[str, Any]) -> str:
    law_name = str(rec.get("law_name") or "법령")
    article_no = rec.get("article_no")
    article_title = str(rec.get("article_title") or "").strip()
    if article_no and article_title:
        return f"{law_name} 제{article_no}조({article_title})"
    if article_no:
        return f"{law_name} 제{article_no}조"
    return law_name


def _statute_titles() -> List[tuple[str, str, str, str]]:
    global _statute_title_cache
    if _statute_title_cache is not None:
        return _statute_title_cache
    retriever = get_retriever()
    rows: List[tuple[str, str, str, str]] = []
    if retriever is not None:
        for meta in getattr(retriever, "meta", []) or []:
            if meta.get("group") != "statute" or meta.get("is_latest") is False:
                continue
            article_id = str(meta.get("article_id") or "")
            if not article_id and not meta.get("article_no"):
                continue
            rows.append(
                (
                    str(meta.get("chunk_id") or meta.get("id") or ""),
                    str(meta.get("law_name") or ""),
                    str(meta.get("article_title") or ""),
                    article_id,
                )
            )
    _statute_title_cache = [row for row in rows if row[0]]
    return _statute_title_cache


def _title_match_statute_ids(query: str, limit: int) -> List[str]:
    scored: List[tuple[float, str]] = []
    q = str(query or "")
    q_tokens = set(_tokens(q))
    if not q_tokens:
        return []
    for chunk_id, law_name, article_title, article_id in _statute_titles():
        title_text = f"{law_name} {article_title} {article_id}"
        title_tokens = set(_tokens(title_text))
        overlap = {token for token in (q_tokens & title_tokens) if token not in _TITLE_MATCH_STOPWORDS}
        if not overlap:
            continue
        score = _lexical_relevance(q, title_text, "")
        if article_title and article_title in q and article_title not in _TITLE_MATCH_STOPWORDS:
            score += 8.0
        if law_name and law_name in q:
            score += 4.0
        if len(article_title) >= 2 and any(token in article_title for token in overlap):
            score += 2.0
        if law_name not in q and score < 5.0:
            continue
        if score > 0:
            scored.append((score, chunk_id))
    scored.sort(key=lambda x: -x[0])
    out: List[str] = []
    seen_articles: set[str] = set()
    for _, chunk_id in scored:
        article = str(_meta_for(chunk_id).get("article_id") or chunk_id)
        if article in seen_articles:
            continue
        seen_articles.add(article)
        out.append(chunk_id)
        if len(out) >= limit:
            break
    return out


def _legal_result(chunk_id: str, rank: int) -> Optional[Dict[str, Any]]:
    rec = _merged_record(chunk_id)
    if rec.get("group") != "statute":
        return None
    text = str(rec.get("raw_text") or rec.get("snippet") or "").strip()
    if not text:
        return None
    article_id = rec.get("article_id")
    if not article_id and not rec.get("article_no"):
        return None
    return {
        "id": chunk_id,
        "title": _law_title(rec),
        "text": text,
        "topic": _as_list(rec.get("topic")),
        "source_name": rec.get("source_name") or "법제처 국가법령정보센터",
        "source_url": rec.get("source_url") or "",
        "legal_basis": [article_id] if article_id else [],
        "score": _score(rank),
    }


def _candidate_statute_ids(query: str, top_k: int) -> List[str]:
    """Collect statute chunk_ids for a query, in relevance order.

    Statute chunks rarely surface on their own for colloquial fraud queries: the
    statute and case chunks share one index and cases dominate the fused ranking
    (empirically the top several hundred candidates are *all* cases). So we walk the
    fused list once and gather statutes from two sources, preserving rank order:

    1. statutes retrieved directly (works for queries like "전세 보증금 반환"), and
    2. statutes cited by the top-ranked cases (`cited_article_ids` → statute chunk),
       which is how 형법 제347조(사기) etc. are reached for fraud descriptions.
    """
    retriever = get_retriever()
    if retriever is None:
        return []
    art_index = getattr(retriever, "art_index", {}) or {}
    direct_top_k = max(top_k * 8, 32)
    candidates = max(top_k * 160, 640)
    statute_ids: List[str] = []
    seen_chunk: set[str] = set()
    cap = max(top_k * 4, 12)

    for chunk_id in _search_ids_by_group(query, "statute", top_k=direct_top_k, candidates=candidates):
        if chunk_id not in seen_chunk:
            seen_chunk.add(chunk_id)
            statute_ids.append(chunk_id)
        if len(statute_ids) >= cap:
            return statute_ids

    source_top_k = max(top_k * 80, 320)
    for chunk_id in _search_ids_by_group(query, "case", top_k=source_top_k, candidates=candidates):
        meta = _meta_for(chunk_id)
        for article_id in (meta.get("cited_article_ids") or []):
            for sid in art_index.get(article_id, [])[:1]:
                if sid not in seen_chunk:
                    seen_chunk.add(sid)
                    statute_ids.append(sid)
        if len(statute_ids) >= cap:
            break
    return statute_ids


def _case_expanded_queries(query: str, limit: int = 3) -> List[str]:
    queries: List[str] = []
    for chunk_id in _search_ids_by_group(query, "case", top_k=limit, candidates=900):
        rec = _merged_record(chunk_id)
        text = _case_full_text(chunk_id, rec)
        parts = [
            str(rec.get("case_title") or rec.get("title") or ""),
            text[:900],
        ]
        expanded = " ".join(part for part in parts if part).strip()
        if expanded:
            queries.append(expanded)
    return queries


def search_legal(query: str, top_k: int = 5, topics: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    topic_set = set(topics or [])
    # Dedupe by article and cap per law so distinct relevant statutes surface instead of
    # several chunks of the same 시행규칙; overflow refills to preserve recall.
    max_per_law = max(2, (top_k + 1) // 2)
    seen_articles: set[str] = set()
    per_law: Dict[str, int] = {}
    expanded_queries = [query] + _case_expanded_queries(query)
    candidate_ids: List[str] = []
    seen_candidate: set[str] = set()
    for candidate_query in expanded_queries:
        for chunk_id in _title_match_statute_ids(candidate_query, limit=max(top_k * 3, 12)):
            if chunk_id in seen_candidate:
                continue
            seen_candidate.add(chunk_id)
            candidate_ids.append(chunk_id)
        for chunk_id in _candidate_statute_ids(candidate_query, top_k=max(top_k, 6)):
            if chunk_id in seen_candidate:
                continue
            seen_candidate.add(chunk_id)
            candidate_ids.append(chunk_id)

    scored: List[tuple[float, int, str]] = []
    for rank, chunk_id in enumerate(candidate_ids):
        rec = _merged_record(chunk_id)
        title = _law_title(rec)
        text = str(rec.get("raw_text") or rec.get("snippet") or "")
        original_relevance = _lexical_relevance(query, title, text)
        expanded_relevance = max(
            (_lexical_relevance(q, title, text) for q in expanded_queries[1:] if q),
            default=0.0,
        )
        source_type = str(rec.get("source_type") or rec.get("doc_type") or "")
        law_name = str(rec.get("law_name") or "")
        national_boost = 0.0 if any(term in law_name for term in ("조례", "훈령", "예규", "고시")) else 0.4
        mismatch_penalty = max(_domain_mismatch_penalty(q, title) for q in expanded_queries if q)
        domain_boost = max(_domain_match_boost(q, title) for q in expanded_queries if q)
        relevance = (2.4 * original_relevance) + (0.8 * expanded_relevance) + national_boost + domain_boost - mismatch_penalty
        # Keep a little of the hybrid rank signal, but let textual fit decide the final order.
        scored.append((relevance + (0.25 / (rank + 1)), rank, chunk_id))
    scored.sort(key=lambda x: (-x[0], x[1]))

    primary: List[Dict[str, Any]] = []
    overflow: List[Dict[str, Any]] = []
    for out_rank, (_, _, chunk_id) in enumerate(scored):
        meta = _meta_for(chunk_id)
        article_key = str(meta.get("article_id") or chunk_id)
        if article_key in seen_articles:
            continue
        result = _legal_result(chunk_id, out_rank)
        if not result:
            continue
        if topic_set and not (topic_set & set(result.get("topic") or [])):
            continue
        seen_articles.add(article_key)
        law_name = str(meta.get("law_name") or "")
        if law_name and per_law.get(law_name, 0) >= max_per_law:
            overflow.append(result)
            continue
        per_law[law_name] = per_law.get(law_name, 0) + 1
        primary.append(result)
        if len(primary) >= top_k:
            break
    if len(primary) < top_k and overflow:
        primary.extend(overflow[: top_k - len(primary)])
    return primary


def _case_text(rec: Dict[str, Any]) -> str:
    return str(rec.get("raw_text") or rec.get("snippet") or "").strip()


def _window_sort_key(chunk_id: str) -> tuple[str, int]:
    match = re.search(r"~w(\d+)$", chunk_id)
    if match:
        return (chunk_id[: match.start()], int(match.group(1)))
    return (chunk_id, -1)


def _case_sibling_ids(rec: Dict[str, Any], chunk_id: str) -> List[str]:
    retriever = get_retriever()
    if retriever is None:
        return []
    parent_id = rec.get("parent_id")
    if parent_id:
        siblings = list(getattr(retriever, "children", {}).get(parent_id, []))
        if siblings:
            return sorted(siblings, key=_window_sort_key)
    doc_id = rec.get("doc_id")
    if doc_id:
        ids = [
            item.get("chunk_id")
            for item in getattr(retriever, "meta", [])
            if item.get("group") == "case" and item.get("doc_id") == doc_id and item.get("chunk_id")
        ]
        if ids:
            return sorted(set(str(x) for x in ids), key=_window_sort_key)
    return []


def _case_full_text(chunk_id: str, rec: Dict[str, Any]) -> str:
    sibling_ids = _case_sibling_ids(rec, chunk_id)
    if not sibling_ids:
        return _case_text(rec)
    merged = ""
    seen: set[str] = set()
    for sibling_id in sibling_ids:
        sibling = _merged_record(sibling_id)
        text = _case_text(sibling)
        normalized = re.sub(r"\s+", " ", text).strip()
        if text and normalized not in seen:
            merged = _append_with_overlap(merged, text)
            seen.add(normalized)
    return merged.strip() or _case_text(rec)


def _append_with_overlap(base: str, text: str) -> str:
    text = text.strip()
    if not base:
        return text
    if not text:
        return base

    # Window chunks are built with overlap. Keep the first occurrence and append
    # only the new tail, even when the overlap starts before the previous chunk's
    # final sentence boundary.
    max_len = min(len(base), len(text), 1200)
    for size in range(max_len, 24, -1):
        if base[-size:] == text[:size]:
            return base + text[size:]

    base_norm = re.sub(r"\s+", " ", base)
    text_norm = re.sub(r"\s+", " ", text)
    max_len = min(len(base_norm), len(text_norm), 1200)
    for size in range(max_len, 40, -1):
        if base_norm[-size:] == text_norm[:size]:
            marker = text_norm[: min(size + 40, len(text_norm))][-40:].strip()
            if marker:
                marker_pos = text.find(marker)
                if marker_pos >= 0:
                    return base + text[marker_pos + len(marker):]
            return base

    return base.rstrip() + "\n\n" + text


def _between(text: str, start_patterns: List[str], end_patterns: List[str]) -> str:
    start_match = None
    for pattern in start_patterns:
        match = re.search(pattern, text, flags=re.I)
        if match and (start_match is None or match.start() < start_match.start()):
            start_match = match
    if not start_match:
        return ""
    end_pos = len(text)
    tail = text[start_match.end():]
    for pattern in end_patterns:
        match = re.search(pattern, tail, flags=re.I)
        if match:
            end_pos = min(end_pos, start_match.end() + match.start())
    return text[start_match.start():end_pos].strip()


def _case_sections(text: str) -> Dict[str, str]:
    facts = _between(
        text,
        [r"(?:^|\n|\s)(?:5\.\s*)?인정\s*사실", r"(?:^|\n|\s)사건\s*개요", r"(?:^|\n|\s)사실\s*관계"],
        [r"(?:^|\n|\s)(?:6\.\s*)?(?:관계\s*법령|이\s*사건\s*처분)", r"(?:^|\n|\s)나\.\s*판단"],
    )
    issue = _between(
        text,
        [r"(?:^|\n|\s)나\.\s*판단", r"(?:^|\n|\s)6\.\s*이\s*사건\s*처분의\s*위법", r"(?:^|\n|\s)6\.\s*판단"],
        [r"(?:^|\n|\s)(?:7\.\s*)?결론", r"(?:^|\n|\s)다\.\s*결론", r"(?:^|\n|\s)주문"],
    )
    result = _between(
        text,
        [r"【주문】", r"(?:^|\n|\s)주문", r"(?:^|\n|\s)(?:7\.\s*)?결론", r"(?:^|\n|\s)다\.\s*결론"],
        [r"【청구취지】", r"【이유】", r"(?:^|\n|\s)1\.\s*사건"],
    )
    if not facts:
        facts = text
    if not issue:
        issue = ""
    return {"facts": facts.strip(), "issue": issue.strip(), "result": result.strip()}


def _case_result(chunk_id: str, rank: int) -> Optional[Dict[str, Any]]:
    rec = _merged_record(chunk_id)
    if rec.get("group") != "case":
        return None
    text = _case_full_text(chunk_id, rec)
    if not text:
        return None
    sections = _case_sections(text)
    case_title = rec.get("case_title") or rec.get("title") or "유사 사례"
    casebook_title = rec.get("casebook_title") or rec.get("source_name") or "사례집"
    topic = _as_list(rec.get("topic") or rec.get("category"))
    return {
        "id": chunk_id,
        "case_title": case_title,
        "casebook_title": casebook_title,
        "facts": sections["facts"],
        "issue": sections["issue"],
        "result": sections["result"],
        "topic": topic,
        "source_url": rec.get("source_url") or "",
        "raw_path": rec.get("raw_path") or "",
        "score": _score(rank),
        "source_name": rec.get("source_name") or casebook_title,
        "doc_id": rec.get("doc_id") or "",
    }


def _case_dedupe_key(rec: Dict[str, Any], chunk_id: str) -> str:
    source_url = str(rec.get("source_url") or "").strip()
    title = str(rec.get("case_title") or rec.get("title") or "").strip()
    if source_url:
        return f"url:{source_url}#{title}"
    return str(rec.get("doc_id") or rec.get("parent_id") or chunk_id)


def search_cases(query: str, top_k: int = 3, topics: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    source_top_k = max(top_k * 60, 240)
    candidates = max(source_top_k * 3, 720)
    topic_set = set(topics or [])
    seen: set[str] = set()
    results: List[Dict[str, Any]] = []
    for rank, chunk_id in enumerate(_search_ids_by_group(query, "case", top_k=source_top_k, candidates=candidates)):
        rec = _meta_for(chunk_id)
        if rec.get("group") != "case":
            continue
        dedupe_key = _case_dedupe_key(rec, chunk_id)
        if dedupe_key in seen:
            continue
        result = _case_result(chunk_id, rank)
        if not result:
            continue
        if topic_set and not (topic_set & set(result.get("topic") or [])):
            continue
        seen.add(dedupe_key)
        results.append(result)
        if len(results) >= top_k:
            break
    return results


def get_case_by_id(case_id: str) -> Optional[Dict[str, Any]]:
    if not case_id:
        return None
    result = _case_result(case_id, 0)
    if result:
        return result
    return None


def _raw_path_candidates(raw_path: str) -> Iterable[Path]:
    raw = Path(raw_path)
    if raw.is_absolute():
        yield raw
        return

    s = raw_path.replace("\\", "/")
    base_parent = config.UNIFIED_RAG_BASE_PATH.parent
    yield config.PROJECT_ROOT / raw
    yield config.PROJECT_ROOT.parent / raw
    yield Path("/workspace") / raw
    yield base_parent / raw
    if s.startswith("data/raw/"):
        yield base_parent / s.replace("data/raw/", "raw/", 1)
    if s.startswith("raw/"):
        yield base_parent / s


def resolve_source_file(raw_path: str) -> Optional[Path]:
    if not raw_path:
        return None
    for candidate in _raw_path_candidates(raw_path):
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved.is_file():
            return resolved
    return None


def source_file_for_case(case_id: str) -> Optional[Path]:
    case = get_case_by_id(case_id)
    if not case:
        return None
    return resolve_source_file(str(case.get("raw_path") or ""))
