"""피해 사례집 검색기.

대상 코퍼스: 한국소비자원 ODR 분쟁조정/피해구제 사례집 (casebook_cases.jsonl, ~3k건).
용도: SOS flow 다이어그램의 '유사 사례 소개 및 진행 계획 안내'(Y 분기).
방식: BM25 (rag.py 의 토크나이저/스코어링 재사용, GPU/임베딩 미사용).

각 사례는 facts(사실관계)·issue(쟁점)·result(분쟁조정 결과)를 담고 있어,
피해자에게 '유사 사례가 어떻게 해결되었는지'를 함께 제시할 수 있다.
"""
from __future__ import annotations

import json
import math
import pickle
import re
from dataclasses import dataclass, field
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import quote

from . import config, law_precedent_pdf
from .rag import tokenize  # 동일 한국어 토크나이저 재사용


@dataclass
class Case:
    id: str
    case_title: str
    casebook_title: str
    facts: str
    issue: str
    result: str
    topic: List[str]
    source_url: str
    raw_path: str = ""


@dataclass
class CasebookIndex:
    cases: List[Case]
    df: Dict[str, int]
    doc_len: List[int]
    avgdl: float
    n: int
    k1: float = 1.5
    b: float = 0.75
    _tf: List[Counter] = field(default_factory=list)

    def search(self, query: str, top_k: int = 3, topics: Optional[List[str]] = None) -> List[Dict]:
        q_tokens = [t for t in tokenize(query) if t in self.df]
        if not q_tokens:
            return []
        idf = {}
        for t in set(q_tokens):
            n_t = self.df[t]
            idf[t] = math.log(1 + (self.n - n_t + 0.5) / (n_t + 0.5))
        topic_set = set(topics) if topics else None
        scored = []
        for i, c in enumerate(self.cases):
            if topic_set and not (topic_set & set(c.topic)):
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
        out = []
        for score, i in scored[:top_k]:
            c = self.cases[i]
            out.append(
                {
                    "id": c.id,
                    "case_title": c.case_title,
                    "casebook_title": c.casebook_title,
                    "facts": c.facts,
                    "issue": c.issue,
                    "result": c.result,
                    "topic": c.topic,
                    "source_url": c.source_url,
                    "raw_path": getattr(c, "raw_path", ""),
                    "score": round(score, 4),
                }
            )
        return out


def _clip(s: Optional[str], n: int) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[:n] + "…"


def _is_structure_line(line: str) -> bool:
    return bool(
        re.match(r"^(?:[가-힣]\.|\(\d{1,2}\)|[①②③④⑤⑥⑦⑧⑨⑩]|[•ㆍoㅇ○※-])\s*", line)
        or re.match(r"^\d{1,2}[).]\s+(?!\d{1,2}\.)", line)
    )


def _collapse_soft_wraps(text: str) -> str:
    paragraphs = re.split(r"\n{2,}", text)
    normalized = []
    for paragraph in paragraphs:
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in paragraph.split("\n") if line.strip()]
        if not lines:
            continue
        chunks = []
        buffer = []
        for line in lines:
            if _is_structure_line(line):
                if buffer:
                    chunks.append(" ".join(buffer))
                    buffer = []
                chunks.append(line)
            else:
                buffer.append(line)
        if buffer:
            chunks.append(" ".join(buffer))
        normalized.append("\n".join(chunks))
    return "\n\n".join(normalized)


def _restore_inline_structure_breaks(text: str) -> str:
    """붙어서 들어온 사례집 구조 표지를 표시용 줄바꿈으로 복원한다."""
    if not text:
        return ""
    section_words = (
        "사실|관련|판단|결론|주문|이유|쟁점|검토|처리|손해|책임|분쟁|계약|"
        "사건|당사자|인정|법규|고시|결정|조정"
    )
    text = re.sub(
        rf"(?<!^)\s+(?=[가-하]\.\s+(?:{section_words}))",
        "\n\n",
        text,
    )
    text = re.sub(r"\s+(?=\(\d{1,2}\)\s*[가-힣A-Za-z「])", "\n", text)
    text = re.sub(r"\s+(?=[oㅇ○]\s*[가-힣A-Za-z0-9「])", "\n", text)
    text = re.sub(r"\s+(?=※\s*)", "\n", text)
    text = re.sub(r"\s+(?=-\s*제\d+조)", "\n", text)
    text = re.sub(r"(?<=[가-힣]\.)\s+(?=\d{1,2}\.\s+[가-힣])", "\n", text)
    text = re.sub(r"(?<=\))\s+(?=\d{1,2}\.\s+[가-힣])", "\n", text)
    return text


