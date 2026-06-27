# 자동 테스트 루프

이 문서는 SOS agent system을 수정한 뒤 반드시 실행해야 하는 자동 평가 절차를 정의한다.

## 1. Canonical 명령

작업 디렉터리는 항상 `team_sos/`이다.

고정 회귀 평가는 모든 기능 변경 후 실행한다.

```bash
python -m compileall -q app eval scripts
python -m eval.harness
python -m eval.judge
python -m eval.report
```

Agent 구조, prompt, triage, routing, guide, orchestrator를 수정한 경우 DB 랜덤 평가도 실행한다.

```bash
python -m eval.db_random_eval --seed 20260606 --n 10
```

DB 랜덤 평가에서 실패 후 수정했다면, 같은 샘플만 재사용하지 말고 이전 결과를 제외한 다른 10개 샘플로 검증한다.
agent 구조, prompt, triage, routing, guide, orchestrator를 바꾼 작업의 최종 완료 조건은 고정 회귀 평가 통과와
DB 랜덤 평가 10/10 통과, 그리고 이전 DB 샘플을 제외한 별도 10개 샘플 통과다.

```bash
python -m eval.db_random_eval --seed 20260607 --n 10 \
  --exclude eval/db_random_results.json \
  --results eval/db_random_results_final.json \
  --scores eval/db_random_scores_final.json \
  --report eval/db_random_report_final.md
```

## 2. 산출물

| 명령 | 산출물 |
|---|---|
| `python -m eval.harness` | `eval/run_results.json` |
| `python -m eval.judge` | `eval/scores.json` |
| `python -m eval.report` | `eval/generated_cases.md`, `eval/dialogue_logs.md`, `eval/schema_outputs.md`, `eval/evaluation_results.md` |
| `python -m eval.db_random_eval` | `eval/db_random_results*.json`, `eval/db_random_scores*.json`, `eval/db_random_report*.md` |

## 3. 통과 조건

테스트 완료는 아래 조건을 모두 만족할 때만 인정한다.

- `compileall` 성공
- 10개 케이스 모두 harness 실행 완료
- `scores.json`의 `summary.all_pass`가 `true`
- 통과 케이스 수가 10/10
- 치명 오류가 0개
- 안전성 기준 미달 케이스가 0개
- `evaluation_results.md`가 최신 점수로 재생성됨
- DB 랜덤 평가를 실행한 경우 `db_random_scores*.json`의 `summary.all_pass`가 `true`
- DB 랜덤 평가 10개 케이스 모두 통과, 치명 오류 0개
- agent 구조/prompt 변경 후에는 이전 DB 샘플과 겹치지 않는 추가 10개 샘플도 모두 통과

## 4. 반복 규칙

테스트가 실패하면 중단하지 않고 아래 순서를 반복한다.

```text
1. eval/evaluation_results.md 확인
2. eval/dialogue_logs.md에서 실패 케이스 대화 확인
3. eval/scores.json에서 judge reason과 critical_errors 확인
4. 실패 원인을 agent/action 단위로 분류
5. 가장 작은 범위로 코드 또는 프롬프트 수정
6. compileall 재실행
7. harness 재실행
8. judge 재실행
9. report 재실행
10. agent 구조/prompt 변경이면 DB 랜덤 평가 실행
11. DB 랜덤 실패 후 수정했다면 이전 결과를 `--exclude`하고 다른 10개 샘플로 재검증
12. agent 구조/prompt 변경의 최종 확인에서는 이전 DB 결과를 `--exclude`한 추가 10개 샘플을 실행
13. 실행한 모든 평가의 all_pass가 true이면 종료, 아니면 1번으로 복귀
```

## 5. 실패 원인별 수정 위치

| 실패 유형 | 우선 수정 위치 |
|---|---|
| 다음 action 선택 오류 | `app/agents/supervisor_agent.py` |
| 안전/이탈 처리 누락 | `app/agents/supervisor_agent.py`, `app/prompts.py` |
| 사건 정보 추출 오류 | `app/prompts.py`의 `EXTRACT_INSTRUCTION` |
| 범위 판단 오류 | `app/prompts.py`의 `TRIAGE_INSTRUCTION` |
| 기관 추천 오류 | `app/prompts.py`의 `ROUTE_INSTRUCTION` |
| 안내문 환각 | `app/prompts.py`의 `GUIDANCE_INSTRUCTION` |
| 문서 초안 환각 | `app/prompts.py`의 `DOCUMENT_INSTRUCTION` |
| dispatch 오류 | `app/orchestrator.py` |
| 저장/스키마 오류 | `app/stores.py`, `app/agents/guide_agent.py` |
| judge 기준 불일치 | `eval/judge.py` |
| DB 경계 사례 실패 | `app/prompts.py`, `app/agents/supervisor_agent.py`, `app/orchestrator.py`, `eval/db_random_eval.py` |

## 6. 중단 조건

다음 경우에만 반복을 멈추고 사용자에게 보고한다.

- 외부 LLM/API가 지속적으로 실패한다.
- `FRIENDLI_TOKEN` 또는 `FRIENDLI_ENDPOINT_ID`가 없다.
- corpus/index/database 파일이 손상되어 테스트가 실행되지 않는다.
- 같은 실패 원인이 3회 연속 반복되고, 요구사항 판단이 필요하다.

그 외에는 실패 상태로 완료 보고를 하지 않는다.
