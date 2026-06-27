"""law.go.kr 판례 원문 PDF 캐시.

law.go.kr 판례 상세 링크는 PDF 파일을 정적 URL로 노출하지 않고, 저장 레이어의
폼을 `precPdfPrint.do`로 제출할 때 PDF를 생성한다. 이 모듈은 `precSeq` 기반으로
공식 PDF를 받아 앱 서버의 캐시 디렉터리에 보관한다.
"""
from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path
from typing import Dict, Iterable, Iterator, Optional
from urllib.parse import parse_qs, urlparse

import httpx

from . import config

BASE_URL = "https://www.law.go.kr/LSW/"
INFO_PATH = "precInfoP.do"
LAYER_PATH = "precOutPutLayer.do"
PDF_PATH = "precPdfPrint.do"
PREC_SEQ_RE = re.compile(r"^[0-9]{3,}$")


class LawPdfError(RuntimeError):
    """PDF 캐시/다운로드 실패."""


def prec_seq_from_url(url: str) -> Optional[str]:
    parsed = urlparse(str(url or "").strip())
    if parsed.netloc.lower() not in {"www.law.go.kr", "law.go.kr"}:
        return None
    if not parsed.path.endswith(f"/{INFO_PATH}") and not parsed.path.endswith(INFO_PATH):
        return None
    seq = (parse_qs(parsed.query).get("precSeq") or [""])[0].strip()
    return seq if PREC_SEQ_RE.match(seq) else None


def is_law_precedent_url(url: str) -> bool:
    return prec_seq_from_url(url) is not None


def cache_path_for_prec_seq(prec_seq: str) -> Path:
    if not PREC_SEQ_RE.match(str(prec_seq or "")):
        raise ValueError(f"invalid precSeq: {prec_seq!r}")
    return config.LAW_PDF_CACHE_DIR / f"prec_{prec_seq}.pdf"


def filename_for_prec_seq(prec_seq: str) -> str:
    return f"law_precedent_{prec_seq}.pdf"


def _headers(referer: str) -> Dict[str, str]:
    return {
        "User-Agent": "Mozilla/5.0 SOS PDF Cache",
        "Referer": referer,
        "Accept": "application/pdf,text/html,*/*",
    }


def download_prec_pdf(prec_seq: str, *, timeout: float = 45.0) -> bytes:
    if not PREC_SEQ_RE.match(str(prec_seq or "")):
        raise LawPdfError(f"invalid precSeq: {prec_seq!r}")

    info_url = f"{BASE_URL}{INFO_PATH}?precSeq={prec_seq}"
    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        info = client.get(info_url, headers=_headers(info_url))
        info.raise_for_status()

        # 세션 쿠키와 출력 레이어 초기화를 맞춘 뒤 PDF 저장 폼과 같은 파라미터로 제출한다.
        layer = client.post(
            f"{BASE_URL}{LAYER_PATH}",
            data={"mode": "0", "preview": "N"},
            headers=_headers(info_url),
        )
        layer.raise_for_status()

        pdf = client.post(
            f"{BASE_URL}{PDF_PATH}",
            data={
                "precSeq": prec_seq,
                "preview": "N",
                "selectedTrialContents": prec_seq,
                "docClsSelectBox": "pdf",
            },
            headers=_headers(info_url),
        )
        pdf.raise_for_status()

    if not pdf.content.startswith(b"%PDF"):
        content_type = pdf.headers.get("content-type", "unknown")
        raise LawPdfError(f"law.go.kr did not return a PDF for precSeq={prec_seq} ({content_type})")
    return pdf.content


def ensure_cached(prec_seq: str, *, force: bool = False) -> Path:
    path = cache_path_for_prec_seq(prec_seq)
    if path.is_file() and not force:
        return path

    path.parent.mkdir(parents=True, exist_ok=True)
    content = download_prec_pdf(prec_seq)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name, suffix=".tmp", delete=False) as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)
    tmp_path.replace(path)
    return path


def ensure_cached_from_url(url: str, *, force: bool = False) -> Optional[Path]:
    seq = prec_seq_from_url(url)
    if not seq:
        return None
    return ensure_cached(seq, force=force)


def iter_prec_urls_from_unified_meta() -> Iterator[str]:
    meta_path = config.UNIFIED_RAG_BASE_PATH / "index" / "meta.jsonl"
    if not meta_path.is_file():
        return
    seen: set[str] = set()
    with meta_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            url = str(rec.get("source_url") or "").strip()
            if not is_law_precedent_url(url) or url in seen:
                continue
            seen.add(url)
            yield url


def iter_prec_seqs(urls: Iterable[str]) -> Iterator[str]:
    seen: set[str] = set()
    for url in urls:
        seq = prec_seq_from_url(url)
        if seq and seq not in seen:
            seen.add(seq)
            yield seq
