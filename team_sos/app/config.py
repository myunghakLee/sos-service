"""중앙 설정. .env 파일을 (의존성 없이) 로드하고 환경변수로 노출한다."""
from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """경량 .env 로더 (python-dotenv 의존성 회피)."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip('"').strip("'")
        # 이미 셸에서 주입된 값이 있으면 덮어쓰지 않는다.
        os.environ.setdefault(key, val)


_load_dotenv(PROJECT_ROOT / ".env")


def _path(env_key: str, default_rel: str) -> Path:
    val = os.environ.get(env_key, default_rel)
    p = Path(val)
    return p if p.is_absolute() else (PROJECT_ROOT / p)


def _bool(env_key: str, default: str = "1") -> bool:
    return os.environ.get(env_key, default).lower() not in ("0", "false", "no")


# --- K-EXAONE (Friendli) ---
FRIENDLI_TOKEN = os.environ.get("FRIENDLI_TOKEN", "")
FRIENDLI_ENDPOINT_ID = os.environ.get("FRIENDLI_ENDPOINT_ID", "")
FRIENDLI_BASE_URL = os.environ.get(
    "FRIENDLI_BASE_URL", "https://api.friendli.ai/dedicated/v1"
)

# --- 데이터 경로 ---
LEGAL_CORPUS_PATH = _path(
    "LEGAL_CORPUS_PATH",
    "/data/workspace/mun-hak.lee/experiments/sos-demo1/DB/legal_documents.jsonl",
)
CASEBOOK_PATH = _path(
    "CASEBOOK_PATH",
    "/data/workspace/mun-hak.lee/experiments/sos-demo1/DB/casebook_cases.jsonl",
)
SOS_DB_PATH = _path("SOS_DB_PATH", "data/sos.db")
RAG_INDEX_PATH = _path("RAG_INDEX_PATH", "data/index/legal_bm25.pkl")
CASEBOOK_INDEX_PATH = _path("CASEBOOK_INDEX_PATH", "data/index/casebook_bm25.pkl")
SCHEMA_STORE_PATH = _path("SCHEMA_STORE_PATH", "data/schemas/institutions.json")
CHAT_LOG_DIR = _path("CHAT_LOG_DIR", "data/chat_logs")
CHAT_LOG_ENABLED = _bool("CHAT_LOG_ENABLED", "1")
LAW_PDF_CACHE_DIR = _path("LAW_PDF_CACHE_DIR", "data/law_pdfs")

# --- DocumentParser unified RAG ---
UNIFIED_RAG_ENABLED = _bool("UNIFIED_RAG_ENABLED", "1")
UNIFIED_RAG_BASE_PATH = _path("UNIFIED_RAG_BASE_PATH", "/workspace/data_processed/unified_corpus")

# --- 서버 ---
SOS_HOST = os.environ.get("SOS_HOST", "0.0.0.0")
SOS_PORT = int(os.environ.get("SOS_PORT", "8000"))


def require_credentials() -> None:
    missing = [
        k
        for k in ("FRIENDLI_TOKEN", "FRIENDLI_ENDPOINT_ID")
        if not os.environ.get(k)
    ]
    if missing:
        raise RuntimeError(
            f"필수 자격증명 누락: {', '.join(missing)}. .env 파일을 확인하세요 "
            f"(.env.example 참고)."
        )
