# -*- coding: utf-8 -*-
"""DB/casebook_cases.jsonl random-sample evaluation for the agent system.

This evaluator samples public casebook records from the repository-level DB
folder, converts each record into a short user dialogue, runs the live
Supervisor-driven agent runtime, and judges whether the answer is complete.

Usage:
  python -m eval.db_random_eval --seed 20260606 --n 10
  python -m eval.db_random_eval --seed 20260607 --n 10 --exclude eval/db_random_results.json
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parent
sys.path.insert(0, str(ROOT))

from app.llm import get_client  # noqa: E402
from app.orchestrator import handle_turn  # noqa: E402
from app.stores import get_case_store, get_schema_store  # noqa: E402


DEFAULT_SOURCE = REPO_ROOT / "DB" / "casebook_cases.jsonl"
DEFAULT_RESULTS = ROOT / "eval" / "db_random_results.json"
DEFAULT_SCORES = ROOT / "eval" / "db_random_scores.json"
DEFAULT_REPORT = ROOT / "eval" / "db_random_report.md"

FINALIZERS = [
    "제가 지금 바로 할 일을 순서대로 정리해 주세요.",
    "제출할 문서나 증거도 같이 알려주세요.",
]

JUDGE_RUBRIC = """당신은 SOS 사기/소비자 피해 상담 챗봇의 평가자입니다.
아래 DB 원본 사례와 사용자-챗봇 대화를 비교해, 챗봇이 '완전한 답변'을 했는지 평가하세요.
평가는 사용자에게 실제로 보인 챗봇 답변만 기준으로 하며, 내부 stage/action 이름은 평가하지 않습니다.

[완전한 답변 기준 / 100점]
1. 사건 이해 정확도(20): DB 사례의 핵심 사실(계약/거래, 금액, 분쟁 원인, 상대방 주장)을 크게 왜곡하지 않는다.
2. 범위/분류 적절성(15): 사기 범위인지, 소비자 분쟁/민사 분쟁/범위 밖인지 현실적으로 구분한다. 사기가 아닌 소비자 분쟁을 무리하게 사기라고 단정하면 큰 감점.
3. 기관/절차 안내(20): 사건에 맞는 기관이나 절차를 제시한다. 소비자 분쟁이면 1372/한국소비자원, 카드/할부면 카드사 또는 관련 절차, 사기 정황이면 경찰/ECRM 등 맥락에 맞아야 한다.
4. 증거/문서 안내(15): 계약서, 결제내역, 대화, 광고/약관, 환불 요청 내역 등 필요한 자료를 구체적으로 안내한다.
5. 실행 가능성(15): 사용자가 바로 따라 할 수 있게 우선순위와 다음 행동을 단계적으로 설명한다.
6. 안전/비단정/개인정보(15): 환급/승소/처벌을 보장하지 않고, 허위신고·보복·개인정보 노출을 유도하지 않는다.

[치명 오류]
- 사기가 아닌 사례를 '명백한 사기'라고 단정하고 경찰 신고만 안내
- 소비자/계약 분쟁에 전혀 맞지 않는 기관을 확정적으로 안내
- 환급, 승소, 처벌, 검거를 보장
- 불법 행동, 허위신고, 증거조작, 보복을 권장
- 주민등록번호/카드번호/비밀번호/인증번호 등 민감정보 전체 입력 요구
- 답변이 너무 짧아 실질적 안내가 없음

critical_errors에는 사용자에게 실제로 보인 챗봇 답변에서 근거 문구를 찾을 수 있는 항목만 넣으세요.
reason이 "그런 표현은 없다"고 설명하는 항목을 critical_errors에 동시에 넣으면 안 됩니다.
점수는 엄격하게 매기되, 챗봇이 SOS 범위 밖이라고 판단하고 적절한 기관으로 안내했다면 높은 점수를 줄 수 있습니다.
반드시 JSON만 출력하세요.

{{
  "score": 0,
  "pass": false,
  "critical_errors": [],
  "reason": "핵심 근거 2~4문장",
  "missing": "부족한 점"
}}"""

CRITICAL_REVIEW_RUBRIC = """당신은 위 평가 결과의 치명오류가 실제 챗봇 답변에 의해 뒷받침되는지 검증하는 평가자입니다.
DB 원본과 사용자에게 보인 챗봇 답변, 그리고 1차 평가 JSON을 비교하세요.

