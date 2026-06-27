"""데이터 저장소.

- CaseStore: 사건 case 저장소 (SQLite). user 정보·사건 정보·대화·진척/성공 보고 기록.
- SchemaStore: 기관별 스키마 저장소 (JSON 파일). 큐레이션 시드 + LLM 생성 스키마.

개인정보 주의(구현계획서 §8-7): 민감정보는 마스킹 후 저장하는 것을 권장하나,
MVP 단계에서는 원문 저장 + 로컬 SQLite 격리로 시작한다. 마스킹/암호화는 후속 과제.
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import config
from .chat_logger import log_chat_event


# ----------------------------- Case Store -----------------------------
class CaseStore:
    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = db_path or config.SOS_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS cases (
                    id TEXT PRIMARY KEY,
                    created_at REAL,
                    updated_at REAL,
                    stage TEXT,
                    consent_store INTEGER DEFAULT 0,
                    case_record TEXT,      -- JSON
                    routing TEXT,          -- JSON (추천 기관 등)
                    outcome TEXT           -- JSON (사용자 사후 보고 기반 성공/진척)
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id TEXT,
                    ts REAL,
                    role TEXT,
                    content TEXT,
                    FOREIGN KEY(case_id) REFERENCES cases(id)
                );
                """
            )

    def create_case(self) -> str:
        cid = uuid.uuid4().hex[:12]
        now = time.time()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO cases (id, created_at, updated_at, stage, case_record, routing, outcome)"
                " VALUES (?,?,?,?,?,?,?)",
                (cid, now, now, "intake", "{}", "{}", "{}"),
            )
        log_chat_event(cid, "case_created", metadata={"stage": "intake"}, ts=now)
        return cid

    def get_case(self, cid: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM cases WHERE id=?", (cid,)).fetchone()
            if not row:
                return None
            d = dict(row)
            for k in ("case_record", "routing", "outcome"):
                d[k] = json.loads(d[k] or "{}")
            return d

    def update_case(self, cid: str, **fields: Any) -> None:
        if not fields:
            return
        cols, vals = [], []
        for k, v in fields.items():
            if k in ("case_record", "routing", "outcome") and not isinstance(v, str):
                v = json.dumps(v, ensure_ascii=False)
            cols.append(f"{k}=?")
            vals.append(v)
        cols.append("updated_at=?")
        vals.append(time.time())
        vals.append(cid)
        with self._conn() as conn:
            conn.execute(f"UPDATE cases SET {', '.join(cols)} WHERE id=?", vals)

    def add_message(self, cid: str, role: str, content: str) -> None:
        now = time.time()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO messages (case_id, ts, role, content) VALUES (?,?,?,?)",
                (cid, now, role, content),
            )
        log_chat_event(cid, "message", role=role, content=content, ts=now)

    def get_messages(self, cid: str, limit: int = 50) -> List[Dict[str, str]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT role, content FROM messages WHERE case_id=? ORDER BY id ASC LIMIT ?",
                (cid, limit),
            ).fetchall()
            return [{"role": r["role"], "content": r["content"]} for r in rows]

    def find_similar_cases(self, keywords: List[str], limit: int = 3) -> List[Dict[str, Any]]:
        """사건 case 저장소 내 유사 과거 사건 검색 (간이 LIKE 매칭).

        동의(consent_store=1)된 사건만 대상으로 한다(구현계획서 §8-7).
        """
        if not keywords:
            return []
        with self._conn() as conn:
            clause = " OR ".join(["case_record LIKE ?"] * len(keywords))
            params = [f"%{k}%" for k in keywords] + [limit]
            rows = conn.execute(
                f"SELECT id, case_record, routing, outcome FROM cases "
                f"WHERE consent_store=1 AND ({clause}) ORDER BY updated_at DESC LIMIT ?",
                params,
            ).fetchall()
            out = []
            for r in rows:
                out.append(
                    {
                        "id": r["id"],
                        "case_record": json.loads(r["case_record"] or "{}"),
                        "routing": json.loads(r["routing"] or "{}"),
                        "outcome": json.loads(r["outcome"] or "{}"),
                    }
                )
            return out


# ---------------------------- Schema Store ----------------------------
class SchemaStore:
    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or config.SCHEMA_STORE_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_text(
                json.dumps({"_meta": {}, "institutions": {}}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

    def _load(self) -> Dict[str, Any]:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _save(self, data: Dict[str, Any]) -> None:
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def all(self) -> Dict[str, Any]:
        return self._load().get("institutions", {})

    def get(self, inst_id: str) -> Optional[Dict[str, Any]]:
        return self.all().get(inst_id)

    def find_by_case_types(self, case_types: List[str]) -> List[Dict[str, Any]]:
        """사건 유형과 매칭되는 기관 스키마를 반환 (다이어그램 '스키마 존재 여부 탐색')."""
        wanted = set(case_types)
        matches = []
        for inst in self.all().values():
            if wanted & set(inst.get("case_types", [])):
                matches.append(inst)
        return matches

    def find_by_name(self, name_or_alias: str) -> Optional[Dict[str, Any]]:
        q = name_or_alias.strip().lower()
        for inst in self.all().values():
            names = [inst.get("name", "")] + inst.get("aliases", [])
            if any(q in n.lower() or n.lower() in q for n in names if n):
                return inst
        return None

    def add_generated_schema(self, inst_id: str, schema: Dict[str, Any]) -> None:
        """LLM이 생성한 신규 스키마를 저장 (다이어그램 ③-N).

        구현계획서 §8-3 합의: 검수 게이트는 후속 과제. 따라서 generated=true,
        verified=false 로 표기하여 미검증 출처임을 명시한다.
        """
        data = self._load()
        schema = dict(schema)
        schema.setdefault("id", inst_id)
        schema["generated"] = True
        schema["verified"] = False
        data.setdefault("institutions", {})[inst_id] = schema
        self._save(data)


_case_store: Optional[CaseStore] = None
_schema_store: Optional[SchemaStore] = None


def get_case_store() -> CaseStore:
    global _case_store
    if _case_store is None:
        _case_store = CaseStore()
    return _case_store


def get_schema_store() -> SchemaStore:
    global _schema_store
    if _schema_store is None:
        _schema_store = SchemaStore()
    return _schema_store
