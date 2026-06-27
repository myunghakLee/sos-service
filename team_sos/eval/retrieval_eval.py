"""검색(retrieval) 품질 평가.

통합 코퍼스에 함께 제공되는 QA 평가셋(`qa_eval_set_v2.jsonl`, 1,120문항)을 사용해
`rag.search`(법령)와 `casebook.search`(사례)의 grounding 적중률(hit-rate@k)을 측정한다.

기존 `eval.harness`/`eval.judge`는 LLM 최종 답변을 end-to-end 로 채점하므로, 검색 단계만
독립적으로 회귀 측정하기 어렵다. 이 스크립트는 검색 결과가 정답 근거(grounding)를
끌어오는지를 직접 본다 — RAG 변경(교차연결·다양성 등)의 효과/회귀를 분리해 확인한다.

매칭은 휴리스틱이다(grounding 이 chunk_id 가 아니라 자유 텍스트 + 사건명/조문 표기):
- 법령 근거: "○○법 제N조" 패턴을 grounding 과 검색결과 title 양쪽에서 추출해 (법령,조) 교집합.
- 사례 근거: 사건번호(2024가소…) 포함이면 검색결과 본문/제목 포함 여부, 아니면 한글 토큰 Jaccard.
따라서 절대 점수보다 "같은 매처로 잰 변경 전후 차이"를 신뢰한다.

실행:
    python -m eval.retrieval_eval --n 120 --seed 20260606 --k 5
    python -m eval.retrieval_eval --all            # 전체 1,120문항
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# team_sos/ 를 import 경로에 추가 (python -m eval.retrieval_eval 로 실행 시 불필요하지만 안전망)
_PKG_ROOT = Path(__file__).resolve().parent.parent
if str(_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_ROOT))

from app import casebook, config, rag  # noqa: E402

_ART_RE = re.compile(r"([가-힣]{2,}법(?:률)?(?:\s*시행령|\s*시행규칙)?)\s*제\s*(\d+)\s*조")
_CASE_NO_RE = re.compile(r"\d{4}[가-힣]{1,4}\d{2,}")
_HANGUL_TOK = re.compile(r"[가-힣]{2,}")

# 사례 적중: grounding(사건 제목) 토큰이 검색결과에 이 비율 이상 포함되면 적중으로 본다.
# 하위조문 번호(제5조의3)는 검색결과 title 에 일관되게 실리지 않아, 법령은 (법령명, 조)로만 비교한다.
_CASE_CONTAIN_MIN = 0.60


def _qa_path() -> Path:
    return config.UNIFIED_RAG_BASE_PATH / "qa_eval_set_v2.jsonl"


def _law_refs(text: str) -> Set[Tuple[str, str]]:
    refs: Set[Tuple[str, str]] = set()
    for m in _ART_RE.finditer(text or ""):
        law = m.group(1).replace(" ", "")
        refs.add((law, m.group(2)))
    return refs


def _content_tokens(text: str) -> Set[str]:
    return {t for t in _HANGUL_TOK.findall(text or "")}


def _containment(needle: Set[str], haystack: Set[str]) -> float:
    """needle 토큰이 haystack 에 포함된 비율 (|needle ∩ haystack| / |needle|)."""
    if not needle:
        return 0.0
    return len(needle & haystack) / len(needle)


def _is_law_grounding(g: str) -> bool:
    return bool(_law_refs(g))


def _retrieved_law_refs(legal_results: List[Dict[str, Any]]) -> Set[Tuple[str, str]]:
    refs: Set[Tuple[str, str]] = set()
    for r in legal_results:
        refs |= _law_refs(str(r.get("title") or ""))
    return refs


def _law_hit(law_groundings: List[str], retrieved: Set[Tuple[str, str]]) -> bool:
    wanted: Set[Tuple[str, str]] = set()
    for g in law_groundings:
        wanted |= _law_refs(g)
    return bool(wanted & retrieved)


def _case_hit(case_groundings: List[str], case_results: List[Dict[str, Any]]) -> bool:
    title_tokens = [_content_tokens(str(c.get("case_title") or "")) for c in case_results]
    blob_tokens = [
        _content_tokens(" ".join(str(c.get(k) or "") for k in ("case_title", "facts", "issue")))
        for c in case_results
    ]
    blob_texts = [" ".join(str(c.get(k) or "") for k in ("case_title", "facts", "issue")) for c in case_results]
    for g in case_groundings:
        case_nos = _CASE_NO_RE.findall(g)
        if case_nos and any(cn in txt for cn in case_nos for txt in blob_texts):
            return True
        g_tokens = _content_tokens(g)
        if any(_containment(g_tokens, t) >= _CASE_CONTAIN_MIN for t in title_tokens):
            return True
        if any(_containment(g_tokens, t) >= _CASE_CONTAIN_MIN for t in blob_tokens):
            return True
    return False


def evaluate(rows: List[Dict[str, Any]], k: int) -> Dict[str, Any]:
    per_cat: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    totals = defaultdict(int)
    details: List[Dict[str, Any]] = []
    t0 = time.time()

    for i, row in enumerate(rows, 1):
        question = row.get("question") or ""
        category = row.get("category") or "(미분류)"
        groundings = [g for g in (row.get("grounding") or []) if isinstance(g, str) and g.strip()]
        law_g = [g for g in groundings if _is_law_grounding(g)]
        case_g = [g for g in groundings if not _is_law_grounding(g)]

        legal_results = rag.search(question, top_k=k)
        case_results = casebook.search(question, top_k=k)

        law_hit = _law_hit(law_g, _retrieved_law_refs(legal_results)) if law_g else None
        case_hit = _case_hit(case_g, case_results) if case_g else None

        applicable = [h for h in (law_hit, case_hit) if h is not None]
        overall_hit = any(applicable) if applicable else None

        if law_hit is not None:
            totals["law_q"] += 1
            totals["law_hit"] += int(law_hit)
            per_cat[category]["law_q"] += 1
            per_cat[category]["law_hit"] += int(law_hit)
        if case_hit is not None:
            totals["case_q"] += 1
            totals["case_hit"] += int(case_hit)
            per_cat[category]["case_q"] += 1
            per_cat[category]["case_hit"] += int(case_hit)
        if overall_hit is not None:
            totals["q"] += 1
            totals["hit"] += int(overall_hit)
            per_cat[category]["q"] += 1
            per_cat[category]["hit"] += int(overall_hit)

        details.append({
            "id": row.get("id"),
            "category": category,
            "question": question[:120],
            "law_grounding": len(law_g),
            "case_grounding": len(case_g),
            "law_hit": law_hit,
            "case_hit": case_hit,
            "overall_hit": overall_hit,
            "retrieved_laws": sorted({f"{law}제{art}조"
                                      for (law, art) in _retrieved_law_refs(legal_results)})[:6],
        })
        if i % 25 == 0:
            print(f"  ... {i}/{len(rows)}  ({time.time()-t0:.0f}s)", flush=True)

    def rate(hit: str, q: str) -> Optional[float]:
        return round(totals[hit] / totals[q], 4) if totals[q] else None

    summary = {
        "k": k,
        "questions_scored": totals["q"],
        "overall_hit_rate": rate("hit", "q"),
        "law_questions": totals["law_q"],
        "law_hit_rate": rate("law_hit", "law_q"),
        "case_questions": totals["case_q"],
        "case_hit_rate": rate("case_hit", "case_q"),
        "elapsed_sec": round(time.time() - t0, 1),
    }
    categories = {}
    for cat, d in sorted(per_cat.items(), key=lambda kv: -kv[1]["q"]):
        categories[cat] = {
            "q": d["q"],
            "overall_hit_rate": round(d["hit"] / d["q"], 4) if d["q"] else None,
            "law_hit_rate": round(d["law_hit"] / d["law_q"], 4) if d["law_q"] else None,
            "case_hit_rate": round(d["case_hit"] / d["case_q"], 4) if d["case_q"] else None,
        }
    return {"summary": summary, "categories": categories, "details": details}


def _write_report(result: Dict[str, Any], path: Path, sample_info: str) -> None:
    s = result["summary"]
    lines = [
        "# Retrieval 평가 보고서 (QA 평가셋 기반)",
        "",
        f"- 샘플: {sample_info}",
        f"- top_k: {s['k']}",
        f"- 소요: {s['elapsed_sec']}s",
        "",
        "## 요약 (hit-rate@k)",
        "",
        "| 지표 | 문항 수 | hit-rate |",
        "| --- | ---: | ---: |",
        f"| 전체(법령∪사례) | {s['questions_scored']} | {s['overall_hit_rate']} |",
        f"| 법령 근거 | {s['law_questions']} | {s['law_hit_rate']} |",
        f"| 사례 근거 | {s['case_questions']} | {s['case_hit_rate']} |",
        "",
        "## 카테고리별",
        "",
        "| 카테고리 | 문항 | 전체 | 법령 | 사례 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for cat, d in result["categories"].items():
        lines.append(f"| {cat} | {d['q']} | {d['overall_hit_rate']} | {d['law_hit_rate']} | {d['case_hit_rate']} |")
    lines += [
        "",
        "> 매칭은 휴리스틱(법령=(법령명,조) 교집합, 사례=사건번호 일치/한글 토큰 containment≥"
        f"{_CASE_CONTAIN_MIN}). 절대값보다 동일 매처 기준 변경 전후 비교로 해석한다.",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description="QA 평가셋 기반 retrieval hit-rate 측정")
    ap.add_argument("--n", type=int, default=120, help="샘플 문항 수 (--all 이면 무시)")
    ap.add_argument("--all", action="store_true", help="전체 문항 평가")
    ap.add_argument("--seed", type=int, default=20260606)
    ap.add_argument("--k", type=int, default=5, help="검색 top_k")
    ap.add_argument("--qa", type=Path, default=None, help="QA 평가셋 경로 (기본: 통합 코퍼스)")
    ap.add_argument("--results", type=Path, default=_PKG_ROOT / "eval" / "retrieval_eval_results.json")
    ap.add_argument("--report", type=Path, default=_PKG_ROOT / "eval" / "retrieval_eval_report.md")
    args = ap.parse_args()

    qa_path = args.qa or _qa_path()
    if not qa_path.exists():
        raise SystemExit(f"QA 평가셋을 찾을 수 없습니다: {qa_path}")

    rows = [json.loads(line) for line in qa_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not args.all and args.n < len(rows):
        rng = random.Random(args.seed)
        rows = rng.sample(rows, args.n)
        sample_info = f"{len(rows)}문항 (seed={args.seed}, 전체 {len(rows) if args.all else '1120'} 중 무작위)"
    else:
        sample_info = f"전체 {len(rows)}문항"

    print(f"검색기 워밍업 ...", flush=True)
    rag.warmup()
    print(f"평가 시작: {sample_info}, top_k={args.k}", flush=True)
    result = evaluate(rows, k=args.k)

    args.results.parent.mkdir(parents=True, exist_ok=True)
    args.results.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_report(result, args.report, sample_info)

    s = result["summary"]
    print("\n=== 결과 ===")
    print(f"전체 hit-rate@{s['k']}: {s['overall_hit_rate']}  ({s['questions_scored']}문항)")
    print(f"법령 hit-rate: {s['law_hit_rate']}  ({s['law_questions']}문항)")
    print(f"사례 hit-rate: {s['case_hit_rate']}  ({s['case_questions']}문항)")
    print(f"보고서: {args.report}")
    print(f"결과:   {args.results}")


if __name__ == "__main__":
    main()
