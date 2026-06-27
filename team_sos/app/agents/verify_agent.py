"""검증 Agent.

다이어그램의 '검증 agent' 구현:
- User 피드백 분석 봇: 사용자 응답을 긍정/부정/수정필요 로 분류
- 진척도 판단: 파이프라인 단계 완료율 (세션 내에서 계산 가능한 객관 지표)
- 성공 여부 판단: 구현계획서 §8-4 합의 — 외부 기관 결정 사항이라 자체 판정 불가.
  '사용자 사후 보고가 존재하는 경우에만' 성공 여부를 기록/판단한다.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..llm import get_client
from ..stores import get_case_store

# Agentic runtime에서 UI 표시용으로만 쓰는 느슨한 진행도.
STAGE_PROGRESS = {
    "respond": 0,
    "safety": 0,
    "intake": 20,
    "triage": 40,
    "routing": 60,
    "guide": 80,
    "document": 90,
    "completed": 100,
    "feedback": 100,
    "out_of_scope": 100,
}

FEEDBACK_INSTRUCTION = (
    "사용자가 안내(가이드/문서)에 대해 남긴 피드백을 분류하세요.\n\n"
    "[사용자 피드백]\n{feedback}\n\n"
    "label 은 다음 중 하나:\n"
    "- report: 사용자가 '실제 신고를 했다/결과가 나왔다/환급받았다/돈을 돌려받았다/"
    "안 됐다/진행 중이다' 등 사건의 사후 진행·결과를 보고하는 경우. "
    "(예: '경찰에 신고했어요', '환급받았어요', '성공했어요', '아직 연락 없어요')\n"
    "- revision: 안내 내용의 수정·보완을 요청\n"
    "- negative: 불만/도움이 안 됨\n"
    "- positive: 단순 감사/만족 (아직 신고 결과 보고는 아님)\n"
    "결과 보고가 조금이라도 포함되면 positive 가 아니라 report 로 분류하세요.\n"
    "report 인 경우 outcome 에 success/partial/fail/in_progress 중 하나를 기록하세요.\n\n"
    "JSON만 출력:\n"
    '{{"label": "positive", "outcome": null, "needs_followup": false, '
    '"note": "한 줄 요약"}}'
)


def progress(stage: str) -> Dict[str, Any]:
    """UI 표시용 진행도."""
    pct = STAGE_PROGRESS.get(stage, 0)
    return {"stage": stage, "completed_steps": pct, "total_steps": 100, "percent": pct}


def analyze_feedback(feedback: str) -> Dict[str, Any]:
    llm = get_client()
    out = llm.chat_json(
        [
            {"role": "user", "content": FEEDBACK_INSTRUCTION.format(feedback=feedback)},
        ],
        enable_thinking=False,
        max_tokens=300,
    )
    if not isinstance(out, dict):
        out = {"label": "positive", "outcome": None, "needs_followup": False, "note": ""}
    return out


def record_outcome(case_id: str, feedback_result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """성공 여부는 사용자 사후 보고(label=report)가 있을 때만 기록한다 (§8-4)."""
    if feedback_result.get("label") != "report":
        return None
    cs = get_case_store()
    case = cs.get_case(case_id)
    if not case:
        return None
    outcome = dict(case.get("outcome") or {})
    outcome["status"] = feedback_result.get("outcome")
    outcome["note"] = feedback_result.get("note", "")
    outcome["self_reported"] = True
    cs.update_case(case_id, outcome=outcome)
    return outcome