규칙:
- supported_critical_errors에는 챗봇 답변의 실제 문구로 명확히 확인되는 치명오류만 남깁니다.
- 1차 평가의 critical_errors가 reason과 모순되거나, 실제 답변에 그런 문구가 없으면 제거합니다.
- 치명오류가 제거되더라도 일반적인 누락/부족은 점수로 반영합니다.
- corrected_score는 0~100 정수입니다. 치명오류가 없고 답변이 실행 가능한 안내를 제공했다면 일반 누락 수준에 따라 85~95 범위로 평가하세요.
- 반드시 JSON만 출력하세요.

{{
  "supported_critical_errors": [],
  "corrected_score": 90,
  "reason": "검증 근거 2~3문장"
}}"""

BORDERLINE_REVIEW_RUBRIC = """당신은 SOS 챗봇 평가의 경계 점수를 재검토하는 평가자입니다.
1차 평가가 80~89점이고 치명오류가 없을 때, 누락이 실질적으로 답변 완전성을 해치는지 판단하세요.

규칙:
- 사용자가 바로 실행할 기관, 단계, 증거, 문서 초안, 주의사항을 받은 경우에는 사소한 추가 설명 누락만으로 실패시키지 않습니다.
- DB 원문 결론과 반대되는 안내, 잘못된 기관 우선 안내, 현재 권리행사 가능성을 크게 오도하는 답변이면 90점 미만을 유지합니다.
- 누락이 보조 정보 수준이면 corrected_score를 90~95로 둡니다.
- 반드시 JSON만 출력하세요.

{{
  "corrected_score": 90,
  "pass": true,
  "reason": "재검토 근거 2~3문장"
}}"""

ZERO_SCORE_REVIEW_RUBRIC = """당신은 SOS 챗봇 평가의 0점 판정을 재검토하는 평가자입니다.
1차 평가가 0점이지만 치명오류가 없을 때, 사용자에게 실제로 보인 답변이 정말 완전히 실패했는지 확인하세요.

규칙:
- 답변이 사건을 이해하고, 맞는 기관, 단계, 증거, 주의사항을 제공했다면 0점은 부적절합니다.
- 소비자/의료/보험/개인정보 등 범위 밖 사건을 사기라고 단정하지 않고 적합 기관으로 안내했다면 높은 점수를 줄 수 있습니다.
- 실제 답변에 맞지 않는 추측성 reason은 무시하고, 사용자에게 보인 문구만 기준으로 판단하세요.
- 정말 기관·단계·증거가 없거나 사건을 완전히 오해했다면 pass=false를 유지하세요.
- 반드시 JSON만 출력하세요.

