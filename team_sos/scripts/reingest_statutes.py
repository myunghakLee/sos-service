"""누락·토막 특별법 9종을 로컬 raw(law.go.kr 본문 HTML)에서 통합 코퍼스로 증분 재적재.

배경: 통합 코퍼스의 특별법 상당수가 "사례가 인용한 조문만" 적재되어 토막난 상태였다
(예: 자본시장법 3조문/실제 442, 할부거래법 1/74). 외부 OPEN API는 OC+IP 등록이 필요해
차단이지만, 수집 당시 받아둔 raw 본문 HTML(`.../small_claims_law_go_kr/.../statute_*_lsInfoR.html`)에
전문이 남아 있어 외부 호출 없이 재적재할 수 있다.

방식(전부 additive, 기존 행 불변):
  raw HTML → 조문 파싱 → 통합 statute 스키마 청크 → bge-m3 임베딩
  → FAISS(IndexFlatIP).add + chunk_ids/meta/rag_chunks append + statute_article_index 병합

--dry-run: 파싱만 하고 법령별 조문 수를 출력(쓰기 없음).
--commit : 백업 후 인덱스에 실제 추가.
"""
from __future__ import annotations

import argparse
import hashlib
import html as _html
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Tuple

RAW_DIR = Path("/workspace/data/raw/legal_documents/small_claims_law_go_kr/2026-06-07")
CORPUS = Path("/workspace/data_processed/unified_corpus")
IDX = CORPUS / "index"

# law_name: (raw 파일명, 약칭 별칭들, topic)
TARGETS: Dict[str, Tuple[str, List[str], List[str]]] = {
    "할부거래에 관한 법률": ("statute_022_704e405c13e064ecf71bb82d_lsInfoR.html", ["할부거래법"], ["consumer", "finance"]),
    "방문판매 등에 관한 법률": ("statute_021_b097cf42468ffcadfb446171_lsInfoR.html", ["방문판매법"], ["consumer"]),
    "약관의 규제에 관한 법률": ("statute_061_876d1451322a0637fe6143e2_lsInfoR.html", ["약관규제법"], ["consumer"]),
    "전자문서 및 전자거래 기본법": ("statute_060_2eae1368bdad2ae216310264_lsInfoR.html", ["전자문서법", "전자거래기본법"], ["consumer", "electronic_transaction"]),
    "금융소비자 보호에 관한 법률": ("statute_042_33536752338f392929a19833_lsInfoR.html", ["금융소비자보호법", "금소법"], ["finance", "consumer"]),
    "전자금융거래법": ("statute_011_f5779c4b900a958a517045b4_lsInfoR.html", ["전자금융거래법"], ["finance", "electronic_transaction"]),
    "신용정보의 이용 및 보호에 관한 법률": ("statute_034_6ec870fcb19987e2df127e0d_lsInfoR.html", ["신용정보법"], ["finance", "privacy"]),
    "자본시장과 금융투자업에 관한 법률": ("statute_044_de4096156af8c283592782f3_lsInfoR.html", ["자본시장법", "자본시장과 금융투자업에 관한 법률"], ["finance"]),
    "정보통신망 이용촉진 및 정보보호 등에 관한 법률": ("statute_015_d2e3f0f5f5c23c3ad55d8f86_lsInfoR.html", ["정보통신망법"], ["privacy", "criminal"]),
}

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")
_ART = re.compile(r"제(\d+)조(?:의(\d+))?\(([^)]{1,60})\)")


def _clean(html_text: str) -> str:
    text = _TAG.sub(" ", html_text)
    text = _html.unescape(text)
    return _WS.sub(" ", text).strip()


def parse_articles(law: str, path: Path) -> List[Dict]:
    """본문 조문만 파싱. 본문은 '조 번호가 처음 감소하는 지점'(=부칙 시작) 직전까지로 본다."""
    text = _clean(path.read_text(encoding="utf-8", errors="ignore"))
    markers = []
    for m in _ART.finditer(text):
        no = int(m.group(1))
        sub = int(m.group(2)) if m.group(2) else None
        markers.append({"start": m.start(), "end": m.end(), "no": no, "sub": sub, "title": m.group(3).strip()})
    if not markers:
        return []
    # 본문 = 첫 조부터 조번호가 strict 감소하기 직전까지 (그 뒤는 부칙/별표)
    main_len = 1
    for i in range(1, len(markers)):
        if markers[i]["no"] < markers[i - 1]["no"]:
            break
        main_len += 1
    articles = []
    seen = set()
    for i in range(main_len):
        mk = markers[i]
        key = (mk["no"], mk["sub"])
        if key in seen:
            continue
        seen.add(key)
        body_end = markers[i + 1]["start"] if i + 1 < len(markers) else len(text)
        body = text[mk["end"]:body_end].strip()
        art_label = f"제{mk['no']}조" + (f"의{mk['sub']}" if mk["sub"] else "")
        article_id = f"{law}#{mk['no']}" + (f"-{mk['sub']}" if mk["sub"] else "")
        raw_text = f"{art_label}({mk['title']})\n{body}".strip()
        articles.append({
            "no": mk["no"], "sub": mk["sub"], "title": mk["title"],
            "article_id": article_id, "raw_text": raw_text,
        })
    return articles


