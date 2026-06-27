"""BM25 인덱스를 빌드해 디스크에 저장한다.
  - 법령 코퍼스 (legal_documents.jsonl)
  - 피해 사례집 (casebook_cases.jsonl)

사용법:  python -m scripts.build_index
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import casebook, config, rag  # noqa: E402


def _build_legal() -> None:
    print(f"[법령] 코퍼스: {config.LEGAL_CORPUS_PATH}")
    if not config.LEGAL_CORPUS_PATH.exists():
        raise SystemExit(f"코퍼스 파일을 찾을 수 없습니다: {config.LEGAL_CORPUS_PATH}")
    t0 = time.time()
    idx = rag.build_index()
    print(f"[법령] {idx.n}건 인덱싱 ({time.time()-t0:.1f}s), 어휘 {len(idx.df)}개")
    path = rag.save_index(idx)
    print(f"[법령] 저장: {path}  ({path.stat().st_size/1e6:.1f} MB)")
    for q in ["전자상거래 청약철회", "사기 기망 손해배상"]:
        hits = idx.search(q, top_k=2)
        print(f"  [Q] {q}: " + " | ".join(h["title"] for h in hits))


def _build_casebook() -> None:
    print(f"\n[사례집] 코퍼스: {config.CASEBOOK_PATH}")
    if not config.CASEBOOK_PATH.exists():
        raise SystemExit(f"사례집 파일을 찾을 수 없습니다: {config.CASEBOOK_PATH}")
    t0 = time.time()
    idx = casebook.build_index()
    print(f"[사례집] {idx.n}건 인덱싱 ({time.time()-t0:.1f}s), 어휘 {len(idx.df)}개")
    path = casebook.save_index(idx)
    print(f"[사례집] 저장: {path}  ({path.stat().st_size/1e6:.1f} MB)")
    for q in ["전화금융사기 계좌이체 반환", "인터넷 쇼핑몰 미배송 환급", "중고거래 사기"]:
        hits = idx.search(q, top_k=3)
        print(f"  [Q] {q}")
        for h in hits:
            print(f"     - ({h['score']}) {h['case_title']}")


def main() -> None:
    _build_legal()
    _build_casebook()


if __name__ == "__main__":
    main()
