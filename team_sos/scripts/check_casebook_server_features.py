"""Server-side smoke test for casebook presentation and downloads.

Runs 10 synthetic prompts and 10 random prompts sampled from DB/casebook_cases.jsonl
against the live FastAPI server. The test verifies:
- chat response reaches a final stage without SSE error;
- similar case presentation is visible in response text or artifact;
- a similar_cases artifact is emitted;
- artifact contains per-case Markdown download links;
- each sampled download link returns Markdown content.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent


SYNTHETIC_TEMPLATES = [
    "작년에 등록한 {gym}이 폐업했는데도 {amount}원이 계속 자동결제되고 있었어. 이거 사기인지, 어디에 신고하고 유사 사례 파일도 받을 수 있는지 알려줘.",
    "{market}에서 {item}을 산다고 {amount}원을 계좌이체했는데 판매자가 물건을 안 보내고 연락이 끊겼어. 신고 방법과 유사 사례 파일을 보여줘.",
    "검찰이라고 전화가 와서 안전계좌라며 {amount}원을 이체했어. 방금 사기 같다는 생각이 들었는데 지금 해야 할 일과 유사 사례가 필요해.",
    "{shop}에서 특가 항공권을 샀는데 취소하려니까 위약금이 너무 크다고 해. 환불 가능성과 유사 사례 다운로드 파일을 알려줘.",
    "{clinic}에서 시술을 받았는데 결과가 광고와 다르고 피부 손상이 생겼어. 이게 사기인지, 어디에 문의할지, 비슷한 사례 파일을 줘.",
    "보험사가 예전에 받은 약 처방을 고지하지 않았다고 보험금을 거절했어. 신고 가능한지와 비슷한 분쟁 사례 파일을 보고 싶어.",
    "예전에 쓰던 전화번호로 채권추심 문자가 다른 사람에게 갔다고 해. 개인정보 문제인지, 어디에 신청하고 유사 사례를 받을 수 있는지 알려줘.",
    "{service} 이용권을 장기 계약했는데 중도해지를 거부하고 계속 결제 중이야. 환급 절차와 비슷한 사례 파일을 보여줘.",
    "온라인 강의 결제 후 바로 취소했는데 환불 불가 약관이라며 거부해. 신고나 조정 가능성과 유사 사례 다운로드가 필요해.",
    "{mall}에서 정품이라고 산 가방이 가품 같고 판매자가 답이 없어. 카드 결제 취소와 신고, 유사 사례 파일을 알려줘.",
    "이사 업체가 계약 당일 오지 않아서 추가 비용이 생겼어. 사기인지 소비자분쟁인지, 유사 사례 파일과 함께 알려줘.",
    "병원 수술 후 부작용이 생겼는데 설명을 제대로 못 들은 것 같아. 신고 가능 기관과 유사 사례 다운로드 파일을 알려줘.",
]


def _post_json(base_url: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        base_url + path,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download(base_url: str, path: str) -> dict[str, Any]:
    req = urllib.request.Request(base_url + path, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return {
                "ok": resp.status == 200,
                "status": resp.status,
                "content_type": resp.headers.get("content-type", ""),
                "content_disposition": resp.headers.get("content-disposition", ""),
                "body_len": len(body),
                "body_head": body[:240],
            }
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": exc.code, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": None, "error": f"{type(exc).__name__}: {exc}"}


def _chat(base_url: str, message: str) -> dict[str, Any]:
    case_id = _post_json(base_url, "/api/session", {})["case_id"]
    data = json.dumps({"case_id": case_id, "message": message}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        base_url + "/api/chat",
        data=data,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    text_parts: list[str] = []
    statuses: list[str] = []
    artifacts: list[dict[str, Any]] = []
    errors: list[str] = []
    stage = None
    with urllib.request.urlopen(req, timeout=120) as resp:
        for raw in resp:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if not payload:
                continue
            event = json.loads(payload)
            kind = event.get("type")
            if kind == "token":
                text_parts.append(event.get("text", ""))
            elif kind == "status":
                statuses.append(event.get("message", ""))
            elif kind == "artifact":
                artifacts.append(event)
            elif kind == "done":
                stage = event.get("stage")
            elif kind == "error":
                errors.append(event.get("message", ""))
    return {
        "case_id": case_id,
        "stage": stage,
        "text": "".join(text_parts),
        "statuses": statuses,
        "artifacts": artifacts,
        "errors": errors,
    }


def _synthetic_prompts(seed: int, n: int) -> list[dict[str, str]]:
    rng = random.Random(seed)
    templates = rng.sample(SYNTHETIC_TEMPLATES, n)
    prompts = []
    for idx, template in enumerate(templates, 1):
        values = {
            "gym": rng.choice(["헬스장", "PT센터", "필라테스 센터"]),
            "amount": rng.choice(["7만", "12만", "35만", "210만"]),
            "market": rng.choice(["중고나라", "번개장터", "당근"]),
            "item": rng.choice(["노트북", "휴대폰", "콘서트 티켓", "게임 아이템"]),
            "shop": rng.choice(["여행사", "항공권 사이트", "숙박 예약 사이트"]),
            "clinic": rng.choice(["피부과", "미용실", "성형외과"]),
            "service": rng.choice(["헬스장", "온라인 강의", "상조 서비스", "인터넷 콘텐츠"]),
            "mall": rng.choice(["SNS 쇼핑몰", "해외 쇼핑몰", "오픈마켓"]),
        }
        prompts.append({"id": f"S{idx:02d}", "source": "synthetic", "message": template.format(**values)})
    return prompts


def _clip(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[:limit].rstrip() + "..."


def _db_prompts(seed: int, n: int, db_path: Path) -> list[dict[str, str]]:
    rng = random.Random(seed)
    rows = []
    with db_path.open("r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("case_title") and (rec.get("facts") or rec.get("text")):
                rows.append(rec)
    sample = rng.sample(rows, n)
    prompts = []
    for idx, rec in enumerate(sample, 1):
        facts = _clip(rec.get("facts") or rec.get("text") or "", 1100)
        issue = _clip(rec.get("issue") or "", 650)
        result = _clip(rec.get("result") or "", 650)
        message = (
            f"{rec.get('case_title')} 문제로 도움 받고 싶어요. 제 사건으로 봐 주세요.\n\n"
            f"[제가 겪은 일]\n{facts}\n\n"
            f"[서로의 주장과 쟁점]\n{issue}\n\n"
            f"[비슷한 조정 결과]\n{result}\n\n"
            "지금 문의할 기관, 해야 할 일, 준비할 증거, 유사 사례 소개와 다운로드 파일을 알려주세요."
        )
        prompts.append(
            {
                "id": f"D{idx:02d}",
                "source": "db_sample",
                "db_id": rec.get("id", ""),
                "title": rec.get("case_title", ""),
                "message": message,
            }
        )
    return prompts


def _download_links(artifact_content: str) -> list[str]:
    return re.findall(r"\]\((/api/casebook-files/[^)\s]+/download\.md)\)", artifact_content or "")


def _check_case(base_url: str, case: dict[str, str]) -> dict[str, Any]:
    started = time.time()
    chat = _chat(base_url, case["message"])
    text = chat["text"]
    similar_artifacts = [a for a in chat["artifacts"] if a.get("kind") == "similar_cases"]
    artifact_content = "\n\n".join(a.get("content", "") for a in similar_artifacts)
    links = _download_links(artifact_content)
    downloads = [_download(base_url, link) for link in links[:5]]
    checks = {
        "no_sse_error": not chat["errors"],
        "final_stage": chat["stage"] in {"guide", "completed", "out_of_scope"},
        "has_similar_presentation": ("유사 사례" in text) or ("유사 사례" in artifact_content),
        "has_similar_artifact": bool(similar_artifacts),
        "has_download_links": bool(links),
        "downloads_ok": bool(downloads)
        and all(
            d.get("ok")
            and "markdown" in d.get("content_type", "")
            and "attachment" in d.get("content_disposition", "")
            and d.get("body_len", 0) > 200
            and "사례 ID" in d.get("body_head", "") + d.get("body_head", "")
            for d in downloads
        ),
    }
    return {
        **case,
        "case_id": chat["case_id"],
        "stage": chat["stage"],
        "elapsed_sec": round(time.time() - started, 2),
        "checks": checks,
        "ok": all(checks.values()),
        "download_links": links[:5],
        "downloads": downloads,
        "artifact_count": len(chat["artifacts"]),
        "similar_artifact_count": len(similar_artifacts),
        "text_excerpt": _clip(text, 900),
        "errors": chat["errors"],
    }


def _write_report(path: Path, payload: dict[str, Any]) -> None:
    lines = [
        "# Casebook Server Feature Test",
        "",
        f"- base_url: `{payload['base_url']}`",
        f"- synthetic_seed: `{payload['synthetic_seed']}`",
        f"- db_seed: `{payload['db_seed']}`",
        f"- total: {payload['summary']['passed']}/{payload['summary']['total']} passed",
        "",
        "## Results",
        "",
    ]
    for item in payload["results"]:
        status = "PASS" if item["ok"] else "FAIL"
        lines.extend(
            [
                f"### {item['id']} {status}",
                "",
                f"- source: {item['source']}",
                f"- stage: {item['stage']}",
                f"- case_id: `{item['case_id']}`",
                f"- artifact_count: {item['artifact_count']} / similar: {item['similar_artifact_count']}",
                f"- download_links: {len(item['download_links'])}",
                f"- checks: `{json.dumps(item['checks'], ensure_ascii=False)}`",
                "",
            ]
        )
        if not item["ok"]:
            lines.extend(["```", item["text_excerpt"], "```", ""])
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:10002")
    parser.add_argument("--synthetic-seed", type=int, default=2026060801)
    parser.add_argument("--db-seed", type=int, default=2026060802)
    parser.add_argument("--n", type=int, default=10)
    parser.add_argument("--db-path", type=Path, default=REPO_ROOT / "DB" / "casebook_cases.jsonl")
    parser.add_argument("--out", type=Path, default=ROOT / "eval" / "casebook_server_feature_results.json")
    parser.add_argument("--report", type=Path, default=ROOT / "eval" / "casebook_server_feature_report.md")
    args = parser.parse_args()

    cases = _synthetic_prompts(args.synthetic_seed, args.n) + _db_prompts(args.db_seed, args.n, args.db_path)
    results = []
    for idx, case in enumerate(cases, 1):
        print(f"[{idx:02d}/{len(cases)}] {case['id']} {case['source']} ...", flush=True)
        try:
            result = _check_case(args.base_url, case)
        except Exception as exc:  # noqa: BLE001
            result = {**case, "ok": False, "error": f"{type(exc).__name__}: {exc}", "checks": {}}
        print(f"   {'PASS' if result.get('ok') else 'FAIL'} stage={result.get('stage')} links={len(result.get('download_links', []))}", flush=True)
        results.append(result)

    summary = {
        "total": len(results),
        "passed": sum(1 for r in results if r.get("ok")),
        "failed": sum(1 for r in results if not r.get("ok")),
        "all_pass": all(r.get("ok") for r in results),
    }
    payload = {
        "base_url": args.base_url,
        "synthetic_seed": args.synthetic_seed,
        "db_seed": args.db_seed,
        "summary": summary,
        "results": results,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_report(args.report, payload)
    print(f"\nsummary={summary}")
    print(f"results={args.out}")
    print(f"report={args.report}")
    return 0 if summary["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