def normalize_display_text(s: Optional[str]) -> str:
    """PDF/HTML 수집 과정의 줄바꿈과 페이지 표식을 사용자 열람용으로 정리한다."""
    text = (s or "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\u200b\u200c\u200d\ufeff]", "", text)
    text = re.sub(r"(?m)^@@PAGE\s+\d+@@\s*$", "", text)
    text = re.sub(r"(?m)^\s*\d{1,4}\s*$", "", text)
    text = re.sub(r"(?m)^\s*\d{1,4}\s+20\d{2}\s+.*사례집\s*$", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    text = _restore_inline_structure_breaks(text)
    text = _collapse_soft_wraps(text)
    text = re.sub(r"\s+([,.;:?!])", r"\1", text)
    text = re.sub(
        r"([가-힣])\s+(으로서|으로써|으로|로서|로써|에게|에서|부터|까지|보다|처럼|이며|이고|이나마|이나|라도|든지|라고|라는)(?=[\s,.;:?!)]|$)",
        r"\1\2",
        text,
    )
    return text


def build_index(corpus_path: Optional[Path] = None) -> CasebookIndex:
    corpus_path = corpus_path or config.CASEBOOK_PATH
    cases: List[Case] = []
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
            title = rec.get("case_title") or ""
            facts = rec.get("facts") or ""
            issue = rec.get("issue") or ""
            # 제목 가중 + 사실관계/쟁점을 인덱싱 대상으로
            tokens = tokenize(title + " " + title + " " + facts + " " + issue)
            if not tokens:
                continue
            cases.append(
                Case(
                    id=rec.get("id", ""),
                    case_title=title,
                    casebook_title=rec.get("casebook_title") or "",
                    facts=facts,
                    issue=issue,
                    result=rec.get("result") or "",
                    topic=rec.get("topic") or [],
                    source_url=rec.get("source_url") or "",
                    raw_path=rec.get("raw_path") or "",
                )
            )
            tf = Counter(tokens)
            tfs.append(tf)
            doc_len.append(len(tokens))
            for t in tf.keys():
                df[t] += 1

    n = len(cases)
    avgdl = (sum(doc_len) / n) if n else 0.0
    return CasebookIndex(cases=cases, df=dict(df), doc_len=doc_len, avgdl=avgdl, n=n, _tf=tfs)


def save_index(idx: CasebookIndex, path: Optional[Path] = None) -> Path:
    path = path or config.CASEBOOK_INDEX_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        pickle.dump(idx, f, protocol=pickle.HIGHEST_PROTOCOL)
    return path


def load_index(path: Optional[Path] = None) -> CasebookIndex:
    path = path or config.CASEBOOK_INDEX_PATH
    with open(path, "rb") as f:
        return pickle.load(f)


_index: Optional[CasebookIndex] = None


def get_index() -> CasebookIndex:
    global _index
    if _index is not None:
        return _index
    if config.CASEBOOK_INDEX_PATH.exists():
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


def search(query: str, top_k: int = 3, topics: Optional[List[str]] = None) -> List[Dict]:
    from . import unified_rag

    unified_results = unified_rag.search_cases(query, top_k=top_k, topics=topics)
    if unified_results:
        return unified_results
    # Same rationale as rag.search: avoid legacy-subset noise when unified is active.
    if unified_rag.get_retriever() is not None:
        return []
    return get_index().search(query, top_k=top_k, topics=topics)


def _case_to_dict(c: Case) -> Dict:
    return {
        "id": c.id,
        "case_title": c.case_title,
        "casebook_title": c.casebook_title,
        "facts": c.facts,
        "issue": c.issue,
        "result": c.result,
        "topic": c.topic,
        "source_url": c.source_url,
        "raw_path": getattr(c, "raw_path", ""),
    }


def get_case_by_id(case_id: str) -> Optional[Dict]:
    from . import unified_rag

    unified_case = unified_rag.get_case_by_id(case_id)
    if unified_case:
        return unified_case
    for c in get_index().cases:
        if c.id == case_id:
            return _case_to_dict(c)
    return None


def brief_from_results(results: List[Dict]) -> List[Dict]:
    """가이드 프롬프트용 요약 형태(제목·사실 요약·해결 결과)로 변환."""
    brief = []
    for r in results:
        facts = normalize_display_text(r["facts"])
        issue = normalize_display_text(r["issue"])
        result = normalize_display_text(r["result"])
        brief.append(
            {
                "id": r["id"],
                "title": r["case_title"],
                "출처": r["casebook_title"],
                "사실요약": _clip(facts, 220),
                "쟁점": _clip(issue, 180),
                "해결결과": _clip(result, 260),
                "source_url": r["source_url"],
            }
        )
    return brief


def accessible_from_results(results: List[Dict]) -> List[Dict]:
    """사용자가 실제 사례에 접근할 수 있도록 원문 필드와 출처를 보존해 변환."""
    accessible = []
    for r in results:
        source_file = resolve_source_file(r.get("raw_path", ""))
        source_url = str(r.get("source_url") or "")
        accessible.append(
            {
                "id": r["id"],
                "title": r["case_title"],
                "source_name": r["casebook_title"],
                "source_url": source_url,
                "source_file_available": bool(source_file),
                "source_pdf_available": law_precedent_pdf.is_law_precedent_url(source_url),
                "facts": normalize_display_text(r["facts"]),
                "issue": normalize_display_text(r["issue"]),
                "result": normalize_display_text(r["result"]),
                "topic": r["topic"],
                "score": r["score"],
            }
        )
    return accessible


def search_brief(query: str, top_k: int = 3, topics: Optional[List[str]] = None) -> List[Dict]:
    """가이드 표시용 요약 형태(제목·사실 요약·해결 결과)로 반환."""
    return brief_from_results(search(query, top_k=top_k, topics=topics))


def search_accessible(query: str, top_k: int = 3, topics: Optional[List[str]] = None) -> List[Dict]:
    """다운로드/열람용 실제 사례 묶음으로 반환."""
    return accessible_from_results(search(query, top_k=top_k, topics=topics))


def resolve_source_file(raw_path: str) -> Optional[Path]:
    """DB raw_path가 가리키는 로컬 원문 파일이 있으면 반환한다."""
    from . import unified_rag

    if not raw_path:
        return None
    unified_source = unified_rag.resolve_source_file(raw_path)
    if unified_source:
        return unified_source
    raw = Path(raw_path)
    candidates = []
    if raw.is_absolute():
        candidates.append(raw)
    else:
        candidates.extend(
            [
                config.PROJECT_ROOT / raw,
                config.PROJECT_ROOT.parent / raw,
                config.CASEBOOK_PATH.parent / raw,
                config.CASEBOOK_PATH.parent.parent / raw,
            ]
        )
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved.is_file():
            return resolved
    return None


def source_file_for_case(case_id: str) -> Optional[Path]:
    from . import unified_rag

    unified_source = unified_rag.source_file_for_case(case_id)
    if unified_source:
        return unified_source
    case = get_case_by_id(case_id)
    if not case:
        return None
    return resolve_source_file(case.get("raw_path", ""))


def source_pdf_for_case(case_id: str, *, force: bool = False) -> Optional[Path]:
    case = get_case_by_id(case_id)
    if not case:
        return None
    return law_precedent_pdf.ensure_cached_from_url(str(case.get("source_url") or ""), force=force)


def source_pdf_filename_for_case(case_id: str) -> str:
    case = get_case_by_id(case_id) or {}
    seq = law_precedent_pdf.prec_seq_from_url(str(case.get("source_url") or ""))
    if seq:
        return law_precedent_pdf.filename_for_prec_seq(seq)
    safe_id = re.sub(r"[^A-Za-z0-9_-]+", "_", case_id).strip("_")
    return f"law_precedent_{safe_id[-80:] or 'case'}.pdf"


def markdown_for_case(case_id: str) -> Optional[str]:
    case = get_case_by_id(case_id)
    if not case:
        return None
    topics = case.get("topic") or []
    topic_text = ", ".join(str(t) for t in topics if t)
    lines = [
        f"# {case.get('case_title') or '유사 사례'}",
        "",
        f"- 사례 ID: {case.get('id') or '없음'}",
        f"- 출처: {case.get('casebook_title') or '출처 미상'}",
    ]
    source_url = str(case.get("source_url") or "").strip()
    if source_url.startswith(("https://", "http://")):
        lines.append(f"- 원문 링크: [{source_url}]({source_url})")
    if law_precedent_pdf.is_law_precedent_url(source_url):
        encoded_id = quote(case_id, safe="")
        lines.append(f"- 판례 PDF 다운로드: [PDF](/api/casebook-files/{encoded_id}/source.pdf)")
    if topic_text:
        lines.append(f"- 관련 주제: {topic_text}")
    lines.extend(
        [
            "",
            "## 사실관계",
            normalize_display_text(case.get("facts")),
            "",
            "## 쟁점",
            normalize_display_text(case.get("issue")),
            "",
            "## 처리 결과",
            normalize_display_text(case.get("result")) or "원문에 처리 결과가 비어 있습니다.",
            "",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"