def build_chunks() -> List[Dict]:
    chunks: List[Dict] = []
    for law, (fname, aliases, topics) in TARGETS.items():
        path = RAW_DIR / fname
        if not path.exists():
            print(f"  ❌ {law}: raw 파일 없음 ({fname})", file=sys.stderr)
            continue
        arts = parse_articles(law, path)
        print(f"  {law}: {len(arts)}개 조문 파싱")
        slug = hashlib.md5(law.encode("utf-8")).hexdigest()[:12]
        doc_id = f"legal_document:local_reingest:{slug}"
        rel_path = str(path.relative_to(Path("/workspace")))
        for a in arts:
            cid = "law:add:" + hashlib.md5(a["article_id"].encode("utf-8")).hexdigest()[:14]
            prefix = f"[{law}] 제{a['no']}조" + (f"의{a['sub']}" if a["sub"] else "") + f"({a['title']})"
            embed_text = f"{prefix}\n{a['raw_text']}"
            chunks.append({
                "chunk_id": cid, "doc_id": doc_id, "parent_id": None,
                "group": "statute", "unit_type": "article",
                "raw_text": a["raw_text"], "embed_text": embed_text,
                "law_name": law, "chapter": "", "article_no": a["no"],
                "article_sub": a["sub"], "article_title": a["title"],
                "effective_date": None, "article_id": a["article_id"],
                "source_name": "법제처 국가법령정보센터",
                "source_url": "https://www.law.go.kr/LSW/lsInfoP.do",
                "raw_path": rel_path, "topic": topics,
                "quality_flags": ["local_reingest"],
                "approx_tokens": max(1, len(embed_text) // 2), "over_512": len(embed_text) > 1024,
                "cited_by_case_ids": [], "cited_by_count": 0,
                "version_rank": 1, "is_latest": True,
                "_aliases": aliases,
            })
    return chunks


def meta_record(c: Dict) -> Dict:
    """retriever 가 index/meta.jsonl 에서 로드하는 경량 메타(기존 statute 필드셋과 동일)."""
    return {
        "group": "statute", "unit_type": "article", "parent_id": None,
        "doc_id": c["doc_id"], "is_latest": True, "version_rank": 1,
        "law_name": c["law_name"], "chapter": "", "article_no": c["article_no"],
        "article_title": c["article_title"], "article_id": c["article_id"],
        "cited_by_count": 0, "cited_by_case_ids": [],
        "case_title": None, "casebook_title": None, "category": None, "cited_article_ids": None,
        "source_name": c["source_name"], "source_url": c["source_url"], "raw_path": c["raw_path"],
        "approx_tokens": c["approx_tokens"], "quality_flags": ["local_reingest"],
        "chunk_id": c["chunk_id"], "snippet": c["raw_text"][:300],
    }


def chunk_record(c: Dict) -> Dict:
    rec = {k: v for k, v in c.items() if k != "_aliases"}
    return rec


def commit(chunks: List[Dict]) -> None:
    import faiss
    import numpy as np
    from sentence_transformers import SentenceTransformer
    import torch

    backup = CORPUS / "index_backup_reingest"
    backup.mkdir(exist_ok=True)
    for fn in ["faiss_ip.index", "chunk_ids.json", "meta.jsonl"]:
        dst = backup / fn
        if not dst.exists():
            print(f"  백업: {fn} → {dst}")
            shutil.copy2(IDX / fn, dst)
    art_idx_path = CORPUS / "statute_article_index.json"
    if not (backup / "statute_article_index.json").exists():
        shutil.copy2(art_idx_path, backup / "statute_article_index.json")

    print("  bge-m3 임베딩 ...")
    model = SentenceTransformer("BAAI/bge-m3", device="cuda" if torch.cuda.is_available() else "cpu")
    model.max_seq_length = 512
    embeds = model.encode([c["embed_text"] for c in chunks], normalize_embeddings=True,
                          convert_to_numpy=True, batch_size=32, show_progress_bar=False).astype("float32")

    print("  FAISS add ...")
    index = faiss.read_index(str(IDX / "faiss_ip.index"))
    base_n = index.ntotal
    index.add(embeds)
    faiss.write_index(index, str(IDX / "faiss_ip.index"))

    print("  chunk_ids.json append ...")
    ids = json.loads((IDX / "chunk_ids.json").read_text(encoding="utf-8"))
    ids.extend(c["chunk_id"] for c in chunks)
    (IDX / "chunk_ids.json").write_text(json.dumps(ids, ensure_ascii=False), encoding="utf-8")
    assert len(ids) == index.ntotal, f"행 정렬 불일치: ids={len(ids)} faiss={index.ntotal}"

    print("  meta.jsonl / rag_chunks.jsonl append ...")
    with (IDX / "meta.jsonl").open("a", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps(meta_record(c), ensure_ascii=False) + "\n")
    with (CORPUS / "rag_chunks.jsonl").open("a", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps(chunk_record(c), ensure_ascii=False) + "\n")

    print("  statute_article_index.json 병합(신규 전문을 앞에 prepend) ...")
    art_idx = json.loads(art_idx_path.read_text(encoding="utf-8"))
    for c in chunks:
        for name in [c["law_name"], *c["_aliases"]]:
            key = f"{name}#{c['article_no']}" + (f"-{c['article_sub']}" if c["article_sub"] else "")
            lst = art_idx.get(key, [])
            if c["chunk_id"] not in lst:
                art_idx[key] = [c["chunk_id"], *lst]
    art_idx_path.write_text(json.dumps(art_idx, ensure_ascii=False), encoding="utf-8")

    print(f"  완료: +{len(chunks)}청크 (faiss {base_n} → {index.ntotal})")


def finish_index(chunks: List[Dict]) -> None:
    """commit 으로 추가한 청크를 BM25/메타까지 일관 반영.

    commit 단계는 FAISS(dense)에만 add 했다. 용어 질의("할부거래"/"자본시장")가 BM25로도
    매칭되도록, 신규 임베딩을 embeddings.f32.npy 에 append 한 뒤 build_index.py 를 돌려
    FAISS+BM25+meta 를 rag_chunks/chunk_ids 기준으로 일관 재구축한다(전부 additive 결과).
    """
    import numpy as np
    from sentence_transformers import SentenceTransformer
    import torch

    ids = json.loads((IDX / "chunk_ids.json").read_text(encoding="utf-8"))
    new_ids = [c["chunk_id"] for c in chunks]
    if ids[-len(new_ids):] != new_ids:
        raise SystemExit("chunk_ids 끝부분이 신규 청크와 불일치 — commit 상태를 먼저 확인하세요.")

    npy = IDX / "embeddings.f32.npy"
    emb = np.load(npy)
    if emb.shape[0] == len(ids):
        print(f"  embeddings.npy 이미 최신({emb.shape[0]}). 임베딩 append 생략.")
    elif emb.shape[0] == len(ids) - len(new_ids):
        print(f"  bge-m3 재임베딩 {len(new_ids)}건 → embeddings.npy append ...")
        model = SentenceTransformer("BAAI/bge-m3", device="cuda" if torch.cuda.is_available() else "cpu")
        model.max_seq_length = 512
        add = model.encode([c["embed_text"] for c in chunks], normalize_embeddings=True,
                           convert_to_numpy=True, batch_size=32, show_progress_bar=False).astype("float32")
        emb = np.vstack([emb, add])
        np.save(npy, emb)
        print(f"  embeddings.npy: {emb.shape}")
    else:
        raise SystemExit(f"embeddings.npy 행수 예상 밖: {emb.shape[0]} vs ids {len(ids)}")

    print("  build_index.py 실행(FAISS+BM25+meta 일관 재구축) ...")
    sys.path.insert(0, str(CORPUS))
    import build_index  # type: ignore
    build_index.main()
    print("  finish_index 완료")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--commit", action="store_true", help="FAISS(dense)에 신규 청크 add(미지정시 dry-run)")
    ap.add_argument("--finish-index", action="store_true", help="commit 후 BM25/meta까지 일관 재구축")
    args = ap.parse_args()
    print("조문 파싱 ...")
    chunks = build_chunks()
    total = len(chunks)
    print(f"\n총 {total}개 신규 statute 청크")
    if not chunks:
        print("추가할 청크가 없습니다.")
        return
    if args.finish_index:
        finish_index(chunks)
        return
    if not args.commit:
        print("[dry-run] 쓰기 없음. 실제 적용은 --commit")
        return
    commit(chunks)


if __name__ == "__main__":
    main()
