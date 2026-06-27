# Coding Agent용 /goal

아래 내용을 Codex, Claude Code 또는 유사한 코딩 에이전트의 `/goal`로 사용한다.

```text
/goal SOS 소액사기 피해자 multi-agent 챗봇을 개선하라.

먼저 AGENTS.md, team_sos/docs/agent_architecture.md, team_sos/docs/auto_test_loop.md를 읽고 그 기준을 따른다.
현재 구현은 고정 workflow가 아니라 Supervisor Agent가 다음 action을 판단하는 agent system이어야 한다.
rule-based 키워드 라우팅, hard-coded 기관 보정, supervisor를 우회하는 stage 전이를 추가하지 않는다.

작업 디렉터리는 team_sos/이다.
수정 후 반드시 아래 명령을 순서대로 실행한다.

python -m compileall -q app eval scripts
python -m eval.harness
python -m eval.judge
python -m eval.report
python -m eval.db_random_eval --seed 20260606 --n 10

eval/scores.json의 summary.all_pass가 true이고 10개 케이스가 모두 통과하며 치명 오류가 0개가 될 때까지 수정과 재테스트를 반복한다.
agent 구조, prompt, triage, routing, guide, orchestrator를 수정했다면 DB/casebook_cases.jsonl 랜덤 샘플 10개도 모두 통과해야 한다.
DB 랜덤 평가에서 실패 후 수정했다면 이전 결과를 --exclude하고 다른 10개 샘플로 재검증한다.
agent 구조/prompt 변경의 최종 완료 전에는 이전 DB 결과를 --exclude한 추가 10개 샘플도 모두 통과시킨다.
외부 LLM/API 장애, 자격증명 누락, 데이터 손상, 같은 실패 원인 3회 반복 외에는 중간 실패 상태로 종료하지 않는다.
최종 보고에는 수정 파일, 실행한 테스트 명령, eval/evaluation_results.md 및 db_random_report*.md 요약, 남은 리스크를 포함한다.
```

## 사용 순서

1. 이 파일의 `/goal` 내용을 코딩 에이전트에 입력한다.
2. 에이전트가 `AGENTS.md`와 `team_sos/docs/agent_architecture.md`를 읽는지 확인한다.
3. 테스트가 `team_sos/eval` 자동 평가로 실행되는지 확인한다.
4. 실패 시 같은 루프를 반복하는지 확인한다.
5. 고정 회귀 평가, DB 랜덤 평가, 이전 DB 결과를 제외한 추가 DB 랜덤 평가의 최종 `summary.all_pass`가 모두 `true`인지 확인한다.