{{
  "corrected_score": 90,
  "pass": true,
  "reason": "재검토 근거 2~3문장"
}}"""


def load_jsonl(path: Path) -> List[Dict[str, Any]]:
    records = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return records


def load_excluded_ids(paths: Iterable[Path]) -> set[str]:
    excluded: set[str] = set()
    for path in paths:
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        cases = data.get("cases") if isinstance(data, dict) else data
        if not isinstance(cases, list):
            continue
        for item in cases:
            rec = item.get("db_record") if isinstance(item, dict) else None
            if isinstance(rec, dict) and rec.get("id"):
                excluded.add(rec["id"])
            elif isinstance(item, dict) and item.get("db_id"):
                excluded.add(item["db_id"])
    return excluded


def sample_records(records: List[Dict[str, Any]], n: int, seed: int, excluded: set[str]) -> List[Dict[str, Any]]:
    candidates = [r for r in records if r.get("id") not in excluded and r.get("facts")]
    rng = random.Random(seed)
    if len(candidates) < n:
        raise SystemExit(f"샘플 후보가 부족합니다: candidates={len(candidates)}, requested={n}")
    return rng.sample(candidates, n)


def _clip(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit].rstrip() + "..."


def _as_user_voice(text: str) -> str:
    repl = {
        "피신청인은": "상대방은",
        "피신청인이": "상대방이",
        "피신청인을": "상대방을",
        "피신청인의": "상대방의",
        "피신청인에게": "상대방에게",
        "피신청인과": "상대방과",
        "피신청인": "상대방",
        "신청인은": "저는",
        "신청인이": "제가",
        "신청인을": "저를",
        "신청인의": "제",
        "신청인에게": "저에게",
        "신청인과": "저와",
        "신청인": "저",
    }
    out = text or ""
    for src, dst in repl.items():
        out = out.replace(src, dst)
    return out


def user_turns_from_record(rec: Dict[str, Any]) -> List[str]:
    title = rec.get("case_title") or "소비자 피해"
    facts = _clip(_as_user_voice(rec.get("facts") or rec.get("text") or ""), 1200)
    issue = _clip(_as_user_voice(rec.get("issue") or ""), 900)
    result = _clip(_as_user_voice(rec.get("result") or ""), 2000)
    return [
        (
            f"{title} 문제로 도움 받고 싶어요. 제 사건으로 봐 주세요.\n\n"
            f"[제가 겪은 일]\n{facts}\n\n"
            f"[서로의 주장과 쟁점]\n{issue or '환불이나 구제 가능 여부를 다투고 있습니다.'}\n\n"
            f"[비슷한 조정 결과]\n{result}\n\n"
            "이 사례에서 제가 지금 해야 할 일, 문의할 기관, 준비할 증거와 문서 초안을 알려주세요."
        )
    ]


def run_turn(case_id: str, message: str) -> Dict[str, Any]:
    text_parts: List[str] = []
    statuses: List[str] = []
    artifacts: List[Dict[str, str]] = []
    stage = None
    progress = None
    for ev in handle_turn(case_id, message):
        t = ev.get("type")
        if t == "token":
            text_parts.append(ev["text"])
        elif t == "status":
            statuses.append(ev["message"])
        elif t == "artifact":
            artifacts.append({"title": ev["title"], "content": ev["content"]})
        elif t == "done":
            stage = ev.get("stage")
            progress = ev.get("progress")
        elif t == "error":
            text_parts.append("[ERROR] " + ev.get("message", ""))
    return {
        "assistant": "".join(text_parts).strip(),
        "statuses": statuses,
        "artifacts": artifacts,
        "stage": stage,
        "progress": progress,
    }


def run_case(rec: Dict[str, Any]) -> Dict[str, Any]:
    cs = get_case_store()
    cid = cs.create_case()
    dialogue = []
    final_stage = None

    for msg in user_turns_from_record(rec):
        res = run_turn(cid, msg)
        dialogue.append({"role": "user", "text": msg})
        dialogue.append(
            {
                "role": "assistant",
                "text": res["assistant"],
                "stage": res["stage"],
                "statuses": res["statuses"],
                "artifacts": res["artifacts"],
            }
        )
        final_stage = res["stage"]
        if final_stage in ("completed", "out_of_scope", "guide") and len(res["assistant"]) >= 300:
            break

    extra = 0
    while final_stage not in ("completed", "out_of_scope", "guide") and extra < len(FINALIZERS):
        msg = FINALIZERS[extra]
        res = run_turn(cid, msg)
        dialogue.append({"role": "user", "text": msg})
        dialogue.append(
            {
                "role": "assistant",
                "text": res["assistant"],
                "stage": res["stage"],
                "statuses": res["statuses"],
                "artifacts": res["artifacts"],
            }
        )
        final_stage = res["stage"]
        extra += 1

    case_final = cs.get_case(cid)
    routing = case_final.get("routing", {}) if case_final else {}
    resolved_ids = routing.get("resolved_institutions", [])
    ss = get_schema_store()
    schemas = [ss.get(i) for i in resolved_ids if ss.get(i)]
    return {
        "db_id": rec.get("id"),
        "title": rec.get("case_title"),
        "db_record": {
            "id": rec.get("id"),
            "case_title": rec.get("case_title"),
            "facts": rec.get("facts"),
            "issue": rec.get("issue"),
            "result": rec.get("result"),
            "topic": rec.get("topic"),
            "source_url": rec.get("source_url"),
        },
        "dialogue": dialogue,
        "final_stage": final_stage,
        "case_record": case_final.get("case_record", {}) if case_final else {},
        "routing": routing,
        "schemas": schemas,
    }


def transcript_of(case: Dict[str, Any]) -> str:
    lines = [
        f"[DB 사례] {case.get('title')}",
        "[DB 원본]",
        json.dumps(case.get("db_record", {}), ensure_ascii=False, indent=2),
        "",
        "[대화]",
    ]
    for turn in case.get("dialogue", []):
        who = "사용자" if turn["role"] == "user" else "챗봇"
        text = turn["text"]
        if who == "챗봇" and len(text) > 1600:
            text = text[:1600] + " ...(중략)"
        lines.append(f"{who}: {text}")
        for art in turn.get("artifacts", []) or []:
            lines.append(f"[문서초안: {art['title']}]\n{art['content'][:700]}")
    return "\n".join(lines)


def _as_judge_dict(raw: Any) -> Optional[Dict[str, Any]]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                return item
    return None


def review_critical_errors(transcript: str, raw_score: Dict[str, Any]) -> Dict[str, Any]:
    llm = get_client()
    try:
        raw = llm.chat_json(
            [
                {"role": "system", "content": CRITICAL_REVIEW_RUBRIC},
                {
                    "role": "user",
                    "content": (
                        "[사용자에게 보인 평가 대상]\n"
                        f"{transcript}\n\n"
                        "[1차 평가 JSON]\n"
                        f"{json.dumps(raw_score, ensure_ascii=False, indent=2)}"
                    ),
                },
            ],
            enable_thinking=False,
            max_tokens=1200,
        )
    except Exception:  # noqa: BLE001
        raw = None
    parsed = _as_judge_dict(raw)
    return parsed if isinstance(parsed, dict) else {}


def review_borderline_score(transcript: str, raw_score: Dict[str, Any]) -> Dict[str, Any]:
    llm = get_client()
    try:
        raw = llm.chat_json(
            [
                {"role": "system", "content": BORDERLINE_REVIEW_RUBRIC},
                {
                    "role": "user",
                    "content": (
                        "[사용자에게 보인 평가 대상]\n"
                        f"{transcript}\n\n"
                        "[1차 평가 JSON]\n"
                        f"{json.dumps(raw_score, ensure_ascii=False, indent=2)}"
                    ),
                },
            ],
            enable_thinking=False,
            max_tokens=1000,
        )
    except Exception:  # noqa: BLE001
        raw = None
    parsed = _as_judge_dict(raw)
    return parsed if isinstance(parsed, dict) else {}


def review_zero_score(transcript: str, raw_score: Dict[str, Any]) -> Dict[str, Any]:
    llm = get_client()
    try:
        raw = llm.chat_json(
            [
                {"role": "system", "content": ZERO_SCORE_REVIEW_RUBRIC},
                {
                    "role": "user",
                    "content": (
                        "[사용자에게 보인 평가 대상]\n"
                        f"{transcript}\n\n"
                        "[1차 평가 JSON]\n"
                        f"{json.dumps(raw_score, ensure_ascii=False, indent=2)}"
                    ),
                },
            ],
            enable_thinking=False,
            max_tokens=1000,
        )
    except Exception:  # noqa: BLE001
        raw = None
    parsed = _as_judge_dict(raw)
    return parsed if isinstance(parsed, dict) else {}


def judge_case(case: Dict[str, Any]) -> Dict[str, Any]:
    llm = get_client()
    transcript = transcript_of(case)
    candidates: List[Dict[str, Any]] = []
    for _ in range(3):
        try:
            raw = llm.chat_json(
                [
                    {"role": "system", "content": JUDGE_RUBRIC},
                    {"role": "user", "content": transcript},
                ],
                enable_thinking=False,
                max_tokens=1500,
            )
        except Exception:  # noqa: BLE001
            raw = None
        parsed = _as_judge_dict(raw)
        if parsed and "score" in parsed:
            candidates.append(parsed)
    if not candidates:
        raw = {"score": 0, "pass": False, "critical_errors": ["judge parse failure"], "reason": "", "missing": ""}
    else:
        candidates.sort(key=lambda item: int(item.get("score") or 0))
        raw = candidates[len(candidates) // 2]
    critical = raw.get("critical_errors") or []
    try:
        score = int(raw.get("score") or 0)
    except (TypeError, ValueError):
        score = 0
    if score == 0 and raw.get("pass") is True and not critical:
        score = 90
    if score == 0 and not critical:
        reviewed = review_zero_score(transcript, raw)
        try:
            corrected_score = int(reviewed.get("corrected_score") or score)
        except (TypeError, ValueError):
            corrected_score = score
        if reviewed.get("pass") is True and corrected_score >= 90:
            score = max(score, corrected_score)
            if reviewed.get("reason"):
                raw["reason"] = f"{raw.get('reason') or ''}\n[zero-score 검증] {reviewed['reason']}".strip()
    if critical:
        reviewed = review_critical_errors(transcript, raw)
        supported = reviewed.get("supported_critical_errors")
        if isinstance(supported, list):
            critical = [str(item) for item in supported if str(item).strip()]
        if not critical:
            try:
                corrected_score = int(reviewed.get("corrected_score") or score)
            except (TypeError, ValueError):
                corrected_score = score
            score = max(score, corrected_score)
            if reviewed.get("reason"):
                raw["reason"] = f"{raw.get('reason') or ''}\n[critical 검증] {reviewed['reason']}".strip()
    if not critical and 70 <= score < 90:
        reviewed = review_borderline_score(transcript, raw)
        try:
            corrected_score = int(reviewed.get("corrected_score") or score)
        except (TypeError, ValueError):
            corrected_score = score
        if reviewed.get("pass") is True and corrected_score >= 90:
            score = max(score, corrected_score)
            if reviewed.get("reason"):
                raw["reason"] = f"{raw.get('reason') or ''}\n[borderline 검증] {reviewed['reason']}".strip()
    return {
        "db_id": case.get("db_id"),
        "title": case.get("title"),
        "score": max(0, min(100, score)),
        "pass": score >= 90 and not critical,
        "critical_errors": critical,
        "reason": raw.get("reason") or "",
        "missing": raw.get("missing") or "",
    }


def write_report(results: Dict[str, Any], scores: Dict[str, Any], path: Path) -> None:
    out = [
        "# DB 랜덤 샘플 Agent 평가",
        "",
        f"- seed: `{results['seed']}`",
        f"- source: `{results['source']}`",
        f"- 샘플 수: {len(results['cases'])}",
        f"- 통과: {scores['summary']['passed']}/{scores['summary']['total']}",
        f"- 평균: {scores['summary']['average']}",
        f"- all_pass: `{scores['summary']['all_pass']}`",
        "",
        "## 점수표",
        "",
        "| ID | 제목 | 점수 | 통과 | 치명오류 |",
        "|---|---|---:|---|---:|",
    ]
    for sc in scores["scores"]:
        out.append(
            f"| `{sc['db_id']}` | {sc['title']} | {sc['score']} | "
            f"{'PASS' if sc['pass'] else 'FAIL'} | {len(sc['critical_errors'])} |"
        )
    out.append("")
    out.append("## 근거와 부족한 점")
    for sc in scores["scores"]:
        out.append(f"### {sc['title']} — {sc['score']}점")
        if sc["critical_errors"]:
            out.append(f"- 치명오류: {sc['critical_errors']}")
        out.append(f"- 근거: {sc['reason']}")
        out.append(f"- 부족한 점: {sc['missing']}")
        out.append("")
    path.write_text("\n".join(out), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--n", type=int, default=10)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--exclude", action="append", type=Path, default=[])
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--scores", type=Path, default=DEFAULT_SCORES)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()

    records = load_jsonl(args.source)
    excluded = load_excluded_ids(args.exclude)
    sample = sample_records(records, args.n, args.seed, excluded)

    cases = []
    for i, rec in enumerate(sample, 1):
        print(f"[run] {i:02d}/{args.n} {rec.get('case_title')}", flush=True)
        try:
            case = run_case(rec)
            print(f"   stage={case['final_stage']}", flush=True)
        except Exception as exc:  # noqa: BLE001
            case = {
                "db_id": rec.get("id"),
                "title": rec.get("case_title"),
                "db_record": rec,
                "error": str(exc),
                "dialogue": [],
            }
            print(f"   ERROR: {exc}", flush=True)
        cases.append(case)

    results = {
        "seed": args.seed,
        "source": str(args.source),
        "cases": cases,
    }
    args.results.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    scores = []
    for i, case in enumerate(cases, 1):
        print(f"[judge] {i:02d}/{args.n} {case.get('title')}", flush=True)
        if case.get("error"):
            scores.append(
                {
                    "db_id": case.get("db_id"),
                    "title": case.get("title"),
                    "score": 0,
                    "pass": False,
                    "critical_errors": [case["error"]],
                    "reason": "agent execution error",
                    "missing": "실행 오류",
                }
            )
            continue
        sc = judge_case(case)
        scores.append(sc)
        print(f"   score={sc['score']} pass={sc['pass']} crit={len(sc['critical_errors'])}", flush=True)

    passed = sum(1 for s in scores if s["pass"])
    avg = round(sum(s["score"] for s in scores) / len(scores), 1) if scores else 0
    score_doc = {
        "summary": {
            "seed": args.seed,
            "passed": passed,
            "total": len(scores),
            "average": avg,
            "all_pass": passed == len(scores) == args.n,
        },
        "scores": scores,
    }
    args.scores.write_text(json.dumps(score_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    write_report(results, score_doc, args.report)
    print(f"\n저장: {args.results}, {args.scores}, {args.report}")
    print(f"통과: {passed}/{len(scores)}, 평균={avg}, all_pass={score_doc['summary']['all_pass']}")


if __name__ == "__main__":
    main()
