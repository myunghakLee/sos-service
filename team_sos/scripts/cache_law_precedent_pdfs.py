"""Download law.go.kr precedent PDFs referenced by the unified corpus."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config, law_precedent_pdf  # noqa: E402


def _write_manifest(out, rec: dict) -> None:
    out.write(json.dumps(rec, ensure_ascii=False) + "\n")
    out.flush()


def _process_round(seqs: list[str], *, manifest: Path, force: bool, sleep: float, label: str) -> list[str]:
    ok = 0
    cached = 0
    failed: list[str] = []
    total = len(seqs)

    with manifest.open("a", encoding="utf-8") as out:
        for idx, seq in enumerate(seqs, 1):
            path = law_precedent_pdf.cache_path_for_prec_seq(seq)
            if path.is_file() and not force:
                rec = {
                    "round": label,
                    "precSeq": seq,
                    "status": "cached",
                    "path": str(path),
                    "bytes": path.stat().st_size,
                }
                cached += 1
                _write_manifest(out, rec)
                print(f"[{label} {idx}/{total}] {rec}")
                continue

            try:
                path = law_precedent_pdf.ensure_cached(seq, force=force)
                rec = {
                    "round": label,
                    "precSeq": seq,
                    "status": "ok",
                    "path": str(path),
                    "bytes": path.stat().st_size,
                }
                ok += 1
            except Exception as exc:  # noqa: BLE001 - batch downloader must keep going.
                rec = {
                    "round": label,
                    "precSeq": seq,
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                }
                failed.append(seq)
            _write_manifest(out, rec)
            print(f"[{label} {idx}/{total}] {rec}")
            if sleep > 0:
                time.sleep(sleep)

    print(f"round={label} ok={ok} cached={cached} failed={len(failed)} manifest={manifest}")
    return failed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0, help="0이면 전체 다운로드")
    parser.add_argument("--force", action="store_true", help="이미 캐시된 PDF도 다시 다운로드")
    parser.add_argument("--sleep", type=float, default=0.2, help="요청 사이 대기 시간")
    parser.add_argument("--retry-errors", type=int, default=0, help="전체 완료 후 실패 항목 재시도 횟수")
    parser.add_argument("--retry-sleep", type=float, default=None, help="재시도 요청 사이 대기 시간")
    parser.add_argument("--dry-run", action="store_true", help="대상 개수만 출력")
    parser.add_argument(
        "--manifest",
        default=str(config.LAW_PDF_CACHE_DIR / "manifest.jsonl"),
        help="다운로드 결과 manifest 경로",
    )
    args = parser.parse_args()

    seqs = list(law_precedent_pdf.iter_prec_seqs(law_precedent_pdf.iter_prec_urls_from_unified_meta()))
    if args.limit > 0:
        seqs = seqs[: args.limit]

    print(f"targets={len(seqs)} cache_dir={config.LAW_PDF_CACHE_DIR}")
    if args.dry_run:
        return 0

    manifest = Path(args.manifest)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    failed = _process_round(seqs, manifest=manifest, force=args.force, sleep=args.sleep, label="initial")
    retry_sleep = args.sleep if args.retry_sleep is None else args.retry_sleep
    for attempt in range(1, args.retry_errors + 1):
        if not failed:
            break
        print(f"retry={attempt} targets={len(failed)}")
        failed = _process_round(
            failed,
            manifest=manifest,
            force=True,
            sleep=retry_sleep,
            label=f"retry-{attempt}",
        )

    print(f"done remaining_failed={len(failed)} manifest={manifest}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
