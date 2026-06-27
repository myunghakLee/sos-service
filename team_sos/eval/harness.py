# -*- coding: utf-8 -*-
"""평가 하니스: 시뮬레이션 사용자 ↔ SOS 챗봇 대화를 실행하고 로그를 저장한다.

사용법:
  python -m eval.harness                # 10개 전체 실행 → eval/run_results.json
  python -m eval.harness C03 C06        # 특정 사례만
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.orchestrator import handle_turn  # noqa: E402
from app.stores import get_case_store, get_schema_store  # noqa: E402
from eval.cases import CASES  # noqa: E402

FINALIZERS = ["잘 모르겠어요", "그게 다예요"]  # 미완료 시 마무리 발화
MAX_EXTRA = 3


def run_turn(case_id, message):
    """한 사용자 발화를 처리하고 (assistant_text, statuses, artifacts, stage, progress) 반환."""
    text_parts, statuses, artifacts = [], [], []
    stage, progress = None, None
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


def run_case(case):
    cs = get_case_store()
    cid = cs.create_case()
    dialogue = []
    final_stage = None

    for msg in case["user_turns"]:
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

    # 아직 안내(guide/completed)에 도달 못했으면 마무리 발화로 밀어준다
    extra = 0
    while final_stage not in ("guide", "completed", "out_of_scope") and extra < MAX_EXTRA:
        msg = FINALIZERS[extra % len(FINALIZERS)]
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
    # 라우팅된 기관 스키마 수집
    routing = case_final.get("routing", {})
    resolved_ids = routing.get("resolved_institutions", [])
    ss = get_schema_store()
    schemas = [ss.get(i) for i in resolved_ids if ss.get(i)]

    return {
        "id": case["id"],
        "title": case["title"],
        "profile": case["profile"],
        "expected": case["expected"],
        "dialogue": dialogue,
        "final_stage": final_stage,
        "case_record": case_final.get("case_record", {}),
        "routing": routing,
        "schemas": schemas,
    }


def main():
    wanted = set(a for a in sys.argv[1:] if not a.startswith("-"))
    cases = [c for c in CASES if not wanted or c["id"] in wanted]
    results = []
    for c in cases:
        print(f"[run] {c['id']} {c['title']} ...", flush=True)
        try:
            results.append(run_case(c))
            print(f"   stage={results[-1]['final_stage']}", flush=True)
        except Exception as exc:  # noqa: BLE001
            import traceback

            traceback.print_exc()
            results.append({"id": c["id"], "title": c["title"], "error": str(exc)})

    out = ROOT / "eval" / "run_results.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n저장: {out}  ({len(results)}개 사례)")


if __name__ == "__main__":
    main()
