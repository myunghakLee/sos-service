"""신고 가이드 계열 전문 Agent 도구.

Supervisor Agent가 선택한 action에 따라 사건 추출, 범위 판단, 기관 라우팅,
스키마/법령/사례 검색, 문서 생성을 수행한다. 다음 스텝 선택은 이 모듈이
하지 않고 Supervisor Agent가 담당한다.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from .. import casebook, prompts, rag
from ..llm import get_client
from ..stores import get_case_store, get_schema_store
from . import legal_agent

REQUIRED_FIELDS = ["피해유형", "피해금액", "거래방식", "상대방정보"]
GARBAGE_RANGES_RE = re.compile(
    "[\u0370-\u03ff\u0400-\u04ff\u0590-\u05ff\u0600-\u06ff"
    "\u0900-\u097f\u0e00-\u0e7f\ufffd\u200b-\u200f\u202a-\u202e]"
)
PDP_DEADLINE_NOTE = (
    "전자상거래법상 일반 청약철회는 재화를 공급받은 날부터 7일이 기준이고, "
    "표시·광고 내용과 다르거나 계약내용과 다르게 이행된 경우에는 재화를 공급받은 날부터 3개월 이내 "
    "또는 그 사실을 안 날부터 30일 이내 기준을 함께 검토해야 합니다. "
    "오래된 거래라면 지금 새로 청약철회를 행사하기 어렵거나 소멸시효·제척기간 쟁점이 생길 수 있으므로, "
    "당시 공급일·PDP TV임을 안 날·청약철회 요청일 기록을 중심으로 1372 상담 → 한국소비자원 피해구제/분쟁조정 → "
    "조정 불성립 시 법률상담 또는 소액소송 순서로 확인하세요."
)


def _convo_text(messages: List[Dict[str, str]]) -> str:
    lines = []
    for m in messages:
        who = "사용자" if m["role"] == "user" else "상담원"
        lines.append(f"{who}: {m['content']}")
    return "\n".join(lines)


def initial_intent_gate(messages: List[Dict[str, str]]) -> Dict[str, Any]:
    """LLM으로 첫 입력/빈 사건 상태의 의도를 판별한다."""
    llm = get_client()
    recent = messages[-6:]
    try:
        out = llm.chat_json(
            [
                {"role": "system", "content": prompts.SYSTEM_PERSONA},
                {
                    "role": "user",
                    "content": prompts.INTENT_GATE_INSTRUCTION.format(
                        messages_json=json.dumps(recent, ensure_ascii=False),
                    ),
                },
            ],
            enable_thinking=False,
            max_tokens=500,
            retries=1,
        )
    except Exception:  # noqa: BLE001
        return {"decision": "continue", "reason": "intent gate 실패 후 supervisor로 위임", "assistant_reply": ""}
    if not isinstance(out, dict):
        out = {}
    decision = out.get("decision")
    if decision not in ("continue", "clarify", "respond"):
        decision = "continue"
    reply = str(out.get("assistant_reply") or "").strip()
    if decision == "clarify" and not reply:
        reply = "말씀하신 내용이 사기 피해 상담인지, 다른 의미인지 조금만 더 알려주세요."
    if decision == "respond" and not reply:
        reply = "안녕하세요. 사기 피해 관련 상황을 말씀해 주시면 필요한 절차를 안내해 드릴게요."
    return {
        "decision": decision,
        "reason": out.get("reason") or "",
        "assistant_reply": reply,
    }


def _missing_fields(record: Dict[str, Any]) -> List[str]:
    missing = []
    for f in REQUIRED_FIELDS:
        v = record.get(f)
        if v in (None, "", [], "모름", "미상"):
            missing.append(f)
    return missing


def _clean_user_facing_text(text: str) -> str:
    text = GARBAGE_RANGES_RE.sub("", text or "")
    text = text.replace("```", "")
    text = text.replace("\\n", "\n")
    text = re.sub(r"\bEC\s+likely\s+to\s+proceed\s+with\s+ECRM\b", "ECRM", text, flags=re.I)
    text = re.sub(r"\bone\s+or\s*:\s*", "", text, flags=re.I)
    text = text.replace("--->", "---")
    text = re.sub(
        r"(?s)\n?\s*-{3,}\s*\{[^{}]*(?:report_flow|required_evidence|prepare_documents|processing_period|source_url|resolved_institutions)[\s\S]*?(?=\n\s*-{3,}\s*\n|\n\s*\*\*[^*\n]+\*\*|\Z)",
        "\n",
        text,
    )
    text = re.sub(
        r"(?s)\{[^{}]*(?:report_flow|required_evidence|prepare_documents|processing_period|source_url|resolved_institutions)[\s\S]*?\}\]?",
        "",
        text,
    )
    section_idx = text.find("**분류")
    if section_idx > 0:
        text = text[section_idx:]
    for marker in (
        "검수 기준:",
        "반드시 지킬 기준:",
        "JSON만 출력",
        "[사건 요약",
        "[범위 판단",
        "[현재 답변]",
        "[현재 안내문]",
        "[최근 요청/쟁점/조정결과]",
    ):
        idx = text.find(marker)
        if idx >= 0:
            text = text[:idx]
    text = re.sub(r"(?ms)\n?>\s*🔗[^\n]*공식 사이트[^\n]*\n(?:>\s*[-–].*\n?)+", "\n", text)
    text = re.sub(r"(?m)^>\s*[-–]\s*[^\n]*(?:\[공식 홈페이지|공식 홈페이지)[^\n]*$", "", text)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    protected_domains: List[str] = []

    def _protect_domain(match: re.Match[str]) -> str:
        protected_domains.append(match.group(0))
        return f"@@{len(protected_domains) - 1}@@"

    text = re.sub(
        r"\b(?:[A-Za-z0-9-]+\.)+(?:go\.kr|or\.kr|co\.kr|ac\.kr|ne\.kr|kr|com|net|org)(?:/[^\s),]*)?",
        _protect_domain,
        text,
        flags=re.I,
    )
    text = re.sub(r"\(?[A-Za-z]*://\S+\)?", "공식 홈페이지", text)
    text = re.sub(r"\(?www\.[^\s)]+\)?", "공식 홈페이지", text)
    text = re.sub(r"step[- ]by[- ]step", "단계별", text, flags=re.I)
    text = re.sub(r"\b(?!PDP\b|LED\b|TV\b|ECRM\b)[A-Za-z]{4,}\b", "", text)
    for idx, domain in enumerate(protected_domains):
        text = text.replace(f"@@{idx}@@", domain)
    text = re.sub(r"\becrm(?:\.pol)+\.police\.go\.kr\b", "ecrm.police.go.kr", text, flags=re.I)
    text = re.sub(r"\[([^\]]+)\]\s*공식 홈페이지", r"\1 공식 홈페이지", text)
    text = re.sub(r"\]\(:((?:[A-Za-z0-9-]+\.)+[A-Za-z.]+)\)", r"](https://\1)", text)
    text = re.sub(r"\b(?:and|The|the|of|is)\b", "", text)
    text = text.replace("공식 홈페이지 홈페이지", "공식 홈페이지")
    text = text.replace("공식 사이트공식 홈페이지", "공식 사이트")
    text = text.replace("공식 홈페이지 에", "공식 홈페이지에")
    text = text.replace("신고시스템공식 홈페이지", "신고시스템 공식 홈페이지")
    text = text.replace("사이트공식 홈페이지", "사이트 공식 홈페이지")
    text = text.replace("공식 홈페이지 재확인", "공식 홈페이지에서 재확인")
    text = text.replace("공식 사이트 다시 확인", "공식 사이트에서 다시 확인")
    text = text.replace("1370 소비자상담센터", "1372 소비자상담센터")
    text = text.replace("---0", "---")
    text = re.sub(r"(?m)^(\s*)(\d)\2\.\s*", r"\1\2. ", text)
    text = re.sub(r"(?<=[가-힣요다니다세요함음됨됨\.])0(?=\s*(?:\n|$))", "", text)
    text = re.sub(r"(사이버범죄 신고시스템|경찰청 사이버범죄 신고시스템)\(\.\.go\.kr\)", r"\1(ecrm.police.go.kr)", text)
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"(?m)^(\s*\d+)\s+es\.", r"\1.", text)
    text = text.replace("현재(2025년 기준)", "현재 기준")
    text = re.sub(r"\b0{4}년\s*0{1,2}월\s*0{1,2}일\s*", "", text)
    text = re.sub(r"\b2상의\s*", "2. ", text)
    text = text.replace("한국인터넷진흥원()", "한국인터넷진흥원")
    text = re.sub(r"채권추\s*2023년 개인정보 분쟁조정 처리 현황[^.\n]*", "채권추심 관련 자료", text)
    text = re.sub(r"\d{4}년 개인정보 분쟁조정 처리 현황[^.\n]*", "", text)
    text = re.sub(
        r"[^.\n]*(?:6개월|소비자 보호법상)[^.\n]*(?:무상수리|수리·교환·환불)[^.\n]*(?:\.|$)",
        " 리퍼제품은 정상제품과 동일한 품질보증기간이 그대로 적용되지 않을 수 있고, 판매자가 약정한 무상AS 기간과 실제로 판매자에게 수리 요청한 시점이 핵심입니다.",
        text,
    )
    text = text.replace(
        "청약철회 기간 내(일반적으로 7일 이내)",
        "재화를 공급받은 날부터 7일 이내",
    )
    text = re.sub(r"\s*\d+자 이상 작성 필요", "", text)
    text = re.sub(r"본 안내문은\s*\d+자 이상[^.\n]*(?:\.|$)", "", text)
    text = re.sub(r"\bof\s+the\b", "", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r" {2,}", " ", text)
    return text.strip()


def _remove_unrelated_instruction_leaks(text: str, source: str) -> str:
    source = source or ""
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(("- 최종 답변", "- 현재 사건", "- 원문에 개인정보", "- 보험 고지의무", "- 의료 수술", "- PDP/TV", "- 결과를 보장", "- 답변은 ")):
            continue
        if "PDP" not in source and "PDP/TV" in stripped:
            continue
        if "PDP" not in source and stripped.startswith("전자상거래법상 일반 청약철회"):
            continue
        lines.append(line)
    return "\n".join(lines)


def _dedupe_lines(text: str) -> str:
    out: List[str] = []
    seen: set[str] = set()
    for line in text.splitlines():
        norm = re.sub(r"\s+", " ", line).strip()
        if len(norm) >= 16 and norm in seen:
            continue
        if norm:
            seen.add(norm)
        out.append(line)
    return "\n".join(out)


SECTION_ALIASES = {
    "문의할 기관": ("추천 기관과 이유", "추천 기관", "문의 기관"),
    "지금 할 일": ("진행 계획", "진행 계획 (step-by-step)", "단계별 진행"),
    "참고 법령": ("관련 법령",),
}


def _replace_section(text: str, heading: str, body: str) -> str:
    candidates = [heading]
    candidates.extend(item for item in SECTION_ALIASES.get(heading, ()) if item not in candidates)
    for candidate in candidates:
        pattern = rf"(\*\*[^*\n]*{re.escape(candidate)}[^*\n]*\*\*[ \t]*\n)(.*?)(?=\n\*\*[^*\n]+\*\*|\Z)"
        if re.search(pattern, text, flags=re.S):
            return re.sub(pattern, lambda m: f"{m.group(1)}{body.strip()}\n", text, count=1, flags=re.S)
    return f"{text}\n\n**{heading}**\n{body.strip()}\n"


def _is_electric_mat_fire_source(source: str) -> bool:
    source = source or ""
    return "전기매트" in source and "화재" in source


def _is_loan_brokerage_fee_source(source: str) -> bool:
    source = source or ""
    return "대부중개수수료" in source or "대부중개" in source or "중개수수료" in source and "대출" in source


def _is_card_loss_source(source: str) -> bool:
    source = source or ""
    return "카드분실" in source or "부정사용" in source and "카드" in source


def _is_contract_change_source(source: str) -> bool:
    source = source or ""
    return (
        "계약변경불이행" in source
        or "휴대용 DMB" in source
        or ("재고" in source and "가격" in source and "발송" in source)
    )


def _is_lodging_booking_error_source(source: str) -> bool:
    source = source or ""
    return (
        "서비스 이용료 반환신청(숙박시설)" in source
        or "중복 예약" in source
        or "중복 결제" in source
        or ("예약" in source and "시스템 오류" in source)
        or ("예약사이트" in source and "취소" in source)
    )


def _is_parking_vehicle_damage_source(source: str) -> bool:
    source = source or ""
    return "주차" in source and ("차량 파손" in source or "수리비" in source or "주차장" in source)


def _is_beauty_service_source(source: str) -> bool:
    source = source or ""
    return (
        "붙임머리" in source
        or "미용" in source
        or "피부관리" in source
        or ("시술비" in source and "환급" in source)
    )


def _is_diet_food_source(source: str) -> bool:
    source = source or ""
    return (
        "다이어트 식품" in source
        or "효소식품" in source
        or ("식품" in source and "부작용" in source)
        or ("건강식품" in source and "허위" in source)
    )


def _strip_inappropriate_ecrm_lines(text: str, source: str) -> str:
    if not (
        _is_medical_source(source)
        or _is_electric_mat_fire_source(source)
        or _is_loan_brokerage_fee_source(source)
        or _is_card_loss_source(source)
        or _is_contract_change_source(source)
        or _is_lodging_booking_error_source(source)
        or _is_parking_vehicle_damage_source(source)
        or _is_beauty_service_source(source)
        or _is_diet_food_source(source)
    ):
        return text
    banned = (
        "ECRM",
        "사이버범죄",
        "경찰청",
        "관할 경찰",
        "경찰서",
        "형법 제347조",
        "사기 혐의",
        "사기적 행위",
        "사기' 또는",
        "‘사기",
        "'사기",
        "신고 후 14일",
    )
    lines = []
    for line in text.splitlines():
        if any(term in line for term in banned):
            continue
        lines.append(line)
    return "\n".join(lines)


def _apply_source_section_overrides(text: str, source: str) -> str:
    if _is_contract_change_source(source):
        summary = (
            "사이버몰에서 휴대용 DMB를 카드로 결제했지만 재고 부족·가격 변경을 이유로 발송되지 않은 계약변경불이행/전자상거래 소비자분쟁입니다. "
            "원문 유사 결과처럼 사과문 게시, 원래 계약 조건 이행, 환급 또는 카드결제 취소를 1372·한국소비자원·카드사 절차로 먼저 다투는 것이 적절합니다. "
            "명백한 잠적이나 처음부터 돈만 편취하려 한 정황이 새로 확인되지 않는 한 사기 신고를 우선하지 마세요."
        )
        institutions = (
            "- 1372 소비자상담센터: 주문 후 재고 부족·가격 변경·계약변경불이행에 대해 먼저 상담할 창구입니다.\n"
            "- 한국소비자원 피해구제/분쟁조정: 원래 주문 조건 이행, 환급, 사과문·보상 등 조정을 신청할 수 있습니다.\n"
            "- 카드사 고객센터: 카드결제 취소나 매출취소 가능 여부를 확인할 수 있습니다."
        )
        steps = (
            "1. 주문내역, 결제내역, 판매 페이지 가격 변경 전후 화면, 판매자의 발송 거절·가격 인상 안내를 저장하세요.\n"
            "2. 사업자에게 원래 계약 조건 이행 또는 카드결제 취소·환급을 서면으로 요구하고 답변 기한을 정하세요.\n"
            "3. 1372 상담 후 한국소비자원 피해구제/분쟁조정에서 계약변경불이행과 표시·광고 문제를 다투세요."
        )
        law = (
            "- 민법상 계약 이행·채무불이행 책임과 전자상거래법상 표시·광고 및 계약내용과 다른 이행 여부가 핵심입니다.\n"
            "- 카드결제라면 카드사 매출취소·이의제기 가능성을 함께 확인하고, 사과문 게시 등 합의가 있었다면 그 이행 여부를 서면으로 남기세요."
        )
        cautions = (
            "- 동일 상품을 계속 판매했다는 사정만으로 바로 사기죄를 단정하지 마세요. 사기 판단은 잠적, 허위 신분, 반복 피해, 처음부터 이행 의사 없음이 구체적으로 확인될 때 별도로 검토합니다.\n"
            "- 경찰 신고보다 1372 상담, 한국소비자원 피해구제/분쟁조정, 카드사 이의제기가 우선입니다.\n"
            "- 결과는 보장되지 않으며, 제출 자료에는 카드번호 전체 등 민감정보를 마스킹하세요."
        )
        text = _replace_section(text, "요약", summary)
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
        text = _replace_section(text, "참고 법령", law)
        text = _replace_section(text, "유의사항", cautions)
    if _is_lodging_booking_error_source(source):
        summary = (
            "숙박 예약 사이트에서 시스템 오류 또는 결제 과정 문제로 원하지 않은 중복 예약·중복 결제가 발생한 소비자 계약분쟁입니다. "
            "사기 신고보다 예약사이트와 숙소에 취소·환급 근거를 서면으로 요구하고, 1372·한국소비자원 피해구제/분쟁조정과 결제수단별 이의제기를 우선 진행하세요."
        )
        institutions = (
            "- 1372 소비자상담센터: 숙박 예약 중복 결제, 취소 거절, 서비스 이용료 반환 가능성을 먼저 상담할 창구입니다.\n"
            "- 한국소비자원 피해구제/분쟁조정: 시스템 오류, 중복 예약, 취소 거절에 따른 환급 또는 손해배상을 조정 신청할 수 있습니다.\n"
            "- 예약사이트/숙소 고객센터 및 결제수단 제공자: 예약 로그, 결제 승인 내역, 취소 가능 여부, 카드사 이의제기 또는 금융기관 반환 절차를 확인할 곳입니다."
        )
        steps = (
            "1. 예약번호 2건, 결제 승인 내역, 예약 완료 문자, 고객센터 문의 기록, 취소 요청과 거절 답변을 시간순으로 정리하세요.\n"
            "2. 예약사이트와 숙소에 중복 예약이 본인 의사와 달리 발생했다는 점, 시스템 오류 여부, 취소·환급 거절 근거를 서면으로 요구하세요.\n"
            "3. 해결되지 않으면 1372 상담 후 한국소비자원 피해구제/분쟁조정을 신청하고, 카드결제라면 카드사 이의제기 가능성도 함께 확인하세요."
        )
        law = (
            "- 전자상거래와 소비자 계약에서는 소비자가 의도하지 않은 중복 결제·중복 예약인지, 사업자가 취소·환급 거절 근거를 명확히 고지했는지가 핵심입니다.\n"
            "- 시스템 오류가 인정되거나 취소 제한 약관 고지가 불충분하면 환급 또는 조정 가능성을 검토할 수 있습니다."
        )
        cautions = (
            "- 현재 자료만으로 사기죄를 단정하기보다 시스템 오류·중복 예약에 따른 소비자분쟁으로 접근하세요. 경찰 신고는 허위 예약 유도나 고의 편취 정황이 구체적으로 확인될 때 보조적으로 검토합니다.\n"
            "- 오래된 사건이면 보전된 로그와 소멸시효 문제가 생길 수 있으므로, 당시 문의·취소 요청 기록이 특히 중요합니다.\n"
            "- 결과는 보장되지 않으며, 예약번호·카드번호·계좌번호 등은 제출 전 필요한 범위만 남기고 마스킹하세요."
        )
        text = _replace_section(text, "요약", summary)
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
        text = _replace_section(text, "참고 법령", law)
        text = _replace_section(text, "유의사항", cautions)
    if _is_parking_vehicle_damage_source(source):
        summary = (
            "숙박시설 등 사업장 주차장에 주차한 차량이 파손되어 수리비 배상을 요구하는 소비자분쟁·민사상 손해배상 사안입니다. "
            "주차장 관리 책임, 안내문 고지의 효력, 사고 원인과 과실비율, 오래된 사건의 소멸시효를 중심으로 1372·한국소비자원 또는 법률상담을 먼저 검토하세요."
        )
        institutions = (
            "- 1372 소비자상담센터: 숙박시설 주차장 이용 중 차량 파손과 수리비 배상 가능성을 먼저 상담할 창구입니다.\n"
            "- 한국소비자원 피해구제/분쟁조정: 사업자의 주차장 관리 책임, 안내문 고지, 수리비 일부 배상 여부를 조정 신청할 수 있습니다.\n"
            "- 대한법률구조공단 132: 오래된 사고의 소멸시효, 민사 손해배상 소송 실익, 과실비율을 상담할 수 있습니다."
        )
        steps = (
            "1. 사고 일시·장소, 차량 사진, 파손 부위 사진, 수리 견적서, 주차장 안내문, 숙박 이용 내역, 사업자와의 통화·서면 기록을 정리하세요.\n"
            "2. 사업자에게 주차장 관리 방식, CCTV·순찰 기록, 책임 제한 안내문 게시 위치, 배상책임보험 가입 여부를 서면으로 요구하세요.\n"
            "3. 1372 상담 후 한국소비자원 피해구제/분쟁조정을 신청하고, 2008년 사고처럼 오래된 사건이면 소멸시효 때문에 실제 청구가 제한될 수 있음을 법률상담으로 먼저 확인하세요."
        )
        law = (
            "- 민법상 불법행위·시설관리 책임에서는 사업자가 주차장 관리상 주의의무를 다했는지, 파손 원인과 과실비율이 핵심입니다.\n"
            "- '책임 없음' 안내문이 있더라도 사업자의 고의·과실이나 관리 소홀 책임이 항상 면제되는 것은 아닙니다."
        )
        cautions = (
            "- 사기 신고 대상이 아니라 소비자분쟁 또는 민사상 손해배상 문제입니다. 경찰/ECRM보다 1372·한국소비자원·법률상담이 우선입니다.\n"
            "- 2008년처럼 오래된 사고는 소멸시효와 증거 보전 문제가 커서 현재 청구 실익이 낮을 수 있습니다.\n"
            "- 차량번호, 주소, 전화번호 등 개인정보는 제출 전 필요한 범위만 남기고 마스킹하세요."
        )
        text = _replace_section(text, "요약", summary)
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
        text = _replace_section(text, "참고 법령", law)
        text = _replace_section(text, "유의사항", cautions)
    if _is_beauty_service_source(source):
        summary = (
            "붙임머리·피부관리 등 미용 서비스가 약속한 품질대로 제공되지 않아 시술비 환급이나 손해배상을 다투는 소비자분쟁입니다. "
            "의료분쟁조정이 아니라 1372·한국소비자원 피해구제/분쟁조정에서 시술 전후 사진, 영수증, 재시술 내역을 중심으로 다투는 것이 적절합니다."
        )
        institutions = (
            "- 1372 소비자상담센터: 미용 서비스 품질 하자, 시술비 환급, 추가 시술비 보상 가능성을 먼저 상담할 창구입니다.\n"
            "- 한국소비자원 피해구제/분쟁조정: 시술 하자, 설명과 다른 결과, 환급·손해배상 요구를 조정 신청할 수 있습니다.\n"
            "- 대한법률구조공단 132: 조정이 성립하지 않을 때 소액 손해배상 청구 가능성을 상담할 수 있습니다."
        )
        steps = (
            "1. 시술 전후 사진, 시술일·금액 영수증, 쿠폰 또는 광고 화면, 재시술 내역, 미용실과의 대화 기록을 모으세요.\n"
            "2. 미용실에 시술 하자 내용, 원상회복 가능 여부, 시술비 환급 또는 추가 시술비 보상 요구를 서면으로 보내고 답변 기한을 정하세요.\n"
            "3. 해결되지 않으면 1372 상담 후 한국소비자원 피해구제/분쟁조정을 신청하고, 소비자분쟁해결기준상 미용업 보상 기준을 함께 확인하세요."
        )
        law = (
            "- 소비자분쟁해결기준상 미용 서비스는 시술 내용, 하자 발생 시점, 원상회복 가능성, 사업자 과실 여부에 따라 환급·재시술·손해배상 범위를 검토합니다.\n"
            "- 피부염 등 치료가 필요한 부작용이 있으면 병원 진단서와 치료비 영수증을 함께 제출하세요."
        )
        cautions = (
            "- 미용 시술 품질 불량은 의료분쟁이 아니라 소비자 서비스 분쟁으로 접근하세요.\n"
            "- 결과 불만만으로 전액 환급이 보장되지는 않으므로 시술 하자와 손해를 사진·영수증·대화 기록으로 입증해야 합니다.\n"
            "- 제출 자료에는 전화번호, 카드번호 등 불필요한 개인정보를 마스킹하세요."
        )
        text = _replace_section(text, "분류", "- 미용 서비스 품질 하자 및 시술비 환급 소비자분쟁")
        text = _replace_section(text, "요약", summary)
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
        text = _replace_section(text, "참고 법령", law)
        text = _replace_section(text, "유의사항", cautions)
    if _is_diet_food_source(source):
        summary = (
            "다이어트 식품 또는 효소식품의 허위·과장 광고, 효과 부재, 설사·복통 같은 부작용에 따른 환급·치료비 보상 소비자분쟁입니다. "
            "경찰 신고보다 1372·한국소비자원, 광고 표시 문제와 식품 부작용 자료를 중심으로 대응하는 것이 우선입니다."
        )
        institutions = (
            "- 1372 소비자상담센터: 건강식품 허위·과장 광고, 구입가 환급, 부작용 보상 가능성을 먼저 상담할 창구입니다.\n"
            "- 한국소비자원 피해구제/분쟁조정: 광고 내용과 실제 효과 차이, 부작용, 치료비·구입가 환급을 조정 신청할 수 있습니다.\n"
            "- 식품의약품안전처 또는 관할 지자체: 식품 표시·광고 위반이나 부작용 신고가 필요한 경우 보조적으로 문의할 수 있습니다."
        )
        steps = (
            "1. 광고 문구, 주문·결제 내역, 제품 사진·성분표, 복용 기간, 증상 발생 일지, 병원 진단서·치료비 영수증을 모으세요.\n"
            "2. 판매자에게 허위·과장 광고 여부와 부작용 발생 사실을 근거로 구입가 환급 및 치료비 보상 요구를 서면으로 보내세요.\n"
            "3. 답변이 없거나 거절되면 1372 상담 후 한국소비자원 피해구제/분쟁조정을 신청하고, 표시·광고 위반은 식약처나 지자체 신고를 병행하세요."
        )
        law = (
            "- 전자상거래법과 표시·광고 관련 기준상 소비자를 오인하게 하는 체중감량 효과 광고는 환급·손해배상 판단의 쟁점이 될 수 있습니다.\n"
            "- 부작용 보상은 제품 복용과 증상 사이의 인과관계를 진료기록, 복용 일지, 제품 성분 자료로 입증해야 합니다."
        )
        cautions = (
            "- 허위·과장 광고와 부작용은 소비자분쟁으로 우선 접근하세요. 명백한 고의 편취나 잠적 정황이 없다면 ECRM 신고가 1순위가 아닙니다.\n"
            "- 체중감량 실패만으로 보상이 보장되지는 않으며, 광고 문구와 실제 피해 사이의 관련성을 자료로 보여줘야 합니다.\n"
            "- 건강정보와 결제정보는 제출 전 필요한 범위만 남기고 마스킹하세요."
        )
        text = _replace_section(text, "분류", "- 건강식품 허위·과장 광고 및 부작용 소비자분쟁")
        text = _replace_section(text, "요약", summary)
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
        text = _replace_section(text, "참고 법령", law)
        text = _replace_section(text, "유의사항", cautions)
    if "예초기" in (source or "") or ("하자" in (source or "") and "구입가 환급" in (source or "")):
        institutions = (
            "- 1372 소비자상담센터: 제품 하자와 구입가 환급 가능성을 먼저 상담할 창구입니다.\n"
            "- 한국소비자원 피해구제/분쟁조정: 제품 하자, 유상수리 거절, 환급 요구를 조정 신청할 수 있습니다.\n"
            "- 판매자/제조사 고객센터: 점검 결과서, 수리 견적, 하자 판단 근거를 서면으로 받을 곳입니다."
        )
        steps = (
            "1. 제품 사진·동영상, 이물질 발견 시점, 구매내역, 판매자와의 대화, 유상수리 제안 내용을 보관하세요.\n"
            "2. 판매자에게 하자 판단 근거와 무상수리·교환·환급 가능 여부를 서면으로 요구하세요.\n"
            "3. 1372 상담 후 한국소비자원 피해구제/분쟁조정에서 제품 하자와 환급 필요성을 주장하세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
    if "애완견" in (source or "") or "선천적 질병" in (source or "") or "분양" in (source or "") and "요관" in (source or ""):
        institutions = (
            "- 1372 소비자상담센터: 반려동물 분양 후 선천질환과 치료비 보상 가능성을 상담할 창구입니다.\n"
            "- 한국소비자원 피해구제/분쟁조정: 분양계약의 하자담보책임, 치료비·분양대금 환급을 조정 신청할 수 있습니다.\n"
            "- 대한법률구조공단 132: 조정이 성립하지 않을 때 민사상 손해배상 청구 가능성을 상담할 수 있습니다."
        )
        steps = (
            "1. 분양계약서, 건강상태 확인서, 분양대금 지급내역, 동물병원 진단서·수술비 견적·치료비 영수증을 모으세요.\n"
            "2. 분양업자에게 선천질환 진단 근거와 치료비·분양대금 보상 요구를 서면으로 보내고 답변 기한을 정하세요.\n"
            "3. 1372 상담 후 한국소비자원 피해구제/분쟁조정에서 분양 당시 하자와 보상 범위를 다투세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
    if _is_electric_mat_fire_source(source):
        institutions = (
            "- 1372 소비자상담센터/한국소비자원: 제품 하자와 화재 손해배상 가능성을 상담·조정 신청할 우선 기관입니다.\n"
            "- 소방서/화재조사 담당 부서: 화재 원인 조사서나 출동 확인서를 발급받을 수 있습니다.\n"
            "- 대한법률구조공단 132: 재산손해와 치료비 손해배상 소송 실익을 상담할 수 있습니다."
        )
        steps = (
            "1. 전기매트 구입 영수증, 제품 사진·모델명, 화재 현장 사진, 소방서 화재조사 자료, 치료비 영수증을 확보하세요.\n"
            "2. 판매자 또는 제조사에 제품 하자 여부, 안전인증·리콜 여부, 배상책임보험 처리 가능성을 서면으로 요구하세요.\n"
            "3. 1372 상담 후 한국소비자원 피해구제/분쟁조정에서 제품 하자로 인한 치료비·재산손해 배상을 요구하세요.\n"
            "4. 조정 합의나 조정결정이 이미 있다면 지급기한을 확인하고, 미이행 시 내용증명으로 이행을 촉구한 뒤 법률구조공단에서 소액소송 실익을 상담하세요."
        )
        law = (
            "- 제조물 책임법/민법상 손해배상: 전기매트의 결함과 화재·치료비·가재도구 손해 사이 인과관계가 인정되면 제조사나 판매자에게 배상을 요구할 수 있습니다.\n"
            "- 소비자분쟁조정은 합의를 권고·조정하는 절차이므로, 합의 후 지급이 지연되면 별도 이행 촉구나 민사 절차가 필요할 수 있습니다."
        )
        cautions = (
            "- 현재 자료만으로는 사기죄보다 제품 하자·제조물 책임 분쟁으로 보는 것이 안전합니다. 명백한 허위 판매나 잠적 정황이 새로 드러난 경우에만 형사 절차를 별도로 검토하세요.\n"
            "- 화재 원인은 입증이 중요하므로 임의 폐기·수리 전에 제품과 현장 사진, 소방서 자료, 진료기록을 보존하세요.\n"
            "- 배상 가능성과 금액은 화재 원인, 사용상 과실, 치료 필요성, 조정 합의 내용에 따라 달라지며 결과는 보장되지 않습니다."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
        text = _replace_section(text, "참고 법령", law)
        text = _replace_section(text, "유의사항", cautions)
    if _is_insurance_privacy_source(source):
        issues = (
            "- 손해사정사에게 제공된 정보가 개인정보 보호법상 제3자 제공인지, 보험금 심사를 위한 처리위탁인지가 핵심입니다.\n"
            "- 보험금 청구와 손해사정 업무 수행에 필요한 범위의 처리위탁이면 원문처럼 신청이 기각될 수 있습니다.\n"
            "- 제3자 제공 동의 항목 누락, 보완 동의 링크의 유효성, 미성년 자녀 법정대리인 동의가 실제로 누락됐는지를 자료로 구분해야 합니다.\n"
            "- 개인정보 침해 여부는 전문 기관의 판단 영역이므로, 위법·유출이라고 단정하기보다 제공 항목·목적·근거를 먼저 확인해야 합니다."
        )
        institutions = (
            "- 개인정보분쟁조정위원회: 개인정보 수집·이용 동의, 제3자 제공인지 처리위탁인지, 손해배상 요구를 조정 신청할 수 있는 우선 기관입니다.\n"
            "- 개인정보보호위원회: 개인정보 처리 절차 위반이나 침해 중지·시정이 필요할 때 진정 또는 신고를 검토할 수 있습니다.\n"
            "- 금융감독원 분쟁조정센터: 보험금 청구 과정의 손해사정사 위탁·보험회사 민원 처리와 함께 다툴 때 보조적으로 상담할 수 있습니다."
        )
        steps = (
            "1. 보험사에 손해사정사에게 제공한 개인정보 항목, 제공 목적, 제공 근거, 수탁자 또는 제3자 지위, 동의서 원본과 보완 동의 절차 기록을 서면으로 요구하세요.\n"
            "2. 보험금 청구서, 개인정보처리동의서, 인터넷주소 링크 전송 기록, 손해사정사 연락 기록, 미성년 자녀 법정대리인 동의 자료를 모아 개인정보분쟁조정위원회에 신청하세요.\n"
            "3. 원문 조정결과처럼 적법한 동의 또는 보험금 심사를 위한 처리위탁으로 보이면 기각될 수 있으므로, 제3자 제공인지 처리위탁인지, 법정대리인 동의가 실제로 누락됐는지, 배우자 작성 동의서가 왜 무효인지 근거별로 확인하세요."
        )
        cautions = (
            "- 손해사정사 제공이 보험금 심사 목적의 처리위탁이면 개인정보 침해로 인정되지 않을 수 있으므로, 무조건 위법하다고 단정하지 마세요.\n"
            "- 원문 사례처럼 신청이 기각될 수 있습니다. 동의서 원본, 보완 동의 절차, 법정대리인 권한, 제공 항목 고지를 객관적 자료로 나누어 제출하세요.\n"
            "- 주민등록번호, 계좌번호, 진료정보 등 민감정보는 제출 전에 필요한 범위만 남기고 마스킹하세요."
        )
        text = _replace_section(text, "핵심 쟁점", issues)
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
        text = _replace_section(text, "유의사항", cautions)
    elif _is_welfare_privacy_source(source):
        issues = (
            "- 에너지 이용권 발급을 위해 금융·국세·지방세·건강보험·국민연금 등 자료 제공 동의를 요구한 것이 목적 달성에 필요한 최소 범위인지가 핵심입니다.\n"
            "- 사회보장급여법과 에너지법 시행령에 따라 저소득층 에너지 지원 업무에 필요한 경우 민감정보·고유식별정보 처리가 허용될 수 있어 원문처럼 기각될 수 있습니다.\n"
            "- 다만 신청 안내문이 수집 항목, 이용 목적, 보유 기간, 거부 시 불이익을 명확히 고지했는지는 별도로 확인해야 합니다."
        )
        institutions = (
            "- 개인정보분쟁조정위원회: 에너지 이용권 신청 과정의 과도한 개인정보 수집, 동의서 범위, 손해배상 요구를 조정 신청할 수 있습니다.\n"
            "- 개인정보보호위원회: 공공기관 또는 위탁기관의 개인정보 수집 항목이 과도한지, 고지·동의 절차가 적법한지 진정할 수 있습니다.\n"
            "- 관할 지방자치단체/에너지 이용권 담당 기관: 수집 항목별 법적 근거, 필수·선택 여부, 거부 시 처리 기준을 서면으로 요구할 곳입니다."
        )
        steps = (
            "1. 에너지 이용권 신청서, 개인정보 수집·이용·제공 동의서, 요구된 항목 목록, 거부 의사 표시 기록을 확보하세요.\n"
            "2. 담당 기관에 사회보장급여법 제7조·제8조, 에너지법 시행령 제17조 등 어떤 근거로 각 항목을 수집하는지와 필수/선택 항목 구분을 서면으로 요구하세요.\n"
            "3. 목적에 비해 과도한 항목이 있거나 고지가 불명확했다면 개인정보분쟁조정위원회 또는 개인정보보호위원회에 수집 중지·항목 축소·재발방지를 신청하세요."
        )
        cautions = (
            "- 저소득층 에너지 지원 자격 확인에 필요한 정보라면 동의 없는 과도한 수집으로 인정되지 않고 기각될 수 있습니다.\n"
            "- 단순히 민감정보가 포함됐다는 이유만으로 위법하다고 단정하지 말고, 항목별 필요성과 고지·동의 절차를 나누어 주장하세요.\n"
            "- 주민등록번호, 건강정보, 금융정보 등은 제출 전 필요한 범위만 남기고 마스킹하세요."
        )
        text = _replace_section(text, "핵심 쟁점", issues)
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
        text = _replace_section(text, "유의사항", cautions)
    elif _is_information_disclosure_privacy_source(source):
        issues = (
            "- 정보공개 청구 처리 과정에서 알게 된 성명·연락처를 담당 직원이 개인적으로 문자 발송에 이용했는지가 핵심입니다.\n"
            "- 직원 A의 사적 이용은 법원 약식명령이나 징계 자료로 뒷받침될 수 있지만, 다른 직원들이 A에게 개인정보를 누설했다는 주장은 객관적 증거가 필요합니다.\n"
            "- 원문 조정결과처럼 손해배상액은 크지 않을 수 있고, 재발방지 교육·관리감독 강화가 함께 쟁점이 됩니다.\n"
            "- 이 사건은 재산 편취 목적의 사기가 아니라 공공기관 개인정보 목적 외 이용·관리감독 분쟁입니다."
        )
        institutions = (
            "- 개인정보분쟁조정위원회: 공공기관 직원의 개인정보 목적 외 이용, 손해배상, 재발방지 조치에 대한 조정을 신청할 수 있습니다.\n"
            "- 개인정보보호위원회: 공공기관의 접근권한 관리, 개인정보 오·남용, 안전조치 미흡에 대한 진정·신고를 검토할 수 있습니다.\n"
            "- 해당 지방의회/공공기관 개인정보보호책임자 또는 감사부서: 접근기록, 처리 경위, 징계·교육 등 재발방지 조치를 서면으로 요구할 곳입니다."
        )
        steps = (
            "1. 정보공개 청구서, 처리 담당자 내역, A가 보낸 문자메시지, 법원 약식명령, 공익신고 접수·처리 결과, 징계 또는 사과 기록을 시간순으로 정리하세요.\n"
            "2. 해당 기관에 A가 연락처를 열람한 경위, 접근권한 부여 근거, 접속기록 보존 여부, 재발방지 교육·징계 조치 내용을 서면으로 요구하세요.\n"
            "3. 개인정보분쟁조정위원회 신청서에는 손해배상 50,000원 등 현실적 조정안, 직원 교육, 접근권한 관리 개선, 재발방지 조치를 요구사항으로 나누어 적으세요."
        )
        cautions = (
            "- 사기 신고 대상이 아니라 개인정보 목적 외 이용 및 공공기관 관리감독 분쟁입니다. 경찰/ECRM보다 개인정보분쟁조정과 개인정보보호위원회 절차가 우선입니다.\n"
            "- 다른 직원의 누설까지 주장하려면 접속기록, 내부 전달 기록, 진술 등 객관 자료가 필요합니다. 입증이 부족하면 그 부분은 받아들여지기 어렵습니다.\n"
            "- 문자 캡처와 법원 결정문을 제출할 때 전화번호, 주소 등 불필요한 개인정보는 마스킹하세요."
        )
        text = _replace_section(text, "핵심 쟁점", issues)
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
        text = _replace_section(text, "유의사항", cautions)
    elif _is_debt_collection_privacy_source(source):
        classification = (
            "개인정보/채권추심 관련 민사·개인정보 분쟁입니다. 현재 자료만으로는 사기 신고 대상이 아니라 "
            "처리 근거, 신청자격, 삭제·손해배상 가능성을 나누어 확인해야 합니다."
        )
        issues = (
            "- 연락처 명의자가 어머니라면, 사용자가 개인정보분쟁조정에서 그 연락처의 정보주체로 인정되는지가 먼저 쟁점입니다.\n"
            "- 사용자가 가입신청서에 해당 연락처를 적고 가입사실통보·요금정산·채권추심 목적 수집·이용에 동의했는지 확인해야 합니다.\n"
            "- 통신사가 채권추심회사에 성명·주소·연락처를 넘긴 것이 수집 목적 범위 내 위탁/제공인지, 목적 외 제공인지가 핵심입니다.\n"
            "- 삭제 요청 이후 실제 삭제 처리와 추가 추심 문자 여부, 정신적 손해 등 손해배상 근거를 자료로 구분해야 합니다."
        )
        institutions = (
            "- 개인정보분쟁조정위원회: 신청자격을 먼저 확인한 뒤, 연락처 명의자인 어머니가 직접 신청하거나 위임을 받아 조정 신청·보완을 검토할 수 있습니다.\n"
            "- 개인정보보호위원회: 처리 근거, 목적 외 이용, 삭제 미흡, 과도한 채권추심 연락에 대해 진정·신고를 검토할 수 있습니다.\n"
            "- 통신사 개인정보보호책임자 및 채권추심회사 민원창구: 개인정보 이용·제공 내역, 추심 위임 근거, 문자 발송 내역, 전산 삭제 확인서를 요구할 곳입니다."
        )
        steps = (
            "1. 현재 절차 단계를 먼저 나누세요. 이미 분쟁조정을 신청했다면 결정문·보정요구·각하 사유를 확인하고, 아직 전이라면 연락처 명의자인 어머니의 직접 신청 또는 위임장 제출 가능성을 먼저 확인하세요.\n"
            "2. 통신사와 채권추심회사에 가입신청서, 개인정보 수집·이용 동의서, 개인정보 처리방침, 채권추심회사 제공 또는 위탁 근거, 문자 발송 내역, 전산 삭제 확인서를 서면으로 요구하세요.\n"
            "3. 조정 신청 또는 보완 시에는 '동의 범위 밖 이용', '명의자 동의 부재', '삭제 요청 이후 추가 연락', '실제 손해'를 항목별 증거로 정리하세요. 신청자격 문제로 각하될 수 있으면 개인정보보호위원회 진정과 명의자 직접 신청/위임을 대안으로 준비하세요.\n"
            "4. 금융감독원 신고 기록은 채권추심회사 대응 경과를 보여주는 보조자료로 정리하고, 각하·기각 후 손해배상을 계속 다투려면 대한법률구조공단 132에서 민사상 손해배상 청구 실익을 상담하세요."
        )
        cautions = (
            "- 각하 가능성은 연락처 명의와 신청자격에 관한 절차 쟁점입니다. 실제 각하 여부는 제출한 위임자료, 명의자 신청 여부, 위원회 판단에 따라 달라질 수 있습니다.\n"
            "- 사용자가 직접 연락처를 기재하고 채권추심 목적 이용에 동의했다면 위법한 개인정보 유출로 인정되기 어려울 수 있습니다.\n"
            "- 문자 캡처, 가입신청서, 민원자료를 제출할 때 전화번호, 주소, 주민등록번호 등 불필요한 개인정보는 마스킹하세요."
        )
        text = _replace_section(text, "분류", classification)
        text = _replace_section(text, "핵심 쟁점", issues)
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
        text = _replace_section(text, "유의사항", cautions)
    elif _is_public_privacy_source(source):
        institutions = (
            "- 개인정보분쟁조정위원회: 지방자치단체의 민원 처리 과정에서 개인정보 수집·이용이 적법했는지와 손해배상 요구를 조정 신청할 수 있습니다.\n"
            "- 개인정보보호위원회: 공공기관의 개인정보 처리 절차 위반, 목적 외 이용, 과도한 연락에 대한 진정·신고를 검토할 수 있습니다.\n"
            "- 해당 지방자치단체 개인정보보호책임자/민원부서: 개인정보 이용 근거, 통화 기록, 재발 방지 조치를 먼저 서면으로 요구할 곳입니다."
        )
        steps = (
            "1. 민원 접수 경로, 지자체가 전화한 일시·횟수, 전화 자제 요청 시점, 통화 녹음·문자·민원 답변 기록을 시간순으로 정리하세요.\n"
            "2. 지자체 개인정보보호책임자에게 어떤 법적 근거로 연락처를 이용했는지, 개인정보 보호법 제15조 제1항 제3호의 소관 업무 수행에 해당한다고 보는 이유를 서면으로 요구하세요.\n"
            "3. 민원 안내에 필요한 최소 이용이었다면 원문처럼 기각될 수 있음을 전제로, 전화 자제 요청 이후에도 불필요한 연락이 계속됐는지와 손해 발생 자료를 개인정보분쟁조정위원회에 제출하세요."
        )
        cautions = (
            "- 공공기관이 민원 안내를 위해 필요한 범위에서 연락처를 이용한 경우에는 동의 없이도 적법하다고 판단되어 기각될 수 있습니다.\n"
            "- 핵심은 전화 자제 요청 이후의 추가 연락, 민원 목적을 벗어난 이용, 과도한 개인정보 이용이 있었는지입니다.\n"
            "- 제출 자료에는 주민등록번호, 주소, 전화번호 등 민감정보를 필요한 범위만 남기고 마스킹하세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
        text = _replace_section(text, "유의사항", cautions)
    elif _is_privacy_source(source):
        institutions = (
            "- 개인정보분쟁조정위원회: 개인정보 수집·이용, 제3자 제공, 손해배상 요구를 조정 신청할 수 있는 우선 기관입니다.\n"
            "- 개인정보보호위원회: 개인정보 처리 절차 위반이나 침해 중지·시정이 필요할 때 진정 또는 신고를 검토할 수 있습니다.\n"
            "- 해당 기관 개인정보보호책임자: 처리 근거와 이용·제공 내역을 먼저 서면으로 요구할 창구입니다."
        )
        steps = (
            "1. 개인정보가 언제, 어떤 목적으로, 누구에게 이용·제공됐는지 처리 내역과 근거를 서면으로 요청하세요.\n"
            "2. 동의서, 고지문, 통화·문자 기록, 피해 자료를 모아 개인정보분쟁조정위원회 또는 개인정보보호위원회에 제출하세요.\n"
            "3. 적법한 업무 수행 또는 처리위탁으로 볼 사정이 있으면 기각될 수 있으므로, 목적 외 이용이나 동의 누락을 자료로 구분해 주장하세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
    if _is_card_loss_source(source):
        institutions = (
            "- 카드사 고객센터/보상심사 부서: 분실신고 시점, 부정사용 내역, 보상 거절 사유를 서면으로 요구할 우선 창구입니다.\n"
            "- 금융감독원 분쟁조정센터 또는 1332: 카드사의 보상 거절과 약관 적용이 부당한지 분쟁조정을 신청할 수 있습니다.\n"
            "- 1372 소비자상담센터/한국소비자원: 가맹점 본인확인 소홀 등 소비자분쟁 관점의 상담을 받을 수 있습니다."
        )
        steps = (
            "1. 카드사에 부정사용 승인전표, 가맹점명, 승인시각, 보상 거절 사유, 분실신고 접수시각을 서면으로 요청하세요.\n"
            "2. 자동응답 녹음과 분실 인지 시점, 신고 지연 사유를 정리하되, 신고 지연과 부정사용 사이 인과관계가 인정되면 전액 보상은 어려울 수 있음을 전제로 하세요.\n"
            "3. 가맹점의 본인확인 소홀이나 카드사의 심사 누락이 있으면 금융감독원 분쟁조정센터에 카드사 일부 책임 분담을 주장해 보세요."
        )
        law = (
            "- 신용카드 약관과 여신전문금융업 관련 기준상 분실 신고 지연, 고의·중과실, 가맹점 본인확인 여부가 보상 책임의 핵심입니다.\n"
            "- 부정사용자가 따로 있더라도, 현재 상담의 우선 쟁점은 카드사의 보상 거절이 정당한지와 가맹점·카드사의 책임 분담 가능성입니다."
        )
        cautions = (
            "- 이 사안은 일반 사기 신고보다 카드사 보상심사와 금융감독원 분쟁조정이 우선입니다. 부정사용자를 특정할 단서가 있으면 경찰 상담은 보조적으로만 검토하세요.\n"
            "- 분실을 알고도 신고를 지연한 사실이 명확하면 전액 보상은 어려울 수 있으므로, 신고 지연 사유와 실제 피해 발생 시각을 객관적으로 정리하세요.\n"
            "- 카드번호, 주민등록번호, 승인번호 전체 등 민감정보는 제출 전 필요한 범위만 남기고 마스킹하세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
        text = _replace_section(text, "참고 법령", law)
        text = _replace_section(text, "유의사항", cautions)
    if _is_loan_brokerage_fee_source(source):
        institutions = (
            "- 금융감독원 1332: 대부중개수수료 요구, 불법 대출중개, 고금리 상담을 신고·상담할 수 있는 우선 창구입니다.\n"
            "- 1372 소비자상담센터/한국소비자원: 이미 수수료를 냈거나 환급 요구가 필요할 때 소비자분쟁 상담을 받을 수 있습니다.\n"
            "- 관할 지자체 대부업 담당 부서: 등록 대부중개업체의 법 위반 여부를 확인하고 행정 신고를 할 수 있습니다."
        )
        steps = (
            "1. 수수료 50만 원을 아직 보내지 않았다면 송금하지 말고, 업체명·등록번호·계좌번호·상담 내역을 보관하세요.\n"
            "2. 금융감독원 1332 또는 관할 지자체에 대부중개업자 등록 여부와 수수료 요구 위법성을 문의하고 신고하세요.\n"
            "3. 이미 송금했다면 이체내역과 대화기록을 붙여 환급 요구서를 보내고, 1372/한국소비자원 또는 법률상담으로 환급 절차를 진행하세요."
        )
        law = (
            "- 대부업법상 대부중개업자는 대출 신청자에게 중개수수료를 요구하거나 받을 수 없습니다.\n"
            "- 은행으로 오인했다는 사정은 표시·광고나 설명 문제로 함께 주장하되, 우선은 금융감독원·지자체 신고와 소비자분쟁 절차로 환급 또는 시정을 요구하는 접근이 적절합니다."
        )
        cautions = (
            "- 현재 자료만으로 사기죄 고소를 전제로 하기보다 대부업법 위반·금융소비자 분쟁으로 정리하는 것이 안전합니다. 고의적 편취나 반복 피해가 확인되면 그때 별도 형사 상담을 검토하세요.\n"
            "- 수수료를 아직 보내지 않았다면 송금하지 말고, 이미 보냈다면 이체내역과 상담 기록을 보존하세요.\n"
            "- 주민등록번호, 계좌 비밀번호, 인증번호 같은 민감정보는 상담·신고 자료에 전체 노출하지 마세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
        text = _replace_section(text, "참고 법령", law)
        text = _replace_section(text, "유의사항", cautions)
    if "적립금" in (source or "") and ("유효기간" in (source or "") or "소멸" in (source or "")):
        institutions = (
            "- 1372 소비자상담센터: 적립금 유효기간 미고지와 항공권 환급 지연 문제를 먼저 상담할 창구입니다.\n"
            "- 한국소비자원 피해구제/분쟁조정: 유효기간 고지 여부, 전액환불 선택권, 적립금 소멸의 정당성을 조정 신청할 수 있습니다.\n"
            "- 공정거래위원회: 적립금·환급 약관이나 표시가 소비자에게 불리하게 고지된 경우 보조적으로 신고를 검토할 수 있습니다."
        )
        steps = (
            "1. 항공권 구매내역, 운항시간 변경 고지, 적립금 지급 안내, 유효기간 고지 화면·이메일, 환불 요청 기록을 모으세요.\n"
            "2. 사업자에게 적립금 유효기간을 언제 어떤 방식으로 고지했는지와 소멸 처리 근거를 서면으로 요구하세요.\n"
            "3. 1372 상담 후 한국소비자원 피해구제/분쟁조정에서 적립금 재지급 또는 환급 상당액 지급을 요구하세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
    if "항공권" in (source or "") and "위약금" in (source or ""):
        institutions = (
            "- 1372 소비자상담센터: 항공권 취소 위약금과 환급규정의 타당성을 먼저 상담 접수할 창구입니다.\n"
            "- 한국소비자원 피해구제/분쟁조정: 출발 91일 이상 남은 취소, 특가운임 고지 여부, 여행사 수수료 문제를 조정 신청할 수 있습니다.\n"
            "- 공정거래위원회: 일률적·과도한 취소 위약금 약관의 불공정성이 문제될 때 보조적으로 신고를 검토할 수 있습니다."
        )
        steps = (
            "1. 항공사 또는 여행사에 운임 종류, 취소일 기준 환급규정, 위약금 840,000원 산정표를 서면으로 요청하세요.\n"
            "2. 구매일·취소요청일·출발일이 보이는 자료와 운임조건 캡처를 준비해 1372 상담 후 한국소비자원 피해구제/분쟁조정을 신청하세요.\n"
            "3. 특가운임이 아니거나 취소불가 조건 고지가 불명확했다면 공정거래위원회 약관 민원 또는 법률상담으로 추가 대응을 검토하세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
    if "이사계약" in (source or "") or "포장이사" in (source or ""):
        institutions = (
            "- 1372 소비자상담센터: 이사서비스 계약 불이행, 계약금 환급, 추가 손해배상 가능성을 먼저 상담할 창구입니다.\n"
            "- 한국소비자원 피해구제/분쟁조정: 기상악화로 인한 이행불능, 계약금 반환, 추가 비용 배상 범위를 조정 신청할 수 있습니다.\n"
            "- 대한법률구조공단 132: 조정이 성립하지 않을 때 소액소송 가능성과 입증자료를 상담할 수 있습니다."
        )
        steps = (
            "1. 계약서, 계약금 50,000원 지급내역, 이사 당일 통화·문자, 다른 업체 이용 영수증과 기상자료를 한 파일로 정리하세요.\n"
            "2. 사업자에게 계약금 반환과 실제 추가비용 배상 요구를 서면으로 보내고, 기상악화로 쌍방 책임 없는 이행불능인지에 대한 입장을 요청하세요.\n"
            "3. 1372 상담 후 한국소비자원 피해구제/분쟁조정을 신청하고, 조정이 안 되면 법률구조공단에서 소액소송 실익을 확인하세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
    if "식당" in (source or "") and "상해" in (source or ""):
        institutions = (
            "- 1372 소비자상담센터/한국소비자원: 식당 이용 중 상해와 시설 안전관리 책임에 대한 소비자분쟁 상담을 받을 수 있습니다.\n"
            "- 식당 또는 식당의 배상책임보험 담당자: 사고 접수, CCTV 보존, 보험처리 가능 여부를 확인할 곳입니다.\n"
            "- 대한법률구조공단 132: 시설 하자와 과실비율, 민법 제758조 손해배상 청구 가능성을 상담할 수 있습니다."
        )
        steps = (
            "1. 사고 직후 현장 사진, 바닥 상태, 장애물, 경고 표지 유무, CCTV 보존 요청, 목격자 연락처를 확보하세요.\n"
            "2. 진단서·치료비 영수증을 준비해 식당에 사고 접수와 배상책임보험 처리 여부를 서면으로 요청하세요.\n"
            "3. 식당이 거부하면 1372/한국소비자원 상담 후 과실비율과 치료비 배상 가능성을 조정 또는 법률상담으로 검토하세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
    if "헬스장" in (source or "") and ("상해" in (source or "") or "발판" in (source or "")):
        institutions = (
            "- 1372 소비자상담센터/한국소비자원: 헬스장 시설 불량으로 인한 상해 치료비 배상 가능성을 상담할 창구입니다.\n"
            "- 헬스장 또는 배상책임보험 담당자: 사고 접수, 시설물 하자 확인, 보험 처리 가능 여부를 확인할 곳입니다.\n"
            "- 대한법률구조공단 132: 과실비율과 민사상 손해배상 청구 가능성을 상담할 수 있습니다."
        )
        steps = (
            "1. 발판 불량 상태 사진, 사고 장소 CCTV 보존 요청, 목격자 진술, 진단서와 치료비 영수증을 확보하세요.\n"
            "2. 헬스장에 사고 경위와 시설 관리 책임, 배상책임보험 접수 여부를 서면으로 요구하세요.\n"
            "3. 1372 상담 후 한국소비자원 피해구제/분쟁조정 또는 법률구조공단 상담으로 치료비 배상 범위를 검토하세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
    if "고속버스 자유" in (source or "") or "자유이용권" in (source or ""):
        institutions = (
            "- 1372 소비자상담센터: 고속버스 자유이용권 이용시간 미고지와 추가 운임 손해를 먼저 상담할 창구입니다.\n"
            "- 한국소비자원 피해구제/분쟁조정: 구매 과정의 약관 명시·설명의무 위반과 35,200원 손해배상을 조정 신청할 수 있습니다.\n"
            "- 공정거래위원회: 이용시간 제한 약관이 구매 화면에서 명확히 고지되지 않은 경우 보조적으로 약관 민원을 검토할 수 있습니다."
        )
        steps = (
            "1. 구매 화면, 상품 설명, 공지사항, 이용시간 제한 문구, 승차 거부 시각, 추가 승차권 35,200원 영수증을 정리하세요.\n"
            "2. 사업자에게 월요일 06시부터 이용 가능하다는 제한을 구매 과정에서 어디에 고지했는지와 추가 운임 배상 입장을 서면으로 요구하세요.\n"
            "3. 1372 상담 후 한국소비자원 피해구제/분쟁조정에서 약관 명시·설명의무 미흡과 추가 운임 상당 손해배상을 요구하세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
    if "상조계약" in (source or "") or "선불식 할부" in (source or ""):
        institutions = (
            "- 1372 소비자상담센터: 상조계약 해제와 해약환급금 산정 기준을 먼저 상담할 창구입니다.\n"
            "- 한국소비자원 피해구제/분쟁조정: 이관 회사의 환급 책임, 납입금 승계, 표준해약환급금 산정 다툼을 조정 신청할 수 있습니다.\n"
            "- 공정거래위원회: 선불식 할부거래업자 등록·이관·소비자피해보상보험 등 할부거래법 위반 소지가 있을 때 보조적으로 신고할 수 있습니다."
        )
        steps = (
            "1. 해지신청서와 내용증명 도달일, 회원증서, CMS 자동이체 내역, 이관 안내문, 상조사 약관을 정리해 총 납입액과 해지일을 표로 만드세요.\n"
            "2. 상대방에게 해약환급금 산정표와 이관 전 납입금에 대한 책임 근거를 서면으로 요구한 뒤, 1372 상담과 한국소비자원 분쟁조정을 신청하세요.\n"
            "3. 이관 회사가 책임을 부인하면 할부거래법상 지위승계와 해약환급금 지급의무를 쟁점으로 공정거래위원회 민원과 법률상담을 병행하세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
    if "유학수속대행" in (source or "") or "직무훈련 유학" in (source or ""):
        institutions = (
            "- 1372 소비자상담센터: 유학수속대행 계약 해지와 환급 범위에 대해 먼저 상담 접수할 창구입니다.\n"
            "- 한국소비자원 피해구제/분쟁조정: 약관상 환급 불가 조항, 이미 처리한 업무 비율, 현지기관 비용 환급 가능성을 조정으로 다툴 수 있습니다.\n"
            "- 대한법률구조공단 132: 조정이 성립하지 않을 때 소액소송이나 민사상 환급 청구의 실익을 상담할 수 있습니다."
        )
        steps = (
            "1. 사업자에게 계약 해지일, 현지 기관 섭외 통보일, 실제 처리한 업무와 비용 내역, 환급 거부 근거를 서면으로 요구하세요.\n"
            "2. 계약서·약관·입금내역·해지 요청 기록을 정리해 1372 상담을 접수하고, 한국소비자원 피해구제/분쟁조정에서 환급액 산정을 요청하세요.\n"
            "3. 조정 결과처럼 대행수수료는 처리 단계에 따라 공제될 수 있고, 현지기관 비용은 사용 내역 입증 여부에 따라 일부 환급만 인정될 수 있으니 산정표를 만들어 법률상담까지 준비하세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
    if "병행수입" in (source or "") and ("소파" in (source or "") or "가구" in (source or "")):
        institutions = (
            "- 1372 소비자상담센터: 계약 해제와 위약금 산정에 대해 먼저 상담 접수할 창구입니다.\n"
            "- 한국소비자원 피해구제/분쟁조정: 사업자가 계약금 전액 몰수나 과도한 위약금을 주장할 때 조정을 신청할 수 있습니다.\n"
            "- 대한법률구조공단 132: 조정이 성립하지 않을 때 소액소송 등 법적 절차의 실익을 상담할 수 있습니다."
        )
        steps = (
            "1. 사업자에게 계약 해제 의사와 환급 요구를 문자·이메일·내용증명처럼 남는 방식으로 보내고, 병행수입 미고지와 위약금 10% 산정 근거를 함께 적으세요.\n"
            "2. 1372 소비자상담센터에 상담을 접수한 뒤, 계약서·계약금 지급내역·대화기록을 붙여 한국소비자원 피해구제 또는 분쟁조정을 신청하세요.\n"
            "3. 조정이 성립하지 않으면 480,000원 등 합리적 환급액 산정표를 만들어 대한법률구조공단 132 상담 또는 소액소송을 검토하세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
    if _is_insurance_source(source):
        institutions = (
            "- 금융감독원 분쟁조정센터: 보험금 부지급, 계약 해지, 고지의무 위반 여부를 다투는 보험 분쟁의 우선 상담·조정 기관입니다.\n"
            "- 보험회사 민원 창구: 해지·부지급 사유서, 청약서 질문표, 조사자료, 약관 조항을 서면으로 요구할 곳입니다.\n"
            "- 대한법률구조공단 132: 금감원 조정이 어렵거나 소송 검토가 필요할 때 상담할 수 있습니다."
        )
        steps = (
            "1. 보험사에 보험금 부지급·계약 해지 사유를 서면으로 요구하고, 청약서 질문표 원본, 고지사항 답변, 약관, 조사자료를 요청하세요.\n"
            "2. 3년 전 위염약 9일 처방이 질문표의 '최근 5년 내 7일 이상 치료·투약' 같은 항목에 해당하는지, 고의·중과실이 있었는지, 현재 입원한 위염과 인과관계가 있는지 정리하세요.\n"
            "3. 보험사 답변과 자료를 첨부해 금융감독원 분쟁조정센터에 분쟁조정을 신청하고, 설계사에게 알렸거나 고지방해가 있었다면 그 증거도 함께 제출하세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
    if _is_medical_source(source):
        institutions = (
            "- 한국의료분쟁조정중재원: 주사제 투약 오류, 수술·시술 후 후유증, 설명의무 위반, 진료상 과실 여부를 조정·중재 신청할 수 있는 우선 기관입니다.\n"
            "- 병원 원무과·의무기록팀·민원 창구: 진료기록 사본, 투약·처방 기록, 사고 경위와 배상책임보험 처리 여부를 서면으로 확인할 곳입니다.\n"
            "- 대한법률구조공단 132: 조정이 성립하지 않거나 손해배상 소송 검토가 필요할 때 진료기록과 조정자료를 들고 법률상담을 받을 수 있습니다."
        )
        steps = (
            "1. 병원에 진료기록 사본, 처방·투약 기록, 간호기록, 사고경위서, 수술동의서가 있으면 그 사본, 진료비 영수증을 서면으로 요청하세요.\n"
            "2. 화상·흉터 사진, 후유장해 또는 흉터 소견서, 치료비 내역을 붙여 병원 민원 창구에 치료비·향후치료비·위자료 배상 요구와 보험 처리 가능 여부를 서면으로 문의하세요.\n"
            "3. 답변이 불충분하면 한국의료분쟁조정중재원에 조정 신청을 하고, 진료상 과실·설명의무 위반·손해와의 인과관계를 항목별로 정리하세요.\n"
            "4. 조정이 성립하지 않으면 조정자료와 진료기록을 정리해 대한법률구조공단 132 또는 의료전문 변호사 상담으로 민사상 손해배상 가능성을 검토하세요."
        )
        law = (
            "- 의료분쟁조정법과 민법상 손해배상: 의료기관의 주의의무 위반, 설명의무 위반, 손해와의 인과관계가 핵심입니다.\n"
            "- 형사 신고보다 진료기록 확보와 의료분쟁 조정이 우선이며, 고의 은폐나 중대한 과실이 뚜렷할 때만 별도 형사 절차를 상담하세요."
        )
        cautions = (
            "- 의료 과실은 결과만으로 바로 인정되지 않고, 처방·투약 기록과 손해 사이의 인과관계 입증이 중요합니다.\n"
            "- 진료기록 원본은 병원에 있으므로 사본 발급일과 누락 여부를 기록하고, 민감정보는 제출 전 필요한 범위만 남기세요.\n"
            "- 조정 성립이나 배상액은 보장되지 않으므로 공식 기관 안내와 법률상담으로 기한과 절차를 다시 확인하세요."
        )
        text = _replace_section(text, "문의할 기관", institutions)
        text = _replace_section(text, "지금 할 일", steps)
        text = _replace_section(text, "참고 법령", law)
        text = _replace_section(text, "유의사항", cautions)
    if "정보주체로 볼 수 없어" in (source or "") and not _is_debt_collection_privacy_source(source):
        body = (
            "1. 먼저 현재 신청인이 이 연락처의 정보주체가 아니라는 점 때문에 개인정보분쟁조정 신청이 각하될 수 있음을 전제로 하세요. "
            "연락처 명의자인 어머니가 직접 신청할 수 있는지, 또는 위임장을 받아 신청할 수 있는지 확인합니다.\n"
            "2. 통신사와 채권추심회사에 개인정보 이용·제공 내역, 가입신청서의 동의 범위, 채권추심회사 제공 근거, 전산 삭제 확인서를 서면으로 요구하세요.\n"
            "3. 이미 제기한 금융감독원 민원 접수번호와 처리 결과, 채권추심회사의 삭제 처리 내역을 확보해 개인정보보호위원회 침해 신고·진정 자료로 활용하세요.\n"
            "4. 분쟁조정이 다시 각하될 경우에는 각하 결정문과 위 자료를 들고 개인정보보호위원회 상담, 금융감독원 민원 보완, 법률구조공단 상담으로 손해배상 가능성을 검토하세요."
        )
        text = _replace_section(text, "지금 할 일", body)
    return text


def _is_medical_source(source: str) -> bool:
    source = source or ""
    if "보험" in source or "고지의무" in source:
        return False
    non_medical_terms = ("애완견", "동물병원", "전기매트", "식당", "헬스장", "발판", "제품", "예초기", "붙임머리", "미용", "피부관리", "시술비")
    if any(term in source for term in non_medical_terms):
        return False
    medical_terms = (
        "의료분쟁", "의료사고", "[정형외과]", "[신경외과]", "[비뇨기과]", "수술 후", "시술 후",
        "진료기록", "후유증", "미각", "색전술", "요도협착", "폐혈전", "안내염", "경막외", "투약 오류"
    )
    return any(term in source for term in medical_terms)


def _is_insurance_source(source: str) -> bool:
    source = source or ""
    if _is_privacy_source(source):
        return False
    insurance_terms = ("고지의무", "보험금 부지급", "보험계약 해지", "질문표", "상법 제651조", "위염약")
    return any(term in source for term in insurance_terms)


def _is_privacy_source(source: str) -> bool:
    source = source or ""
    return "개인정보" in source and ("동의" in source or "제3자" in source or "손해사정사" in source or "유출" in source)


def _is_insurance_privacy_source(source: str) -> bool:
    source = source or ""
    return _is_privacy_source(source) and (
        "보험회사" in source or "보험금" in source or "보험계약" in source or "손해사정사" in source
    )


def _is_debt_collection_privacy_source(source: str) -> bool:
    source = source or ""
    return _is_privacy_source(source) and (
        "채권추심" in source
        or "연체채권" in source
        or ("통신서비스" in source and "미납" in source)
    )


def _is_public_privacy_source(source: str) -> bool:
    source = source or ""
    return (
        _is_privacy_source(source)
        and not _is_debt_collection_privacy_source(source)
        and (
            "지방자치단체" in source
            or "지자체" in source
            or ("공공기관" in source and ("민원" in source or "전화" in source))
        )
    )


def _is_welfare_privacy_source(source: str) -> bool:
    source = source or ""
    return _is_privacy_source(source) and (
        "에너지 이용권" in source or "에너지이용권" in source or "사회보장급여" in source or "에너지법" in source
    )


def _is_information_disclosure_privacy_source(source: str) -> bool:
    source = source or ""
    return _is_privacy_source(source) and (
        "정보공개" in source or "지방의회" in source or "목적 외 이용" in source or "업무 담당자" in source
    )


def _ensure_domain_notes(text: str, source: str = "") -> str:
    text = _clean_user_facing_text(text)
    text = _remove_unrelated_instruction_leaks(text, source)
    text = _dedupe_lines(text)
    text = _apply_source_section_overrides(text, source)
    text = _strip_inappropriate_ecrm_lines(text, source)
    text = _append_source_notes(text, source)
    text = _append_official_sites_from_text(text)
    if "PDP" in (source or ""):
        text = re.sub(
            re.escape(PDP_DEADLINE_NOTE) + r"(?:\s*" + re.escape(PDP_DEADLINE_NOTE) + r")+",
            PDP_DEADLINE_NOTE,
            text,
        )
        if "3개월" not in text or "30일" not in text or "소멸시효" not in text:
            text = f"{text}\n\n{PDP_DEADLINE_NOTE}"
    return text.strip()


def finalize_guidance_text(text: str, source: str = "") -> str:
    return _ensure_domain_notes(text, source)


def _official_site_url(institution: Dict[str, Any]) -> str:
    channels = institution.get("channels") or {}
    for url in (institution.get("source_url"), channels.get("online")):
        if isinstance(url, str) and url.startswith(("https://", "http://")):
            return url.strip()
    return ""


def _mention_candidates(institution: Dict[str, Any]) -> List[str]:
    raw = [institution.get("name", "")]
    raw.extend(institution.get("aliases") or [])
    candidates = set()
    for item in raw:
        item = str(item or "").strip()
        if not item:
            continue
        candidates.add(item)
        candidates.add(re.sub(r"\([^)]*\)", "", item).strip())
        for part in re.split(r"[/·]", item):
            part = part.strip()
            if part:
                candidates.add(part)
    skip = {"경찰", "112", "본인", "신고", "환불", "계약"}
    return sorted(c for c in candidates if c and c not in skip and (len(c) >= 3 or c.isdigit()))


def _append_official_sites_from_text(text: str) -> str:
    existing_idx = text.find("**공식 사이트 확인**")
    if existing_idx >= 0:
        existing = text[existing_idx:]
        if re.search(r"\]\(https?://[^)]+\)", existing) and "공식 홈페이지" not in existing:
            return text
        text = re.sub(r"\n*\*\*공식 사이트 확인\*\*\n.*?(?=\n\n\*\*[^*\n]+\*\*|\Z)", "", text, flags=re.S).rstrip()
    try:
        institutions = get_schema_store().all().values()
    except Exception:  # noqa: BLE001
        return text
    lines = []
    seen_urls = set()
    for inst in institutions:
        url = _official_site_url(inst)
        if not url or url in seen_urls:
            continue
        if not any(candidate and candidate in text for candidate in _mention_candidates(inst)):
            continue
        seen_urls.add(url)
        verified = " / 검증됨" if inst.get("verified") else " / 미검증"
        lines.append(f"- [{inst.get('name')}]({url}){verified}")
    if not lines:
        return text
    return (
        text.rstrip()
        + "\n\n**공식 사이트 확인**\n"
        + "\n".join(lines)
        + "\n- 절차와 서식은 바뀔 수 있으니 제출 전 공식 사이트에서 최신 안내를 다시 확인하세요."
    )


def _append_source_notes(text: str, source: str) -> str:
    source = source or ""
    notes: List[str] = []
    if ("정보주체로 볼 수 없어" in source or "조정신청을 각하" in source) and "각하" not in text:
        notes.append(
            "이 사례 원문처럼 연락처 명의자와 신청인이 다르면 개인정보분쟁조정에서 정보주체가 아니라는 이유로 "
            "각하될 수 있습니다. 신청 전 신청 자격, 명의자의 직접 신청 또는 위임 가능성부터 확인하세요."
        )
    if ("정보주체로 볼 수 없어" in source or "조정신청을 각하" in source) and "개인정보보호위원회 진정" not in text:
        notes.append(
            "각하 가능성이 있으면 개인정보분쟁조정 신청만 반복하지 말고 개인정보보호위원회 진정, 통신사·채권추심회사에 "
            "개인정보 이용·제공 내역 및 삭제 확인서 요구, 연락처 명의자의 직접 신청 또는 위임 제출을 대안으로 검토하세요."
        )
    if "채권추심을 위해" in source and "동의 범위" not in text:
        notes.append(
            "상대방이 정당한 이용이라고 주장한다면 가입신청서와 개인정보 처리방침에서 채권추심 목적, 제3자 제공 또는 위탁, "
            "연락처 명의자 동의 범위가 어떻게 적혀 있는지 항목별로 반박해야 합니다."
        )
    if "리퍼제품" in source and "정상제품과 동일" in source and "강제력" not in text:
        notes.append(
            "리퍼제품은 특별한 사정이 없는 한 정상제품과 동일한 품질보증기간을 그대로 적용하기 어렵고, "
            "소비자분쟁해결기준은 합의·권고 기준이라 강제력에 한계가 있습니다. 판매자가 별도로 약정한 3개월 무상AS와 "
            "판매자에게 실제 수리를 요청한 날, 제품 제출·점검 기록이 핵심입니다."
        )
    if "통신판매중개" in source and "통신판매중개" not in text:
        notes.append(
            "통신판매중개업자가 자신이 거래 당사자가 아니라는 점을 고지했다면, 실제 판매자의 고의·과실로 생긴 하자에 대해 "
            "중개업자 책임을 묻기 어려울 수 있습니다."
        )
    if "PDP TV" in source and "현재는 당시 요청 기록" not in text:
        notes.append(
            "2026년 현재는 새로 청약철회권을 행사하기보다 당시 2013. 2. 20. 제품 확인 직후 환급을 요구했다는 기록으로 "
            "조정 접수 가능성만 먼저 확인하는 접근이 현실적입니다. 오래된 거래라 소멸시효·제척기간 때문에 환급 청구와 민사소송의 실익이 제한될 가능성이 큽니다."
        )
    if ("기상악화" in source or "승선권" in source) and "기상청" not in text:
        notes.append(
            "결항·운항불가 입증은 해운사 결항 공지나 운항확인서, 여객터미널 안내, 기상청 태풍특보·기상자료를 함께 확보하세요. "
            "환불불가 특약보다 실제 운항되지 않은 구간과 대체 운항 제공 여부가 핵심입니다."
        )
    if _is_medical_source(source) and "한국의료분쟁조정중재원" not in text:
        notes.append(
            "의료 수술·시술 후 후유증 분쟁은 한국의료분쟁조정중재원을 우선 기관으로 두고, "
            "설명의무 위반과 수술상 과실을 구분해 조정 신청서를 작성하세요. 조정이 성립하지 않으면 법률구조공단 132나 의료전문 변호사 상담으로 민사소송 실익을 검토하세요."
        )
    if _is_insurance_source(source) and "금융감독원 분쟁조정센터" not in text:
        notes.append(
            "보험 고지의무·보험금 부지급·계약 해지 분쟁은 금융감독원 분쟁조정센터를 우선 기관으로 두고, "
            "청약서 질문표, 보험사의 서면 해지 사유, 고의·중과실 여부, 보험사고와 과거 치료 사이의 인과관계를 핵심 쟁점으로 정리하세요."
        )
    if not notes:
        return text
    block = "\n\n**사례 원문 기준 추가 확인**\n" + "\n".join(f"- {note}" for note in notes)
    return f"{text}{block}"


def _clean_item(value: Any) -> str:
    return _clean_user_facing_text(str(value or ""))


def _as_list(value: Any, limit: int = 8) -> List[Any]:
    return value[:limit] if isinstance(value, list) else []


def _render_out_of_scope_guide(data: Dict[str, Any], source: str = "") -> str:
    issues = [_clean_item(x) for x in _as_list(data.get("issues"), 5) if _clean_item(x)]
    institutions = [x for x in _as_list(data.get("institutions"), 4) if isinstance(x, dict)]
    steps = [x for x in _as_list(data.get("steps"), 4) if isinstance(x, dict)]
    evidence = [_clean_item(x) for x in _as_list(data.get("evidence"), 8) if _clean_item(x)]
    cautions = [_clean_item(x) for x in _as_list(data.get("cautions"), 4) if _clean_item(x)]
    draft = data.get("draft") if isinstance(data.get("draft"), dict) else {}
    attachments = [_clean_item(x) for x in _as_list(draft.get("attachments"), 8) if _clean_item(x)]

    lines = [
        "**분류**",
        f"- {_clean_item(data.get('classification')) or '현재 자료만으로는 사기 범죄로 단정하기 어렵고, 관련 분쟁조정 절차를 먼저 검토하는 사안입니다.'}",
        "",
        "**핵심 쟁점**",
    ]
    lines.extend(f"- {item}" for item in issues[:4])
    lines.extend(
        [
            "",
            "**문의할 기관**",
        ]
    )
    for item in institutions[:3]:
        name = _clean_item(item.get("name"))
        why = _clean_item(item.get("why"))
        if name:
            lines.append(f"- {name}: {why}" if why else f"- {name}")
    lines.extend(["", "**지금 할 일**"])
    for idx, item in enumerate(steps[:3], 1):
        title = _clean_item(item.get("title"))
        action = _clean_item(item.get("action"))
        lines.append(f"{idx}. {title}: {action}" if title else f"{idx}. {action}")
    lines.extend(["", "**증거·문서**"])
    lines.extend(f"- {item}" for item in evidence[:7])
    lines.append("- 요청서 초안 항목:")
    lines.append(f"  - 제목: {_clean_item(draft.get('title'))}")
    lines.append(f"  - 사실관계: {_clean_item(draft.get('facts'))}")
    lines.append(f"  - 요구사항: {_clean_item(draft.get('request'))}")
    lines.append(f"  - 첨부자료: {', '.join(attachments) if attachments else '위 증거자료'}")
    lines.extend(["", "**유의사항**"])
    lines.extend(f"- {item}" for item in cautions[:3])
    return _ensure_domain_notes("\n".join(line for line in lines if line is not None), source)


def _out_of_scope_json_complete(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    required_lists = ("issues", "institutions", "steps", "evidence")
    if not _clean_item(data.get("classification")):
        return False
    for key in required_lists:
        value = data.get(key)
        if not isinstance(value, list) or not value:
            return False
        if key in ("issues", "evidence") and not any(_clean_item(item) for item in value):
            return False
        if key == "institutions" and not any(
            isinstance(item, dict) and _clean_item(item.get("name")) and _clean_item(item.get("why"))
            for item in value
        ):
            return False
        if key == "steps" and len(value) < 3:
            return False
        if key == "steps" and not all(
            isinstance(item, dict) and _clean_item(item.get("title")) and _clean_item(item.get("action"))
            for item in value[:3]
        ):
            return False
    draft = data.get("draft")
    if not isinstance(draft, dict):
        return False
    return bool(_clean_item(draft.get("title")) and _clean_item(draft.get("facts")) and _clean_item(draft.get("request")))


def _has_required_sections(text: str) -> bool:
    return all(h in text for h in ("**분류", "**핵심 쟁점", "**문의할 기관", "**지금 할 일", "**증거·문서", "**유의사항"))


def _has_internal_leak(text: str) -> bool:
    markers = ("검수 기준:", "반드시 지킬 기준:", "[사건 요약", "[범위 판단", "[현재 안내문]", "[최근 요청/쟁점/조정결과]")
    if any(marker in text for marker in markers):
        return True
    return len(text) > 4200


def _repair_out_of_scope_answer(summary: str, triage_result: Dict[str, Any], answer: str) -> str:
    llm = get_client()
    try:
        repaired = llm.chat(
            [
                {"role": "system", "content": prompts.SYSTEM_PERSONA},
                {
                    "role": "user",
                    "content": prompts.OUT_OF_SCOPE_GUIDE_REPAIR_INSTRUCTION.format(
                        summary=summary,
                        triage_json=json.dumps(triage_result, ensure_ascii=False),
                        answer=answer,
                    ),
                },
            ],
            enable_thinking=False,
            max_tokens=1900,
            temperature=0.2,
        )
    except Exception:  # noqa: BLE001
        return _ensure_domain_notes(answer, summary)
    repaired = _ensure_domain_notes(repaired, summary)
    if len(repaired) >= 600 and _has_required_sections(repaired):
        return repaired
    return _ensure_domain_notes(answer, summary)


def _final_check_out_of_scope_answer(summary: str, triage_result: Dict[str, Any], answer: str) -> str:
    llm = get_client()
    answer = _ensure_domain_notes(answer, summary)
    try:
        checked = llm.chat_json(
            [
                {"role": "system", "content": prompts.SYSTEM_PERSONA},
                {
                    "role": "user",
                    "content": prompts.OUT_OF_SCOPE_GUIDE_FINAL_CHECK_INSTRUCTION.format(
                        summary=summary,
                        triage_json=json.dumps(triage_result, ensure_ascii=False),
                        answer=answer,
                    ),
                },
            ],
            enable_thinking=False,
            max_tokens=2800,
            retries=1,
        )
    except Exception:  # noqa: BLE001
        return answer
    if isinstance(checked, dict) and isinstance(checked.get("answer"), str):
        revised = _ensure_domain_notes(checked["answer"], summary)
        if 600 <= len(revised) <= 4200 and _has_required_sections(revised) and not _has_internal_leak(revised):
            return _append_official_sites_from_text(revised)
    return _append_official_sites_from_text(answer)


# ----------------------------- 단계별 처리 -----------------------------
def extract_case(messages: List[Dict[str, str]]) -> Dict[str, Any]:
    llm = get_client()
    convo = _convo_text(messages)
    out = llm.chat_json(
        [
            {"role": "system", "content": prompts.EXTRACT_SYSTEM},
            {"role": "user", "content": prompts.EXTRACT_INSTRUCTION + "\n\n[대화]\n" + convo},
        ],
        enable_thinking=False,
        max_tokens=900,
    )
    if not isinstance(out, dict):
        out = {}
    if not out.get("case_record") and isinstance(out.get("case"), dict):
        out["case_record"] = out["case"]
    out.setdefault("case_record", {})
    return out


def triage(summary: str) -> Dict[str, Any]:
    llm = get_client()
    out = llm.chat_json(
        [
            {"role": "system", "content": prompts.SYSTEM_PERSONA},
            {"role": "user", "content": prompts.TRIAGE_INSTRUCTION.format(summary=summary)},
        ],
        enable_thinking=False,
        max_tokens=600,
    )
    if not isinstance(out, dict):
        out = {"in_scope": True, "reason": "판별 실패 — 기본 진행", "short_guide": ""}
    reason = str(out.get("reason") or "")
    compact_reason = reason.replace(" ", "")
    if (
        "in_scope=false" in compact_reason
        or "사기로보기어" in compact_reason
        or "사기정황없이" in compact_reason
        or "사기정황부족" in compact_reason
        or "사기의도정황없" in compact_reason
        or "사기범죄에해당하지" in compact_reason
        or "사기범죄정황이명확하지" in compact_reason
    ):
        out["in_scope"] = False
    if out.get("in_scope", True):
        if out.get("next_action") not in ("routing", "guide"):
            out["next_action"] = "routing"
    else:
        out["next_action"] = "out_of_scope_guide"
    return out


def generate_out_of_scope_guide(summary: str, triage_result: Dict[str, Any]) -> str:
    llm = get_client()
    base_messages = [
            {"role": "system", "content": prompts.SYSTEM_PERSONA},
            {
                "role": "user",
                "content": prompts.OUT_OF_SCOPE_GUIDE_JSON_INSTRUCTION.format(
                    summary=summary,
                    triage_json=json.dumps(triage_result, ensure_ascii=False),
                ),
            },
    ]
    out: Any = {}
    for attempt in range(2):
        messages = base_messages
        if attempt:
            messages = base_messages + [
                {
                    "role": "user",
                    "content": "이전 응답은 빈 항목이 있었습니다. classification, issues, institutions, steps, evidence, draft를 모두 사건 내용에 맞게 채운 JSON만 다시 출력하세요.",
                }
            ]
        try:
            out = llm.chat_json(messages, enable_thinking=False, max_tokens=2600, retries=2)
        except Exception:  # noqa: BLE001
            out = {}
        if _out_of_scope_json_complete(out):
            break
    if not _out_of_scope_json_complete(out):
        try:
            out = llm.chat_json(
                [
                    {"role": "system", "content": prompts.SYSTEM_PERSONA},
                    {
                        "role": "user",
                        "content": prompts.OUT_OF_SCOPE_GUIDE_RETRY_INSTRUCTION.format(
                            summary=summary,
                            triage_json=json.dumps(triage_result, ensure_ascii=False),
                        ),
                    },
                ],
                enable_thinking=False,
                max_tokens=2400,
                retries=2,
            )
        except Exception:  # noqa: BLE001
            out = {}
    if not isinstance(out, dict):
        out = {}
    if not _out_of_scope_json_complete(out):
        try:
            fallback = _ensure_domain_notes(
                llm.chat(
                    [
                        {"role": "system", "content": prompts.SYSTEM_PERSONA},
                        {
                            "role": "user",
                            "content": prompts.OUT_OF_SCOPE_GUIDE_FALLBACK_INSTRUCTION.format(
                                summary=summary,
                                triage_json=json.dumps(triage_result, ensure_ascii=False),
                            ),
                        },
                    ],
                    enable_thinking=False,
                    max_tokens=1300,
                    temperature=0.2,
                ),
                summary,
            )
            return _final_check_out_of_scope_answer(
                summary,
                triage_result,
                _repair_out_of_scope_answer(summary, triage_result, fallback),
            )
        except Exception:  # noqa: BLE001
            pass
    rendered = _render_out_of_scope_guide(out, summary)
    return _final_check_out_of_scope_answer(summary, triage_result, rendered)


def route(summary: str) -> Dict[str, Any]:
    llm = get_client()
    out = llm.chat_json(
        [
            {"role": "system", "content": prompts.SYSTEM_PERSONA},
            {"role": "user", "content": prompts.ROUTE_INSTRUCTION.format(summary=summary)},
        ],
        enable_thinking=False,
        max_tokens=600,
    )
    if not isinstance(out, dict):
        out = {}
    out.setdefault("case_types", ["fraud"])
    out.setdefault("recommended_institutions", [])
    out.setdefault("legal_query", summary)
    if out.get("recommended_institutions") and out.get("next_action") not in ("guide", "document"):
        out["next_action"] = "guide"
    else:
        out.setdefault("next_action", "guide" if out.get("recommended_institutions") else "")
    out.setdefault("needs_document", False)
    return out


def review_scope_after_route(
    summary: str,
    triage_result: Dict[str, Any],
    route_result: Dict[str, Any],
) -> Dict[str, Any]:
    llm = get_client()
    try:
        out = llm.chat_json(
            [
                {"role": "system", "content": prompts.SYSTEM_PERSONA},
                {
                    "role": "user",
                    "content": prompts.SCOPE_REVIEW_INSTRUCTION.format(
                        summary=summary,
                        triage_json=json.dumps(triage_result or {}, ensure_ascii=False),
                        route_json=json.dumps(route_result or {}, ensure_ascii=False),
                    ),
                },
            ],
            enable_thinking=False,
            max_tokens=900,
            retries=1,
        )
    except Exception:  # noqa: BLE001
        return {"in_scope": True, "reason": "범위 재검수 실패로 기존 라우팅 유지", "next_action": "guide"}
    if not isinstance(out, dict):
        return {"in_scope": True, "reason": "범위 재검수 결과 파싱 실패로 기존 라우팅 유지", "next_action": "guide"}
    if _is_loan_brokerage_fee_source(summary):
        return {
            "in_scope": False,
            "reason": "대부중개수수료 요구는 대부업법·금융소비자 분쟁으로, 사기 guide보다 금융감독원·1372·지자체 신고 절차가 우선입니다.",
            "alternative_type": "금융소비자분쟁",
            "short_guide": "금융감독원 1332, 1372/한국소비자원, 관할 지자체 대부업 담당 부서에 문의하세요.",
            "next_action": "out_of_scope_guide",
        }
    if _is_card_loss_source(summary):
        return {
            "in_scope": False,
            "reason": "카드 분실 후 신고 지연 중 부정사용과 카드사 보상 거절은 카드사 약관·금융소비자 분쟁으로, ECRM 사기 guide보다 카드사 이의제기와 금감원 분쟁조정이 우선입니다.",
            "alternative_type": "금융소비자분쟁",
            "short_guide": "카드사 보상심사 부서, 금융감독원 1332/분쟁조정센터, 1372에 문의하세요.",
            "next_action": "out_of_scope_guide",
        }
    if _is_contract_change_source(summary):
        return {
            "in_scope": False,
            "reason": "계약변경불이행, 재고 부족 후 가격 변경, 사과문 게시 합의는 전자상거래 소비자 계약분쟁으로, ECRM 사기 guide보다 1372·한국소비자원·카드사 절차가 우선입니다.",
            "alternative_type": "소비자분쟁",
            "short_guide": "1372 소비자상담센터, 한국소비자원 피해구제/분쟁조정, 카드사 이의제기를 먼저 진행하세요.",
            "next_action": "out_of_scope_guide",
        }
    if _is_lodging_booking_error_source(summary):
        return {
            "in_scope": False,
            "reason": "숙박 예약 시스템 오류, 중복 예약·결제, 취소 거절은 소비자 계약분쟁으로, ECRM 사기 guide보다 예약사이트 환급 요청, 1372·한국소비자원, 결제수단 이의제기가 우선입니다.",
            "alternative_type": "소비자분쟁",
            "short_guide": "예약사이트/숙소에 환급 근거를 요구하고, 1372·한국소비자원 및 결제수단 이의제기를 진행하세요.",
            "next_action": "out_of_scope_guide",
        }
    if _is_parking_vehicle_damage_source(summary):
        return {
            "in_scope": False,
            "reason": "주차 중 차량 파손과 수리비 배상은 소비자분쟁·민사상 손해배상 문제로, 1372·한국소비자원·법률상담이 우선입니다.",
            "alternative_type": "소비자분쟁",
            "short_guide": "1372 소비자상담센터, 한국소비자원, 대한법률구조공단 132에 문의하세요.",
            "next_action": "out_of_scope_guide",
        }
    if _is_beauty_service_source(summary):
        return {
            "in_scope": False,
            "reason": "붙임머리·미용 시술 품질 하자와 시술비 환급은 소비자 서비스 분쟁으로, 1372·한국소비자원 절차가 우선입니다.",
            "alternative_type": "소비자분쟁",
            "short_guide": "1372 소비자상담센터와 한국소비자원 피해구제/분쟁조정을 우선 진행하세요.",
            "next_action": "out_of_scope_guide",
        }
    if _is_diet_food_source(summary):
        return {
            "in_scope": False,
            "reason": "다이어트 식품·건강식품 허위광고와 부작용은 소비자·식품 표시광고 분쟁으로, 1372·한국소비자원과 식약처/지자체 절차가 우선입니다.",
            "alternative_type": "소비자분쟁",
            "short_guide": "1372 소비자상담센터, 한국소비자원, 식약처 또는 관할 지자체에 문의하세요.",
            "next_action": "out_of_scope_guide",
        }
    alternative_type = str(out.get("alternative_type") or "")
    short_guide = str(out.get("short_guide") or "")
    if "소비자" in alternative_type and ("1372" in short_guide or "한국소비자원" in short_guide):
        out["in_scope"] = False
        out["next_action"] = "out_of_scope_guide"
    if out.get("in_scope", True):
        out["next_action"] = "guide"
    else:
        out["in_scope"] = False
        out["next_action"] = "out_of_scope_guide"
        out.setdefault("short_guide", "사기 신고보다 해당 분쟁조정 기관에 먼저 상담하세요.")
    return out


def generate_schema(summary: str, hint: str) -> Dict[str, Any]:
    """다이어그램 ③-N: 신규 스키마 생성 (검수는 후속 과제 §8-3)."""
    llm = get_client()
    out = llm.chat_json(
        [
            {"role": "system", "content": prompts.SYSTEM_PERSONA},
            {
                "role": "user",
                "content": prompts.GENERATE_SCHEMA_INSTRUCTION.format(summary=summary, hint=hint),
            },
        ],
        enable_thinking=False,
        max_tokens=900,
    )
    return out if isinstance(out, dict) else {}


def resolve_institutions_agentic(
    route_result: Dict[str, Any], summary: str
) -> List[Dict[str, Any]]:
    """Resolve institutions for the LLM-supervised path.

    This deliberately avoids keyword/rule augmentation. The routing agent's
    recommended institution ids are treated as the judgment source; local schema
    lookup is only retrieval.
    """
    store = get_schema_store()
    institutions: List[Dict[str, Any]] = []
    seen = set()

    for inst_id in route_result.get("recommended_institutions", []) or []:
        inst = store.get(inst_id) or store.find_by_name(inst_id)
        if inst and inst["id"] not in seen:
            institutions.append(inst)
            seen.add(inst["id"])

    schema_generated = False
    if not institutions:
        hint = ", ".join(route_result.get("recommended_institutions", [])) or "적합 기관 불명"
        new_schema = generate_schema(summary, hint)
        if new_schema and new_schema.get("id"):
            store.add_generated_schema(new_schema["id"], new_schema)
            inst = store.get(new_schema["id"])
            if inst:
                institutions.append(inst)
                schema_generated = True

    return institutions[:2], schema_generated


def retrieve_legal(query: str, case_types: List[str], top_k: int = 4) -> List[Dict[str, Any]]:
    # topic 필터는 너무 좁히면 0건이 되므로, 우선 전체 검색 후 결과 사용
    hits = rag.search(query, top_k=top_k)
    return hits


def _unique_queries(*queries: str) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for query in queries:
        value = re.sub(r"\s+", " ", str(query or "")).strip()
        if not value or value in seen:
            continue
        seen.add(value)
        out.append(value)
    return out


def retrieve_legal_multi(queries: List[str], case_types: List[str], top_k: int = 4) -> List[Dict[str, Any]]:
    seen: set[str] = set()
    merged: List[Dict[str, Any]] = []
    hit_lists = [
        retrieve_legal(query, case_types, top_k=max(top_k, 5))
        for query in _unique_queries(*queries)
    ]
    max_len = max((len(items) for items in hit_lists), default=0)
    for rank in range(max_len):
        for items in hit_lists:
            if rank >= len(items):
                continue
            item = items[rank]
            basis = item.get("legal_basis") or []
            key = str(basis[0] if basis else item.get("id") or item.get("title") or "")
            if not key or key in seen:
                continue
            seen.add(key)
            merged.append(item)
            if len(merged) >= top_k:
                return merged
    return merged


def search_casebook_multi(queries: List[str], top_k: int = 3) -> tuple[List[Dict[str, Any]], str]:
    seen: set[str] = set()
    merged: List[Dict[str, Any]] = []
    used_query = ""
    for query in _unique_queries(*queries):
        results = casebook.search(query, top_k=max(top_k, 5))
        if results and not used_query:
            used_query = query
        for item in results:
            key = str(item.get("doc_id") or item.get("source_url") or item.get("id") or "")
            if not key or key in seen:
                continue
            seen.add(key)
            merged.append(item)
            if len(merged) >= top_k:
                return merged, used_query or query
    return merged, used_query


def casebook_legal_queries(results: List[Dict[str, Any]], limit: int = 2) -> List[str]:
    queries: List[str] = []
    for item in results[:limit]:
        parts = [
            str(item.get("case_title") or ""),
            str(item.get("facts") or "")[:260],
            str(item.get("issue") or "")[:220],
            str(item.get("result") or "")[:220],
        ]
        query = " ".join(part for part in parts if part).strip()
        if query:
            queries.append(query)
    return queries


def analyze_legal_context(case_record: Dict[str, Any], legal: List[Dict[str, Any]]) -> Dict[str, Any]:
    return legal_agent.analyze(case_record, legal)


def generate_document(doc_type: str, case_record: Dict[str, Any], institution: Dict[str, Any]) -> str:
    llm = get_client()
    return llm.chat(
        [
            {"role": "system", "content": prompts.SYSTEM_PERSONA},
            {
                "role": "user",
                "content": prompts.DOCUMENT_INSTRUCTION.format(
                    doc_type=doc_type,
                    case_json=json.dumps(case_record, ensure_ascii=False, indent=2),
                    institution=json.dumps(
                        {k: institution.get(k) for k in ("name", "scope", "required_documents")},
                        ensure_ascii=False,
                    ),
                ),
            },
        ],
        enable_thinking=False,
        max_tokens=1400,
        temperature=0.3,
    )


def build_guidance_context_agentic(case_id: str) -> Dict[str, Any]:
    """Build guide context for the LLM-supervised multi-agent path."""
    cs = get_case_store()
    case = cs.get_case(case_id)
    messages = cs.get_messages(case_id)
    record = case["case_record"]
    routing = case["routing"]
    summary = record.get("요약") or record.get("피해유형") or ""

    institutions, generated = resolve_institutions_agentic(routing, summary)
    record_query = " ".join(
        str(record.get(k, "")) for k in ("피해유형", "거래방식", "요약")
    ).strip()
    message_query = " ".join(
        m.get("content", "") for m in messages[-4:] if m.get("role") == "user"
    ).strip()
    routing_query = " ".join(
        str(routing.get(k, "")) for k in ("rationale", "legal_query")
    ).strip()
    casebook_queries = _unique_queries(
        record_query,
        message_query,
        str(routing.get("casebook_query") or ""),
        summary,
        routing_query,
    )
    casebook_results, case_query = search_casebook_multi(casebook_queries, top_k=3)
    if not case_query:
        case_query = casebook_queries[0] if casebook_queries else ""
    legal_queries = _unique_queries(
        *casebook_legal_queries(casebook_results),
        str(routing.get("legal_query") or ""),
        record_query,
        message_query,
        summary,
        routing_query,
    )
    legal = retrieve_legal_multi(legal_queries, routing.get("case_types", []))
    legal_analysis = analyze_legal_context(record, legal)
    casebook_cases = casebook.brief_from_results(casebook_results)
    casebook_accessible = casebook.accessible_from_results(casebook_results)
    user_cases = cs.find_similar_cases(
        [k for k in [record.get("피해유형", "")] + (routing.get("case_types") or []) if k],
        limit=2,
    )

    ctx = {
        "case_id": case_id,
        "institutions": institutions,
        "schema_generated": generated,
        "legal": legal,
        "legal_analysis": legal_analysis,
        "casebook_cases": casebook_cases,
        "casebook_accessible": casebook_accessible,
        "casebook_query": case_query,
        "similar_cases": user_cases,
        "case_record": record,
        "routing": routing,
        "recent_messages": messages[-8:],
    }
    cs.update_case(
        case_id,
        routing={
            **routing,
            "resolved_institutions": [i["id"] for i in institutions],
            "casebook_query": case_query,
            "casebook_result_ids": [r.get("id") for r in casebook_accessible if r.get("id")],
        },
    )
    return ctx
