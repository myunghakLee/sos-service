"""대화 오케스트레이터.

Supervisor Agent가 매 턴 다음 전문 agent/action을 고르고, 오케스트레이터는
그 선택을 실행한다. 즉, 이 모듈은 고정 workflow를 밀어붙이지 않고 LLM이
결정한 다음 스텝을 수행하는 agent runtime 역할만 한다.

이벤트 형식 (dict):
  {"type": "status",   "stage": str, "message": str}
  {"type": "agent_debug", "agent": str, "stage": str, "input": Any, "output": Any}
  {"type": "token",    "text": str}
  {"type": "artifact", "kind": str, "title": str, "content": str, "filename": str}
  {"type": "done",     "stage": str, "progress": dict}
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, Iterator
from urllib.parse import quote

from . import casebook, law_precedent_pdf, prompts
from .agents import guide_agent as ga
from .agents import supervisor_agent as sa
from .agents import verify_agent as va
from .chat_logger import log_chat_event
from .llm import get_client
from .stores import get_case_store


def _summary_of(record: Dict[str, Any]) -> str:
    parts = []
    for k in ("피해유형", "피해금액", "거래방식", "거래일시", "상대방정보", "요약"):
        v = record.get(k)
        if v:
            parts.append(f"{k}: {v}")
    return " / ".join(parts) or json.dumps(record, ensure_ascii=False)


def _merge_record(old: Dict[str, Any], new: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(old)
    for k, v in (new or {}).items():
        if v in (None, "", [], "모름", "미상"):
            continue
        merged[k] = v
    return merged


def _agent_debug_event(agent: str, stage: str, input_value: Any, output_value: Any, kind: str = "llm") -> Dict[str, Any]:
    return {
        "type": "agent_debug",
        "kind": kind,
        "agent": agent,
        "stage": stage,
        "input": input_value,
        "output": output_value,
    }


def _legal_hits_debug(legal: list[Dict[str, Any]]) -> list[Dict[str, Any]]:
    return [
        {
            "title": item.get("title"),
            "source_name": item.get("source_name"),
            "source_url": item.get("source_url"),
            "text_preview": _clip_text(str(item.get("text") or ""), 260),
        }
        for item in legal[:5]
    ]


def _casebook_hits_debug(casebook_ctx: Dict[str, Any]) -> list[Dict[str, Any]]:
    hits = casebook_ctx.get("casebook_accessible") or casebook_ctx.get("casebook_cases") or []
    return [
        {
            "id": item.get("id"),
            "title": item.get("title"),
            "source_name": item.get("source_name"),
            "source_url": item.get("source_url"),
            "download_url": item.get("download_url"),
            "summary": _clip_text(str(item.get("summary") or item.get("facts") or item.get("result") or ""), 260),
        }
        for item in hits[:5]
    ]


def _guidance_tool_debug_events(ctx: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    routing = ctx.get("routing") or {}
    institutions = ctx.get("institutions") or []
    legal = ctx.get("legal") or []
    casebook_ctx = {
        "casebook_accessible": ctx.get("casebook_accessible") or [],
        "casebook_cases": ctx.get("casebook_cases") or [],
    }
    yield _agent_debug_event(
        "schema",
        "routing",
        {
            "recommended_institutions": routing.get("recommended_institutions"),
            "resolved_institutions": routing.get("resolved_institutions"),
        },
        [
            {
                "id": inst.get("id"),
                "name": inst.get("name"),
                "source_url": inst.get("source_url"),
                "verified": inst.get("verified"),
                "generated": inst.get("generated"),
            }
            for inst in institutions
        ],
        kind="tool",
    )
    yield _agent_debug_event(
        "retrieval",
        "routing",
        {
            "tool": "RAG Search",
            "query": routing.get("legal_query") or (ctx.get("case_record") or {}).get("요약"),
            "case_types": routing.get("case_types") or [],
        },
        _legal_hits_debug(legal),
        kind="tool",
    )
    yield _agent_debug_event(
        "legal",
        "legal",
        {
            "tool": "Legal Agent",
            "legal_hits": _legal_hits_debug(legal),
            "case_record": ctx.get("case_record") or {},
        },
        ctx.get("legal_analysis") or {},
    )
    yield _agent_debug_event(
        "casebook",
        "routing",
        {
            "tool": "Casebook Search",
            "query": ctx.get("casebook_query"),
        },
        _casebook_hits_debug(casebook_ctx),
        kind="tool",
    )


def _clip_text(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[:limit].rstrip() + "..."


def _guidance_requested(messages: list[Dict[str, str]]) -> bool:
    text = " ".join(m["content"] for m in messages if m["role"] == "user")
    signals = (
        "어떡",
        "어떻게",
        "도와",
        "해야 할 일",
        "문의할 기관",
        "준비할 증거",
        "신고",
        "환불",
        "환급",
        "절차",
        "돌려받",
        "문서",
        "서류",
        "문의",
        "기관",
        "유사 사례",
        "비슷한 사례",
        "사례 파일",
        "다운로드",
        "파일",
        "알려줘",
        "초안",
        "순서대로",
        "지금 바로",
        "도움 받고",
        "제 사건",
        "보상",
        "손해배상",
        "요구할 수",
        "가능 여부",
    )
    return any(sig in text for sig in signals)


def _record_fact_count(record: Dict[str, Any]) -> int:
    count = 0
    for key in ("피해유형", "피해금액", "거래방식", "거래일시", "상대방정보", "요약"):
        if record.get(key):
            count += 1
    evidence = record.get("증거목록")
    if isinstance(evidence, list) and evidence:
        count += 1
    return count


def _has_meaningful_record(record: Dict[str, Any]) -> bool:
    for value in (record or {}).values():
        if value not in (None, "", [], {}, "모름", "미상"):
            return True
    return False


def _needs_initial_intent_gate(case: Dict[str, Any]) -> bool:
    routing = case.get("routing") or {}
    has_routing = any(
        routing.get(key)
        for key in ("triage", "recommended_institutions", "resolved_institutions", "scope_review")
    )
    return not _has_meaningful_record(case.get("case_record") or {}) and not has_routing


def _has_substantive_help_request(messages: list[Dict[str, str]]) -> bool:
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user").strip()
    return len(user_text) >= 80 and _guidance_requested(messages)


def _user_cannot_add_more(messages: list[Dict[str, str]]) -> bool:
    user_texts = [m["content"] for m in messages if m["role"] == "user"]
    if not user_texts:
        return False
    recent = " ".join(user_texts[-2:])
    signals = ("잘 모르", "모르겠", "기억 안", "기억이 안", "그게 다", "이게 다", "다예요", "없어요")
    return any(sig in recent for sig in signals)


def _intake_sufficient(record: Dict[str, Any], messages: list[Dict[str, str]]) -> bool:
    if not record.get("피해유형"):
        return False
    facts = _record_fact_count(record)
    evidence = record.get("증거목록")
    has_evidence = isinstance(evidence, list) and bool(evidence)
    if _guidance_requested(messages) and facts >= 3 and record.get("요약") and record.get("상대방정보"):
        return True
    if _guidance_requested(messages) and facts >= 4 and (record.get("상대방정보") or has_evidence):
        return True
    if _guidance_requested(messages) and record.get("피해유형") and record.get("요약"):
        return True
    if facts >= 5:
        return True
    if facts >= 3 and _user_cannot_add_more(messages):
        return True
    return False


def _triage_summary(case: Dict[str, Any], messages: list[Dict[str, str]]) -> str:
    user_texts = [m["content"] for m in messages if m["role"] == "user"]
    first = _clip_text(user_texts[0], 1000) if user_texts else ""
    recent = "\n".join(f"- {_clip_text(t, 1800)}" for t in user_texts[-3:])
    return (
        f"[구조화 요약]\n{_summary_of(case['case_record'])}\n\n"
        f"[첫 진술]\n{first}\n\n"
        f"[최근 요청/쟁점/조정결과]\n{recent}"
    )


def _official_site_url(institution: Dict[str, Any]) -> str:
    channels = institution.get("channels") or {}
    candidates = (institution.get("source_url"), channels.get("online"))
    for url in candidates:
        if isinstance(url, str) and url.startswith(("https://", "http://")):
            return url.strip()
    return ""


def _append_official_sites(text: str, institutions: list[Dict[str, Any]]) -> str:
    lines = []
    seen = set()
    for inst in institutions:
        url = _official_site_url(inst)
        name = str(inst.get("name") or "").strip()
        if not url or not name or url in seen:
            continue
        seen.add(url)
        verified = " / 검증됨" if inst.get("verified") else " / 미검증"
        lines.append(f"- [{name}]({url}){verified}")
    if not lines:
        return text
    if any(url in text for url in seen):
        return text
    return (
        text.rstrip()
        + "\n\n**공식 사이트 확인**\n"
        + "\n".join(lines)
        + "\n- 절차와 서식은 바뀔 수 있으니 제출 전 공식 사이트에서 최신 안내를 다시 확인하세요."
    )


def _format_casebook_artifact(ctx: Dict[str, Any]) -> str:
    cases = ctx.get("casebook_accessible") or []
    if not cases:
        return ""

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [
        "# 유사 사례 원문 모음",
        "",
        f"- 사건 ID: {ctx.get('case_id') or 'unknown'}",
        f"- 생성 시각: {generated_at}",
        "- 아래 사례는 공개 사례집 검색 결과이며, 내 사건의 결과를 보장하지 않습니다.",
        "- 제출 전에는 원문 링크와 공식 기관 안내를 다시 확인하세요.",
        "- PDF/HTML 수집 과정의 줄바꿈과 페이지 표식은 보기 좋게 정리했습니다.",
        "",
    ]
    for idx, item in enumerate(cases, 1):
        title = str(item.get("title") or "제목 없음").strip()
        source_name = str(item.get("source_name") or "출처 미상").strip()
        source_url = str(item.get("source_url") or "").strip()
        topics = item.get("topic") or []
        topic_text = ", ".join(str(t) for t in topics if t)
        lines.extend(
            [
                f"## {idx}. {title}",
                "",
                f"- 사례 ID: {item.get('id') or '없음'}",
                f"- 출처: {source_name}",
            ]
        )
        if source_url.startswith(("https://", "http://")):
            lines.append(f"- 원문 링크: [{source_url}]({source_url})")
        casebook_id = str(item.get("id") or "").strip()
        if casebook_id:
            encoded_id = quote(casebook_id, safe="")
            lines.append(
                f"- 사례 파일 다운로드: [Markdown](/api/casebook-files/{encoded_id}/download.md)"
            )
            if item.get("source_file_available"):
                lines.append(
                    f"- 원본 파일 다운로드: [원본 파일](/api/casebook-files/{encoded_id}/source)"
                )
            if item.get("source_pdf_available") or law_precedent_pdf.is_law_precedent_url(source_url):
                lines.append(
                    f"- 판례 PDF 다운로드: [PDF](/api/casebook-files/{encoded_id}/source.pdf)"
                )
        if topic_text:
            lines.append(f"- 관련 주제: {topic_text}")
        if item.get("score") is not None:
            lines.append(f"- 검색 점수: {item.get('score')}")
        lines.extend(
            [
                "",
                "### 사실관계",
                str(item.get("facts") or "원문에 사실관계가 비어 있습니다.").strip(),
                "",
                "### 쟁점",
                str(item.get("issue") or "원문에 쟁점이 비어 있습니다.").strip(),
                "",
                "### 처리 결과",
                str(item.get("result") or "원문에 처리 결과가 비어 있습니다.").strip(),
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def _similar_cases_artifact_event(ctx: Dict[str, Any]) -> Dict[str, Any] | None:
    content = _format_casebook_artifact(ctx)
    if not content:
        return None
    case_id = str(ctx.get("case_id") or "case")
    title = "유사 사례 원문 모음"
    filename = f"similar_cases_{case_id}.md"
    log_chat_event(
        case_id,
        "artifact",
        content=content,
        metadata={"kind": "similar_cases", "title": title, "filename": filename},
    )
    return {
        "type": "artifact",
        "kind": "similar_cases",
        "title": title,
        "filename": filename,
        "content": content,
    }


def _casebook_output_context(ctx: Dict[str, Any], casebook_cases: list[Dict[str, Any]]) -> Dict[str, Any]:
    """Keep guidance text, appended brief, and downloadable artifact on the same casebook set."""
    if casebook_cases:
        return ctx
    return {
        **ctx,
        "casebook_cases": [],
        "casebook_accessible": [],
    }


def _casebook_context_from_query(case_id: str, query: str) -> Dict[str, Any]:
    results = casebook.search(query, top_k=3)
    return {
        "case_id": case_id,
        "casebook_cases": casebook.brief_from_results(results),
        "casebook_accessible": casebook.accessible_from_results(results),
        "casebook_query": query,
        "casebook_queries": [query] if query else [],
    }


def _casebook_context_from_queries(case_id: str, queries: list[str]) -> Dict[str, Any]:
    results, used_query = ga.search_casebook_multi(queries, top_k=3)
    clean_queries = [q for q in queries if str(q or "").strip()]
    return {
        "case_id": case_id,
        "casebook_cases": casebook.brief_from_results(results),
        "casebook_accessible": casebook.accessible_from_results(results),
        "casebook_query": used_query or (clean_queries[0] if clean_queries else ""),
        "casebook_queries": clean_queries,
    }


def _legal_query_for_out_of_scope(summary: str, triage: Dict[str, Any], routing: Dict[str, Any]) -> str:
    source = (
        summary
        + "\n"
        + json.dumps(triage, ensure_ascii=False)
        + "\n"
        + json.dumps(routing, ensure_ascii=False)
    )
    labor_terms = ("임금체불", "임금 체불", "체불임금", "급여 미지급", "월급", "노동청", "고용노동", "근로기준법")
    if any(term in source for term in labor_terms) or ("알바" in source and any(term in source for term in ("급여", "월급", "임금"))):
        return "임금체불 급여 미지급 근로기준법 임금채권보장법 대지급금 체불임금 사업주 확인서"
    try:
        out = get_client().chat_json(
            [
                {
                    "role": "system",
                    "content": "법령 RAG 검색어를 만드는 Legal Search Agent입니다. 판단이나 안내문을 쓰지 말고 검색어만 만듭니다.",
                },
                {
                    "role": "user",
                    "content": (
                        "아래 사건과 범위 판단을 보고, 관련 법령 조문을 찾기 위한 한국어 검색어 8~16개를 한 줄로 만드세요. "
                        "분쟁유형, 관련 법률명 후보, 핵심 법률 개념을 포함하세요. 무관한 기관명은 빼세요.\n"
                        "예: 헬스장 폐업 계속거래 계약해지 환급 방문판매법 할부거래법 항변권\n"
                        "예: 사채업자 과도한 이자 불법사금융 대부업법 이자제한법 채권추심법 최고이자율\n"
                        "예: 중고거래 사기 미배송 형법 사기 민법 채무불이행 전자상거래법\n\n"
                        f"[사건]\n{summary}\n\n"
                        f"[범위 판단]\n{json.dumps(triage, ensure_ascii=False)}\n\n"
                        f"[라우팅]\n{json.dumps(routing, ensure_ascii=False)}\n\n"
                        'JSON만 출력: {"query": ""}'
                    ),
                },
            ],
            enable_thinking=False,
            max_tokens=300,
            retries=1,
        )
        query = str((out or {}).get("query") or "").strip()
        if 4 <= len(query) <= 220:
            return query
    except Exception:  # noqa: BLE001
        pass
    return _clip_text(source, 500)


def _append_legal_analysis_brief(text: str, legal_analysis: Dict[str, Any]) -> str:
    if not legal_analysis or "**관련 법령" in text:
        return text
    lines = ["", "**관련 법령**"]
    summary = str(legal_analysis.get("summary") or "").strip()
    if summary:
        lines.append(f"- {summary}")
    for item in (legal_analysis.get("possible_violations") or [])[:3]:
        if not isinstance(item, dict):
            continue
        law = str(item.get("law") or "").strip()
        why = str(item.get("why") or "").strip()
        confidence = str(item.get("confidence") or "").strip()
        if law and why:
            suffix = f" ({confidence})" if confidence else ""
            lines.append(f"- {law}: {why}{suffix}")
    for item in (legal_analysis.get("related_laws") or [])[:2]:
        if not isinstance(item, dict):
            continue
        law = str(item.get("law") or "").strip()
        use = str(item.get("use") or "").strip()
        if law and use:
            lines.append(f"- {law}: {use}")
    caveats = [str(x).strip() for x in (legal_analysis.get("caveats") or []) if str(x).strip()]
    if caveats:
        lines.append(f"- 주의: {caveats[0]}")
    if len(lines) <= 2:
        return text
    return text.rstrip() + "\n" + "\n".join(lines) + "\n"


def _casebook_query_for_out_of_scope(
    summary: str,
    triage: Dict[str, Any],
    routing: Dict[str, Any],
) -> str:
    existing = str(routing.get("casebook_query") or "").strip()
    if existing:
        return existing
    source = (
        summary
        + "\n"
        + json.dumps(triage, ensure_ascii=False)
        + "\n"
        + json.dumps(routing, ensure_ascii=False)
    )
    labor_terms = ("임금체불", "임금 체불", "체불임금", "급여 미지급", "월급", "노동청", "고용노동", "근로기준법")
    if any(term in source for term in labor_terms) or ("알바" in source and any(term in source for term in ("급여", "월급", "임금"))):
        return "임금체불 급여 미지급 근로기준법 고용노동부 진정 체불임금 사업주 확인서 간이대지급금"
    try:
        out = get_client().chat_json(
            [
                {
                    "role": "system",
                    "content": "공개 분쟁조정 사례집 검색어를 만드는 검색 보조 agent입니다. 판단이나 안내문을 쓰지 말고 검색어만 만듭니다.",
                },
                {
                    "role": "user",
                    "content": (
                        "아래 사건과 범위 판단을 보고, 한국어 사례집 검색용 핵심 키워드 6~12개를 한 줄로 만드세요. "
                        "품목, 분쟁유형, 결제방식, 핵심 상황을 포함하고 무관한 기관명·법령명은 빼세요. "
                        "예: 헬스장 폐업 자동결제 환급 계약해지 카드 할부\n\n"
                        "예: 사채업자 과도한 이자 불법사금융 대부업 이자제한 불법추심\n\n"
                        f"[사건]\n{summary}\n\n"
                        f"[범위 판단]\n{json.dumps(triage, ensure_ascii=False)}\n\n"
                        'JSON만 출력: {"query": ""}'
                    ),
                },
            ],
            enable_thinking=False,
            max_tokens=300,
            retries=1,
        )
        query = str((out or {}).get("query") or "").strip()
        if 4 <= len(query) <= 160:
            return query
    except Exception:  # noqa: BLE001
        pass
    return _clip_text(summary + " " + json.dumps(triage, ensure_ascii=False), 500)


def _append_casebook_brief(text: str, ctx: Dict[str, Any]) -> str:
    cases = ctx.get("casebook_cases") or []
    if not cases or "**유사 사례" in text:
        return text
    lines = [
        "**유사 사례**",
        "- 아래 사례는 공개 사례집 검색 결과이며, 내 사건의 결과를 보장하지 않는 참고자료입니다.",
    ]
    for item in cases[:2]:
        title = str(item.get("title") or "제목 없음").strip()
        source = str(item.get("출처") or "출처 미상").strip()
        result = _clip_text(str(item.get("해결결과") or "처리 결과 정보가 없습니다."), 180)
        casebook_id = str(item.get("id") or "").strip()
        download = ""
        if casebook_id:
            encoded_id = quote(casebook_id, safe="")
            download = f" / [사례 파일](/api/casebook-files/{encoded_id}/download.md)"
            if law_precedent_pdf.is_law_precedent_url(str(item.get("source_url") or "")):
                download += f" / [PDF](/api/casebook-files/{encoded_id}/source.pdf)"
        lines.append(f"- {title}({source}): {result}{download}")
    block = "\n".join(lines)
    marker = "\n\n**공식 사이트 확인**"
    idx = text.find(marker)
    if idx >= 0:
        return text[:idx].rstrip() + "\n\n" + block + text[idx:]
    return text.rstrip() + "\n\n" + block


def _insert_after_summary(text: str, block: str) -> str:
    if block in text:
        return text
    match = re.search(
        r"(?s)^(\*\*[^*\n]*요약[^*\n]*\*\*.*?)(\n\n---|\n\n\*\*[^*\n]+\*\*)",
        text,
    )
    if match:
        return text[: match.end(1)].rstrip() + "\n\n" + block + text[match.start(2) :]
    return block + "\n\n" + text.lstrip()


def _reinforce_payment_recovery_steps(text: str, ctx: Dict[str, Any]) -> str:
    inst_ids = {str(inst.get("id") or "") for inst in ctx.get("institutions", [])}
    source = json.dumps(ctx.get("case_record") or {}, ensure_ascii=False) + "\n" + "\n".join(
        msg.get("content", "") for msg in ctx.get("recent_messages", [])
    )
    has_money_transfer = any(term in source for term in ("계좌", "이체", "송금", "간편송금", "돈 보내"))
    phishing_like = (
        "fss" in inst_ids
        or any(term in source for term in ("보이스피싱", "메신저피싱", "안전계좌", "검찰", "가족 사칭", "폰이 고장"))
    )
    if phishing_like:
        block = (
            "**긴급 조치**\n"
            "- 지금 바로 거래 은행 또는 간편송금 앱 고객센터에 연락하고, 112 또는 금융감독원 1332를 통해 사기이용계좌 지급정지와 피해구제 절차를 문의하세요.\n"
            "- 지급정지는 돈이 인출되기 전일수록 효과가 크며, 이미 인출된 금액은 회수가 어려울 수 있습니다.\n"
            "- 경찰서/ECRM 신고 후 사건사고사실확인원을 발급받아 은행에 제출하고, 지급정지 신청일로부터 3영업일 이내 피해구제신청서를 접수하는 흐름을 확인하세요."
        )
        if "**긴급 조치" not in text:
            return _insert_after_summary(text, block)
        return text
    if "police_ecrm" in inst_ids and has_money_transfer and "상대방 계좌번호" not in text:
        block = (
            "**정보 확인 팁**\n"
            "- 상대방 계좌번호, 거래 일시, 금액, 이체내역 위치를 모르면 은행 또는 간편송금 앱의 최근 이체내역에서 먼저 확인하세요.\n"
            "- 계좌 지급정지는 인출 전일수록 효과가 있고, 시간이 지나 이미 인출되면 회수가 어려울 수 있습니다."
        )
        return _insert_after_summary(text, block)
    return text


def _stream_out_of_scope(
    case_id: str,
    summary: str,
    triage: Dict[str, Any],
    routing: Dict[str, Any],
) -> Iterator[Dict[str, Any]]:
    cs = get_case_store()
    reply = ga.generate_out_of_scope_guide(summary, triage)
    yield {
        "type": "status",
        "stage": "legal",
        "message": "Legal Agent가 관련 법령과 위반 가능성을 정리하고 있어요…",
    }
    legal_query = _legal_query_for_out_of_scope(summary, triage, routing)
    legal_queries = [legal_query, summary, str(triage.get("reason") or ""), str(routing.get("rationale") or "")]
    legal = ga.retrieve_legal_multi(legal_queries, [], top_k=4)
    legal_analysis = ga.analyze_legal_context(
        {"요약": summary, "범위판단": triage, "라우팅": routing},
        legal,
    )
    yield _agent_debug_event(
        "retrieval",
        "routing",
        {"tool": "RAG Search", "query": legal_query, "queries": legal_queries, "case_types": []},
        _legal_hits_debug(legal),
        kind="tool",
    )
    yield _agent_debug_event(
        "legal",
        "legal",
        {"tool": "Legal Agent", "legal_hits": _legal_hits_debug(legal), "case_record": {"요약": summary, "범위판단": triage}},
        legal_analysis,
    )
    reply = _append_legal_analysis_brief(reply, legal_analysis)
    casebook_query = _casebook_query_for_out_of_scope(summary, triage, routing)
    casebook_queries = [casebook_query, summary, str(triage.get("reason") or ""), str(routing.get("rationale") or "")]
    casebook_ctx = _casebook_context_from_queries(case_id, casebook_queries)
    yield _agent_debug_event(
        "casebook",
        "routing",
        {"tool": "Casebook Search", "query": casebook_ctx.get("casebook_query"), "queries": casebook_queries},
        _casebook_hits_debug(casebook_ctx),
        kind="tool",
    )
    reply = _append_casebook_brief(reply, casebook_ctx)
    casebook_ids = [item.get("id") for item in casebook_ctx.get("casebook_accessible", []) if item.get("id")]
    cs.update_case(
        case_id,
        stage="out_of_scope",
        routing={**routing, "casebook_query": casebook_query, "casebook_result_ids": casebook_ids},
    )
    full = yield from _stream_text_static(reply)
    cs.add_message(case_id, "assistant", full)
    artifact = _similar_cases_artifact_event(casebook_ctx)
    if artifact:
        yield artifact
    yield {"type": "done", "stage": "out_of_scope", "progress": va.progress("out_of_scope")}


def _route_and_maybe_guide(case_id: str, case: Dict[str, Any], messages: list[Dict[str, str]]) -> Iterator[Dict[str, Any]]:
    cs = get_case_store()
    summary = _triage_summary(case, messages)
    yield {"type": "status", "stage": "routing", "message": "Routing Agent가 접수 가능한 기관과 절차를 판단하고 있어요…"}
    route = ga.route(summary)
    yield _agent_debug_event(
        "routing",
        "routing",
        {"task": "접수 기관과 법령/사례 검색 쿼리 판단", "summary": summary},
        route,
    )
    yield {"type": "status", "stage": "triage", "message": "Triage Agent가 라우팅 결과가 서비스 범위에 맞는지 재검수하고 있어요…"}
    scope_review = ga.review_scope_after_route(summary, case["routing"].get("triage", {}), route)
    yield _agent_debug_event(
        "triage",
        "triage",
        {
            "task": "routing 결과가 서비스 범위에 맞는지 재검수",
            "summary": summary,
            "previous_triage": case["routing"].get("triage", {}),
            "route": route,
        },
        scope_review,
    )
    routing = {**case["routing"], **route, "scope_review": scope_review}
    if not scope_review.get("in_scope", True):
        triage = {
            "in_scope": False,
            "reason": scope_review.get("reason") or "범위 재검수 결과 사기 피해 구제 범위 밖으로 판단",
            "short_guide": scope_review.get("short_guide") or "해당 분쟁조정 기관에 먼저 상담하세요.",
            "next_action": "out_of_scope_guide",
        }
        yield from _stream_out_of_scope(case_id, summary, triage, {**routing, "triage": triage})
        return True
    cs.update_case(case_id, stage="routing", routing=routing)
    if route.get("next_action") == "guide":
        case = cs.get_case(case_id)
        yield {"type": "status", "stage": "routing", "message": "Retrieval Agent와 Legal Agent가 기관 스키마, 관련 법령, 위반 가능성, 유사 사례를 정리하고 있어요…"}
        ctx = ga.build_guidance_context_agentic(case_id)
        yield from _guidance_tool_debug_events(ctx)
        if ctx["schema_generated"]:
            yield {
                "type": "status",
                "stage": "routing",
                "message": "신고 절차 초안을 새로 만들었어요. 공식 사이트 재확인이 필요합니다.",
            }
        full = yield from _stream_guidance(ctx)
        cs.add_message(case_id, "assistant", full)
        cs.update_case(case_id, stage="guide")
        if route.get("needs_document"):
            for inst in ctx["institutions"][:1]:
                templates = inst.get("document_templates") or ["신고서"]
                doc_type = templates[0]
                doc = ga.generate_document(doc_type, ctx["case_record"], inst)
                title = f"[{inst['name']}] {doc_type} 초안"
                log_chat_event(
                    case_id,
                    "artifact",
                    content=doc,
                    metadata={"kind": "document", "title": title, "institution": inst.get("name")},
                )
                yield {
                    "type": "artifact",
                    "kind": "document",
                    "title": title,
                    "content": doc,
                }
            cs.update_case(case_id, stage="completed")
            yield {"type": "done", "stage": "completed", "progress": va.progress("completed")}
            return True
        yield {"type": "done", "stage": "guide", "progress": va.progress("guide")}
        return True
    return False


def handle_turn(case_id: str, user_message: str) -> Iterator[Dict[str, Any]]:
    cs = get_case_store()
    cs.add_message(case_id, "user", user_message)
    last_ctx: Dict[str, Any] | None = None

    case = cs.get_case(case_id)
    messages = cs.get_messages(case_id)
    if case and _needs_initial_intent_gate(case) and not _has_substantive_help_request(messages):
        yield {
            "type": "status",
            "stage": "respond",
            "message": "Intent Gate Agent가 첫 메시지의 의도를 확인하고 있어요…",
        }
        gate = ga.initial_intent_gate(messages)
        yield _agent_debug_event(
            "respond",
            "respond",
            {
                "task": "첫 메시지 의도 확인",
                "case_stage": case.get("stage"),
                "recent_messages": messages[-6:],
            },
            gate,
        )
        decision = gate.get("decision")
        if decision in ("clarify", "respond"):
            stage = "respond"
            yield {
                "type": "status",
                "stage": stage,
                "message": _status_for(stage, gate.get("reason", "")),
            }
            reply = gate.get("assistant_reply") or "SOS는 사기 피해와 법률/분쟁 대응 절차만 도와드릴 수 있습니다. 관련 피해나 분쟁 상황이 있으면 알려주세요."
            full = yield from _stream_text_static(reply)
            cs.add_message(case_id, "assistant", full)
            cs.update_case(case_id, stage=stage)
            yield {"type": "done", "stage": stage, "progress": va.progress(stage)}
            return

    for _ in range(6):
        case = cs.get_case(case_id)
        messages = cs.get_messages(case_id)
        yield {
            "type": "status",
            "stage": "supervisor",
            "message": "Supervisor Agent가 다음에 실행할 전문 Agent를 선택하고 있어요…",
        }
        decision = sa.decide(case, messages)
        yield _agent_debug_event(
            "supervisor",
            "supervisor",
            {
                "task": "다음 실행 agent/action 선택",
                "case_stage": case.get("stage"),
                "case_record": case.get("case_record"),
                "routing": case.get("routing"),
                "recent_messages": messages[-6:],
            },
            decision,
        )
        action = decision["action"]
        stage = decision.get("stage") or action

        yield {
            "type": "status",
            "stage": stage,
            "message": _status_for(action, decision.get("reason", "")),
        }

        if action in ("respond", "safety"):
            reply = decision.get("assistant_reply") or (
                "SOS는 사기 피해와 법률/분쟁 대응 절차만 도와드릴 수 있습니다. 관련 피해나 분쟁 상황이 있으면 알려주세요."
            )
            full = yield from _stream_text_static(reply)
            cs.add_message(case_id, "assistant", full)
            cs.update_case(case_id, stage=stage)
            yield {"type": "done", "stage": stage, "progress": va.progress(stage)}
            return

        if action == "feedback":
            yield from _handle_feedback(case_id, user_message)
            return

        if action == "intake":
            yield {"type": "status", "stage": "intake", "message": "Intake Agent가 피해 사실과 누락 정보를 정리하고 있어요…"}
            extraction = ga.extract_case(messages)
            yield _agent_debug_event(
                "intake",
                "intake",
                {"task": "피해 사실 구조화 및 누락 정보 판단", "recent_messages": messages[-8:]},
                extraction,
            )
            record = _merge_record(case["case_record"], extraction.get("case_record", {}))
            cs.update_case(case_id, stage="intake", case_record=record)
            if _intake_sufficient(record, messages):
                case = cs.get_case(case_id)
                existing_route = case["routing"].get("recommended_institutions") or case["routing"].get("resolved_institutions")
                if existing_route:
                    cs.update_case(
                        case_id,
                        stage="routing",
                        routing={**case["routing"], "intake_sufficient": True},
                    )
                    continue
                summary = _triage_summary(case, messages)
                yield {"type": "status", "stage": "triage", "message": "Triage Agent가 사기 구제 범위와 경계 사례를 판단하고 있어요…"}
                triage = ga.triage(summary)
                yield _agent_debug_event(
                    "triage",
                    "triage",
                    {"task": "사기 구제 범위와 다음 단계 판단", "summary": summary},
                    triage,
                )
                routing = {**case["routing"], "triage": triage, "intake_sufficient": True}
                if not triage.get("in_scope", True):
                    yield from _stream_out_of_scope(case_id, summary, triage, routing)
                    return
                cs.update_case(case_id, stage="triage", routing=routing)
                if triage.get("next_action") == "routing":
                    case = cs.get_case(case_id)
                    routed = yield from _route_and_maybe_guide(case_id, case, messages)
                    if routed is not None:
                        return
                continue
            question = (extraction.get("follow_up_question") or "").strip()
            if question:
                full = yield from _stream_text_static(question)
                cs.add_message(case_id, "assistant", full)
                yield {"type": "done", "stage": "intake", "progress": va.progress("intake")}
                return
            continue

        if action == "triage":
            summary = _triage_summary(case, messages)
            yield {"type": "status", "stage": "triage", "message": "Triage Agent가 사기 구제 범위와 경계 사례를 판단하고 있어요…"}
            triage = ga.triage(summary)
            yield _agent_debug_event(
                "triage",
                "triage",
                {"task": "사기 구제 범위와 다음 단계 판단", "summary": summary},
                triage,
            )
            routing = {**case["routing"], "triage": triage}
            if not triage.get("in_scope", True):
                yield from _stream_out_of_scope(case_id, summary, triage, routing)
                return
            cs.update_case(case_id, stage="triage", routing=routing)
            if triage.get("next_action") == "routing":
                case = cs.get_case(case_id)
                routed = yield from _route_and_maybe_guide(case_id, case, messages)
                if routed is not None:
                    return
            continue

        if action == "routing":
            routed = yield from _route_and_maybe_guide(case_id, case, messages)
            if routed is not None:
                return
            continue

        if action == "guide":
            yield {"type": "status", "stage": "routing", "message": "Retrieval Agent와 Legal Agent가 기관 스키마, 관련 법령, 위반 가능성, 유사 사례를 정리하고 있어요…"}
            last_ctx = ga.build_guidance_context_agentic(case_id)
            yield from _guidance_tool_debug_events(last_ctx)
            if last_ctx["schema_generated"]:
                yield {
                    "type": "status",
                    "stage": "routing",
                    "message": "신고 절차 초안을 새로 만들었어요. 공식 사이트 재확인이 필요합니다.",
                }
            full = yield from _stream_guidance(last_ctx)
            cs.add_message(case_id, "assistant", full)
            cs.update_case(case_id, stage="guide")
            if not decision.get("needs_document"):
                yield {"type": "done", "stage": "guide", "progress": va.progress("guide")}
                return
            continue

        if action == "document":
            ctx = last_ctx or ga.build_guidance_context_agentic(case_id)
            if last_ctx is None:
                yield from _guidance_tool_debug_events(ctx)
            for inst in ctx["institutions"][:1]:
                templates = inst.get("document_templates") or ["신고서"]
                doc_type = templates[0]
                doc = ga.generate_document(doc_type, ctx["case_record"], inst)
                title = f"[{inst['name']}] {doc_type} 초안"
                log_chat_event(
                    case_id,
                    "artifact",
                    content=doc,
                    metadata={"kind": "document", "title": title, "institution": inst.get("name")},
                )
                yield {
                    "type": "artifact",
                    "kind": "document",
                    "title": title,
                    "content": doc,
                }
            cs.update_case(case_id, stage="completed")
            yield {"type": "done", "stage": "completed", "progress": va.progress("completed")}
            return

    case = cs.get_case(case_id)
    messages = cs.get_messages(case_id)
    routing = case.get("routing") or {}
    if _has_meaningful_record(case.get("case_record") or {}):
        existing_route = (
            routing.get("recommended_institutions")
            or routing.get("resolved_institutions")
            or routing.get("triage")
        )
        if existing_route:
            yield {
                "type": "status",
                "stage": "routing",
                "message": "Retrieval Agent와 Legal Agent가 기관 스키마, 관련 법령, 위반 가능성, 유사 사례를 정리하고 있어요…",
            }
            ctx = last_ctx or ga.build_guidance_context_agentic(case_id)
            if last_ctx is None:
                yield from _guidance_tool_debug_events(ctx)
            if ctx["schema_generated"]:
                yield {
                    "type": "status",
                    "stage": "routing",
                    "message": "신고 절차 초안을 새로 만들었어요. 공식 사이트 재확인이 필요합니다.",
                }
            full = yield from _stream_guidance(ctx)
            cs.add_message(case_id, "assistant", full)
            cs.update_case(case_id, stage="guide")
            yield {"type": "done", "stage": "guide", "progress": va.progress("guide")}
            return
        routed = yield from _route_and_maybe_guide(case_id, case, messages)
        if routed is not None:
            return

    fallback = "지금까지 알려주신 내용만으로도 다음 단계 안내는 가능합니다. 피해 유형, 금액, 송금 방식, 상대방 정보를 더 기억나는 범위에서 알려주시면 더 정확히 이어서 도와드릴게요."
    full = yield from _stream_text_static(fallback)
    cs.add_message(case_id, "assistant", full)
    case = cs.get_case(case_id)
    yield {"type": "done", "stage": case["stage"], "progress": va.progress(case["stage"])}


def _status_for(action: str, reason: str = "") -> str:
    labels = {
        "safety": "Safety Agent가 긴급 위험과 금지 요청 여부를 확인하고 있어요…",
        "intake": "Intake Agent가 사건 내용을 구조화할 준비를 하고 있어요…",
        "triage": "Triage Agent가 서비스 범위와 다음 단계를 판단하고 있어요…",
        "routing": "Routing Agent가 적합한 기관과 검색 쿼리를 고르고 있어요…",
        "guide": "Guide Agent가 맞춤 안내문을 작성하고 있어요…",
        "document": "Document Agent가 제출 문서 초안을 작성하고 있어요…",
        "feedback": "Feedback Agent가 신고 결과와 수정 요청을 분석하고 있어요…",
        "respond": "Response Agent가 짧은 답변을 준비하고 있어요…",
    }
    return labels.get(action, "Supervisor Agent가 다음 단계를 판단하고 있어요…")


# ----------------------------- 검증 Agent 경로 -----------------------------
def _handle_feedback(case_id: str, feedback: str) -> Iterator[Dict[str, Any]]:
    cs = get_case_store()
    yield {"type": "status", "stage": "verify", "message": "피드백을 분석하고 있어요…"}
    result = va.analyze_feedback(feedback)
    outcome = va.record_outcome(case_id, result)

    label = result.get("label")
    if label == "report":
        st = (outcome or {}).get("status") or "기록됨"
        reply = f"신고 결과를 기록했어요(상태: {st}). 알려주셔서 감사합니다. 추가로 도울 일이 있을까요?"
    elif label == "revision":
        reply = "어떤 부분을 수정·보완하면 좋을지 조금 더 구체적으로 알려주시겠어요?"
    elif label == "negative":
        reply = (
            "도움이 부족했다면 죄송해요. 어떤 부분이 막히셨는지 알려주시면 다시 쉽게 안내해 드릴게요. "
            "참고로 신고 서류는 사실 그대로 정확히 적는 것이 중요하고, 증거(대화·이체내역)를 함께 첨부하면 도움이 됩니다."
        )
    else:
        reply = "도움이 되었다니 다행이에요. 신고를 진행하시고 결과를 알려주시면 기록해 둘게요. 더 궁금한 점이 있으면 편하게 물어보세요."

    full = yield from _stream_text_static(reply)
    cs.add_message(case_id, "assistant", full)
    case = cs.get_case(case_id)
    yield {"type": "done", "stage": case["stage"], "progress": va.progress(case["stage"]), "feedback": result}


# ----------------------------- 스트리밍 헬퍼 -----------------------------
def _stream_guidance(ctx: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    llm = get_client()
    inst_view = [
        {
            k: i.get(k)
            for k in (
                "name", "scope", "eligibility", "channels", "report_flow",
                "required_evidence", "prepare_documents", "exceptions",
                "processing_period", "source_url", "verified", "generated",
            )
            if i.get(k) is not None
        }
        for i in ctx["institutions"]
    ]
    legal_view = [{"title": l["title"], "text": l["text"][:400]} for l in ctx["legal"]]
    legal_analysis = ctx.get("legal_analysis") or {}
    prompt_casebook_cases = ctx.get("casebook_cases", [])
    output_casebook_ctx = _casebook_output_context(ctx, prompt_casebook_cases)
    prompt = prompts.GUIDANCE_INSTRUCTION.format(
        case_json=json.dumps(ctx["case_record"], ensure_ascii=False),
        conversation_json=json.dumps(ctx.get("recent_messages", []), ensure_ascii=False),
        institutions_json=json.dumps(inst_view, ensure_ascii=False),
        legal_json=json.dumps(legal_view, ensure_ascii=False),
        legal_analysis_json=json.dumps(legal_analysis, ensure_ascii=False) if legal_analysis else "없음",
        casebook_json=json.dumps(prompt_casebook_cases, ensure_ascii=False)
        if prompt_casebook_cases
        else "없음",
        similar_json=json.dumps(ctx["similar_cases"], ensure_ascii=False) if ctx["similar_cases"] else "없음",
    )
    source_text = json.dumps(ctx["case_record"], ensure_ascii=False) + "\n" + "\n".join(
        m.get("content", "") for m in ctx.get("recent_messages", [])
    )
    acc = []
    chunk = ""
    yield {"type": "status", "stage": "guide", "message": "Guide Agent가 답변을 실시간으로 작성하기 시작했어요…"}
    yield _agent_debug_event(
        "guide",
        "guide",
        {
            "task": "사용자 안내문 스트리밍 생성",
            "case_record": ctx.get("case_record"),
            "institutions": inst_view,
            "legal_analysis": legal_analysis,
            "casebook_cases": prompt_casebook_cases,
        },
        "",
    )
    for piece in llm.stream(
        [
            {"role": "system", "content": prompts.SYSTEM_PERSONA},
            {"role": "user", "content": prompt},
        ],
        enable_thinking=False,
        max_tokens=1600,
        temperature=0.25,
    ):
        acc.append(piece)
        chunk += piece
        if len(chunk) >= 24 or piece.endswith(("\n", ".", "!", "?", "。")):
            yield {"type": "token", "text": chunk}
            chunk = ""
    if chunk:
        yield {"type": "token", "text": chunk}
    final = ga.finalize_guidance_text("".join(acc), source_text)
    if output_casebook_ctx.get("casebook_cases"):
        final = re.sub(
            r"제공된\s*유사\s*사례집[^.\n]*(?:없|생략)[^.\n]*(?:\.|$)",
            "공개 사례집 검색 결과는 아래 유사 사례 원문 모음 파일에서 확인할 수 있습니다. 정확히 같은 결과를 보장하지 않는 참고자료로 보세요.",
            final,
        )
    final = _reinforce_payment_recovery_steps(final, ctx)
    final = _append_casebook_brief(final, output_casebook_ctx)
    final = _append_official_sites(final, ctx["institutions"])
    if final != "".join(acc):
        yield {"type": "replace", "text": final}
    full = final
    artifact = _similar_cases_artifact_event(output_casebook_ctx)
    if artifact:
        yield artifact
    return full


def _stream_text_static(text: str) -> Iterator[Dict[str, Any]]:
    """정적 텍스트를 토큰 이벤트처럼 흘려보낸다(스트리밍 UI 일관성)."""
    # 자연스러운 청크 단위로 전송
    chunk = ""
    for ch in text:
        chunk += ch
        if len(chunk) >= 12 or ch in "\n.!?。":
            yield {"type": "token", "text": chunk}
            chunk = ""
    if chunk:
        yield {"type": "token", "text": chunk}
    return text
