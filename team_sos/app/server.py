"""FastAPI 백엔드 + SSE 스트리밍.

엔드포인트:
  GET  /                  웹 챗봇 UI
  POST /api/session       새 사건(case) 세션 생성
  POST /api/chat          (SSE) 사용자 메시지 처리, 토큰/상태/문서 스트리밍
  POST /api/consent       사건 DB화 동의 기록 (구현계획서 §8-7)
  GET  /api/case/{cid}    사건 상태/진척도 조회
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import casebook, config
from .agents import verify_agent as va
from .orchestrator import handle_turn
from .stores import get_case_store

app = FastAPI(title="SOS - Scam Overcome System")
STATIC_DIR = Path(__file__).resolve().parent / "static"
DOCS_AGENTS_DIR = Path(__file__).resolve().parents[2] / "docs" / "Agents"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
if DOCS_AGENTS_DIR.exists():
    app.mount("/debug/agents", StaticFiles(directory=DOCS_AGENTS_DIR), name="debug-agents")


@app.on_event("startup")
def _startup() -> None:
    config.require_credentials()
    # 인덱스 예열 (최초 1회 빌드/로드): 법령 + 피해 사례집
    from . import casebook, rag

    rag.warmup()
    casebook.warmup()


@app.get("/")
def index() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={"Cache-Control": "no-store, max-age=0"},
    )


def _casebook_filename(case_id: str) -> str:
    safe_id = re.sub(r"[^A-Za-z0-9_-]+", "_", case_id).strip("_")
    return f"casebook_{safe_id[-90:] or 'case'}.md"


@app.get("/api/casebook-files/{case_id}/download.md")
def download_casebook_markdown(case_id: str) -> Response:
    content = casebook.markdown_for_case(case_id)
    if content is None:
        raise HTTPException(404, "casebook case not found")
    return Response(
        content=content,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{_casebook_filename(case_id)}"'},
    )


@app.get("/api/casebook-files/{case_id}/source")
def download_casebook_source(case_id: str) -> FileResponse:
    source = casebook.source_file_for_case(case_id)
    if source is None:
        raise HTTPException(404, "source file not found")
    return FileResponse(source, filename=source.name)


@app.get("/api/casebook-files/{case_id}/source.pdf")
def download_casebook_source_pdf(case_id: str) -> FileResponse:
    try:
        source = casebook.source_pdf_for_case(case_id)
    except Exception as exc:  # noqa: BLE001 - convert upstream/cache failures to HTTP status.
        raise HTTPException(502, f"law.go.kr PDF download failed: {exc}") from exc
    if source is None:
        raise HTTPException(404, "PDF source not available for this case")
    return FileResponse(
        source,
        media_type="application/pdf",
        filename=casebook.source_pdf_filename_for_case(case_id),
    )


class SessionResp(BaseModel):
    case_id: str


@app.post("/api/session", response_model=SessionResp)
def new_session() -> SessionResp:
    cid = get_case_store().create_case()
    return SessionResp(case_id=cid)


class ConsentReq(BaseModel):
    case_id: str
    consent: bool


@app.post("/api/consent")
def consent(req: ConsentReq) -> dict:
    cs = get_case_store()
    if not cs.get_case(req.case_id):
        raise HTTPException(404, "case not found")
    cs.update_case(req.case_id, consent_store=1 if req.consent else 0)
    return {"ok": True, "consent": req.consent}


@app.get("/api/case/{cid}")
def get_case(cid: str) -> dict:
    case = get_case_store().get_case(cid)
    if not case:
        raise HTTPException(404, "case not found")
    return {
        "case_id": cid,
        "stage": case["stage"],
        "progress": va.progress(case["stage"]),
        "case_record": case["case_record"],
        "consent_store": case["consent_store"],
        "outcome": case["outcome"],
    }


class ChatReq(BaseModel):
    case_id: str
    message: str


@app.post("/api/chat")
def chat(req: ChatReq) -> StreamingResponse:
    cs = get_case_store()
    if not cs.get_case(req.case_id):
        raise HTTPException(404, "case not found")

    def event_stream():
        try:
            for ev in handle_turn(req.case_id, req.message):
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        except Exception as exc:  # noqa: BLE001
            err = {"type": "error", "message": f"처리 중 오류가 발생했어요: {exc}"}
            yield f"data: {json.dumps(err, ensure_ascii=False)}\n\n"
        yield "data: {\"type\": \"end\"}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def main() -> None:
    import uvicorn

    uvicorn.run("app.server:app", host=config.SOS_HOST, port=config.SOS_PORT, reload=False)


if __name__ == "__main__":
    main()
