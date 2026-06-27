# Evaluation Artifacts

이 디렉터리는 자동 평가 코드와 실행 산출물을 함께 보관한다.

## Canonical 평가

- 고정 회귀 평가: `python -m eval.harness`, `python -m eval.judge`, `python -m eval.report`
- 고정 회귀 보고서: `evaluation_results.md` (`eval.report` 실행 시 최신 `scores.json` 기준으로 재생성)
- DB 랜덤 평가: `python -m eval.db_random_eval --seed <seed> --n 10`

## 검색(retrieval) 단독 평가

end-to-end LLM 채점과 별개로 검색 단계만 회귀 측정한다. 통합 코퍼스의 QA 평가셋
(`qa_eval_set_v2.jsonl`, 1,120문항)의 grounding 적중률(hit-rate@k)을 본다.

- 실행: `python -m eval.retrieval_eval --n 120 --seed 20260606 --k 5` (전체는 `--all`)
- 산출물: `retrieval_eval_results.json`, `retrieval_eval_report.md`
- 용도: 교차연결/다양성/폴백 등 RAG 변경의 검색 영향만 분리 확인. 매칭이 휴리스틱이므로
  절대값보다 동일 매처 기준 변경 전후 비교로 해석한다.

## DB 랜덤 보고서 해석

`db_random_report_retry*.md`와 `db_random_smoke_report*.md`는 prompt/agent 개선 과정에서 남은 실행 기록이다.
파일명에 `retry`가 있더라도 최종 통과 결과라는 뜻은 아니다. 각 보고서 상단의 `all_pass` 값을 확인한다.

agent 구조, prompt, triage, routing, guide, orchestrator 변경의 완료 기준은 다음 세 가지를 모두 만족하는 것이다.

- 고정 회귀 평가 `summary.all_pass == true`
- DB 랜덤 10개 평가 `summary.all_pass == true`
- 이전 DB 결과를 `--exclude`한 추가 DB 랜덤 10개 평가 `summary.all_pass == true`
