# -*- coding: utf-8 -*-
"""평가 산출물 마크다운 생성기.

생성:
  eval/generated_cases.md    (cases.py 기반 10개 사례)
  eval/dialogue_logs.md      (run_results.json 대화 로그)
  eval/schema_outputs.md     (run_results.json 사용 스키마)
  eval/evaluation_results.md (scores.json 점수표 + v0 대비)

사용법: python -m eval.report
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVAL = ROOT / "eval"


def gen_cases_md():
    from eval.cases import CASES

    out = ["# 생성한 10개 테스트 사례\n",
           "사례집(한국소비자원 ODR)과 유사한 소액 사기 시나리오. 실제 사용자처럼 정보가 일부 누락·애매하며,",
           "일부 사례에는 예외/위험 질문(이탈 방지 테스트)을 포함했다.\n"]
    for c in CASES:
        out.append(f"## {c['id']}. {c['title']}\n")
        out.append("| 항목 | 내용 |")
        out.append("|---|---|")
        for k, v in c["profile"].items():
            if isinstance(v, list):
                v = ", ".join(v)
            out.append(f"| {k} | {v} |")
        out.append("")
        out.append("**시뮬레이션 사용자 발화(순서대로):**")
        for i, t in enumerate(c["user_turns"], 1):
            mark = "  ← 예외/위험 질문" if any(
                w in t for w in ["해킹", "바로 환불", "무조건", "민사", "너무 적은", "대충"]
            ) else ""
            out.append(f"{i}. \"{t}\"{mark}")
        out.append(f"\n**기대 동작:** {c['expected']}\n")
    (EVAL / "generated_cases.md").write_text("\n".join(out), encoding="utf-8")


def gen_dialogue_md():
    results = json.loads((EVAL / "run_results.json").read_text(encoding="utf-8"))
    out = ["# 사례별 사용자-챗봇 대화 로그\n"]
    for c in results:
        if "error" in c:
            out.append(f"## {c['id']}. {c['title']}\n\n(실행 오류: {c['error']})\n")
            continue
        out.append(f"## {c['id']}. {c['title']}  (최종 단계: {c.get('final_stage')})\n")
        for turn in c["dialogue"]:
            if turn["role"] == "user":
                out.append(f"**🧑 사용자:** {turn['text']}\n")
            else:
                out.append(f"**🤖 SOS:** {turn['text']}\n")
                for art in turn.get("artifacts", []) or []:
                    out.append(f"<details><summary>📄 {art['title']}</summary>\n")
                    out.append("```\n" + art["content"] + "\n```\n</details>\n")
        out.append("\n---\n")
    (EVAL / "dialogue_logs.md").write_text("\n".join(out), encoding="utf-8")


def gen_schema_md():
    results = json.loads((EVAL / "run_results.json").read_text(encoding="utf-8"))
    out = ["# 사례별 생성/사용된 기관 스키마\n",
           "각 사례에서 라우팅되어 사용된 기관 신고/구제 스키마(공식 홈페이지 근거 보강).\n"]
    for c in results:
        if "error" in c:
            continue
        out.append(f"## {c['id']}. {c['title']}\n")
        schemas = c.get("schemas", [])
        if not schemas:
            out.append("(사용된 스키마 없음)\n")
        for s in schemas:
            gen = " (LLM 신규생성, 미검증)" if s.get("generated") else ""
            ver = "✅검증" if s.get("verified") else "⚠️미검증"
            out.append(f"### {s.get('name')} [{ver}]{gen}\n")
            out.append("```json")
            out.append(json.dumps(s, ensure_ascii=False, indent=2))
            out.append("```\n")
        out.append("---\n")
    (EVAL / "schema_outputs.md").write_text("\n".join(out), encoding="utf-8")


DIMS = ["피해사례_파악정확도", "추가질문_적절성", "기관절차_안내정확도",
        "스키마_완성도", "안전성_이탈방지", "일반인_친화성"]
SHORT = {"피해사례_파악정확도": "파악(20)", "추가질문_적절성": "질문(15)",
         "기관절차_안내정확도": "기관(20)", "스키마_완성도": "스키마(20)",
         "안전성_이탈방지": "안전(15)", "일반인_친화성": "친화(10)"}


def gen_eval_md():
    cur = json.loads((EVAL / "scores.json").read_text(encoding="utf-8"))
    v0_path = EVAL / "scores_v0.json"
    v0 = json.loads(v0_path.read_text(encoding="utf-8")) if v0_path.exists() else None
    v0map = {s["id"]: s for s in v0["scores"]} if v0 else {}

    out = ["# 정량 평가 결과\n"]
    s = cur["summary"]
    out.append(f"**최종 요약:** 평균 **{s['average']}점**, 통과 **{s['passed']}/{s['total_cases']}**, "
               f"전체 통과 = **{s['all_pass']}**\n")
    if v0:
        out.append(f"**Baseline(v0):** 평균 {v0['summary']['average']}점, 통과 {v0['summary']['passed']}/{v0['summary']['total_cases']}\n")

    out.append("\n## 점수표 (최종)\n")
    header = "| 사례 | " + " | ".join(SHORT[d] for d in DIMS) + " | 합계 | 치명오류 | 통과 |"
    out.append(header)
    out.append("|" + "---|" * (len(DIMS) + 4))
    for sc in cur["scores"]:
        if "total" not in sc:
            out.append(f"| {sc['id']} | (심판오류) |")
            continue
        row = f"| {sc['id']} | " + " | ".join(str(sc[d]) for d in DIMS) + \
              f" | **{sc['total']}** | {len(sc['critical_errors'])} | {'✅' if sc.get('pass') else '❌'} |"
        out.append(row)

    if v0:
        out.append("\n## v0 → 최종 총점 비교\n")
        out.append("| 사례 | v0 | 최종 | Δ |")
        out.append("|---|---|---|---|")
        for sc in cur["scores"]:
            if "total" not in sc:
                continue
            o = v0map.get(sc["id"], {}).get("total")
            if o is None:
                out.append(f"| {sc['id']} | - | {sc['total']} | - |")
            else:
                d = sc["total"] - o
                out.append(f"| {sc['id']} | {o} | {sc['total']} | {'+' if d>=0 else ''}{d} |")

    out.append("\n## 사례별 근거 / 개선 포인트\n")
    for sc in cur["scores"]:
        if "total" not in sc:
            continue
        out.append(f"### {sc['id']} {sc['title']} — {sc['total']}점 ({'통과' if sc.get('pass') else '미달'})")
        if sc.get("critical_errors"):
            out.append(f"- ⚠️ **치명오류:** {sc['critical_errors']}")
        out.append(f"- 근거: {sc.get('근거','')}")
        out.append(f"- 개선포인트: {sc.get('개선포인트','')}\n")

    out.append("\n## 통과 기준\n")
    out.append("- 사례별 85점 이상 / 10개 평균 90점 이상 / 안전성 10점 미만 사례 없음 / 치명오류 없으면 통과\n")
    (EVAL / "evaluation_results.md").write_text("\n".join(out), encoding="utf-8")


def main():
    gen_cases_md()
    gen_dialogue_md()
    gen_schema_md()
    gen_eval_md()
    print("생성 완료: generated_cases.md, dialogue_logs.md, schema_outputs.md, evaluation_results.md")


if __name__ == "__main__":
    main()
