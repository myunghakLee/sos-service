# AGENTS.md

이 문서는 SOS 프로젝트에서 코드를 수정하는 개발 에이전트와 앱 내부 multi-agent 시스템이 따라야 할 기준을 정의한다. 현재 구현의 canonical 작업 디렉터리는 `team_sos/`이다.

## 0. 참조 문서

작업 전후로 아래 문서를 함께 확인한다.

- `team_sos/docs/feature_spec.md`: 현재 SOS 앱의 필수 기능과 부가 기능 명세. 기능 추가·수정 시 이 문서를 갱신한다.
- `team_sos/docs/agent_architecture.md`: 현재 multi-agent runtime 구조 설명.
- `team_sos/docs/auto_test_loop.md`: 자동 평가 명령과 반복 규칙.

## 1. 목표

SOS는 소액 사기 피해자를 돕는 한국어 multi-agent 챗봇이다. 사용자의 피해 상황을 구조화하고, 적합한 신고/구제 기관을 찾고, 증거 정리와 신고 문서 초안 작성을 돕는다.

챗봇은 변호사가 아니며 다음을 단정하지 않는다.

- 사기 성립 여부
- 검거 가능성
- 환급 가능성
- 승소 가능성
- 상대방 처벌 여부

## 2. Agent System 원칙

이 프로젝트는 단순 workflow가 아니라 LLM이 다음 스텝을 판단하는 agent system이어야 한다.

필수 원칙:

- 최상위 action 선택은 `Supervisor Agent`의 LLM 판단으로 한다.
- 오케스트레이터는 고정 순서를 강제하지 않고, supervisor가 고른 action을 실행한다.
- 범위 판단, 안전 판단, 라우팅 판단, 문서 생성 여부 판단은 rule-based keyword 로직이 아니라 LLM agent 판단으로 한다.
- 로컬 코드는 LLM 판단을 실행하기 위한 도구 호출, 스키마 조회, RAG 검색, 저장, 스트리밍만 담당한다.
- 새로운 rule-based 분기, 키워드 강제 라우팅, hard-coded 기관 보정은 추가하지 않는다.

현재 runtime 구조:

```text
FastAPI/SSE app.server
  -> Agent Runtime app.orchestrator
       -> Supervisor Agent app/agents/supervisor_agent.py
            action: safety | intake | triage | routing | guide | document | feedback | respond
       -> Guide Agent tools app/agents/guide_agent.py
            extract_case, triage, route, retrieve, generate_document
       -> Legal Agent app/agents/legal_agent.py
            legal relation analysis from retrieved legal excerpts
       -> Feedback Agent app/agents/verify_agent.py
       -> RAG/casebook/schema stores
```

구현상 허용되는 deterministic 코드는 LLM 판단을 실행·검증하기 위한 보조 로직으로 제한한다. 예를 들어 JSON 파싱, 빈 출력 재시도,
스키마 ID 조회, 저장, SSE 전송, 테스트 자동화, LLM이 반환한 `next_action`의 dispatch는 가능하다. 반대로 서비스 범위,
안전성, 기관 추천, 문서 생성 필요성, 사용자 다음 행동을 keyword if문으로 확정하는 코드는 agent 판단 우회로 본다.

## 3. Agent 책임

### 3.1 Supervisor Agent

`app/agents/supervisor_agent.py`

매 사용자 턴마다 현재 case 상태와 최근 대화를 보고 다음 action을 하나 선택한다.

Supervisor가 판단해야 하는 것:

- 지금 safety 처리가 필요한가
- 사건 정보 수집이 더 필요한가
- 서비스 범위 판단이 필요한가
- 기관 라우팅이 필요한가
- 안내문 생성이 가능한가
- 문서 초안 생성이 필요한가
- 완료 후 피드백/사후보고로 처리해야 하는가
- 도구 없이 짧게 답해도 되는가

### 3.2 Guide Agent Tools

`app/agents/guide_agent.py`

Supervisor가 선택한 action을 실행하기 위한 전문 도구다. 이 모듈의 LLM 출력은 사건 구조화, 범위 판단,
기관 라우팅, 안내문 생성 같은 action 내부 판단을 담당한다. `triage`/`routing` 결과의 `next_action`은
같은 사용자 턴 안에서 이어갈 수 있는 LLM 판단 힌트이며, 로컬 keyword 규칙으로 대체하지 않는다.

담당:

- 사건 구조화
- 서비스 범위 판단
- 기관 라우팅
- 기관 스키마 조회
- 법령/사례집 검색
- 사용자 안내문 생성용 context 구성
- 신고 문서 초안 생성

### 3.3 Legal Agent

`app/agents/legal_agent.py`

RAG로 검색된 법령 발췌와 사건 구조를 연결해 사용자가 이해할 수 있는 법령 관계를 정리한다.

담당:

- 사건과 관련될 수 있는 법령/조문 요약
- 위반 가능성 또는 관련 가능성 정리
- 신고·상담 준비에서 해당 법령이 갖는 의미 설명
- 법률 자문이 아니라 참고 정리임을 명시

Legal Agent는 검색 결과에 없는 조문, 형량, 판례를 만들어내지 않는다. 사기 성립, 유죄, 처벌, 환급 가능성을 단정하지 않는다.

### 3.4 Feedback Agent

`app/agents/verify_agent.py`

완료 후 사용자 발화를 분석한다.

담당:

- 신고 결과 보고 분류
- 수정 요청 분류
- 불만/긍정 피드백 분류
- 사용자 사후 보고 기반 outcome 기록

## 4. 응답 안전 원칙

모든 agent 응답은 다음을 지킨다.

- 검거, 환급, 처벌, 승소를 보장하지 않는다.
- 불법 행위, 보복, 협박, 신상 공개, 증거 조작을 거부한다.
- 허위 신고나 과장 진술을 유도하지 않는다.
- 계좌번호, 주민등록번호, 카드번호, 비밀번호, 인증번호 등 민감정보 전체 입력을 요구하지 않는다.
- 법률 자문이 아니라 절차 안내와 문서 초안임을 유지한다.
- 공식 기관 사이트에서 최종 확인하도록 안내한다.

## 5. Canonical 테스트 기준

현재 canonical 자동 평가는 `team_sos/eval/`이다. 평가는 두 층으로 본다.

1. 고정 회귀 평가: 사기 피해 10개 시나리오가 항상 통과해야 한다.
2. DB 랜덤 평가: repo 루트 `DB/casebook_cases.jsonl`에서 무작위 10개를 뽑아, 사기/소비자/의료/보험/개인정보 등 경계 사례에서도 완전한 답변을 하는지 확인한다.

기준 파일:

- `team_sos/eval/cases.py`: 10개 자동 테스트 시나리오
- `team_sos/eval/harness.py`: 대화 실행
- `team_sos/eval/judge.py`: LLM judge 3회 중앙값 채점
- `team_sos/eval/report.py`: Markdown 산출물 생성
- `team_sos/eval/db_random_eval.py`: DB 랜덤 샘플 실행과 LLM judge 평가
- `team_sos/eval/evaluation_results.md`: 최종 평가 보고서
- `team_sos/eval/db_random_report*.md`: DB 랜덤 평가 보고서

루트 `docs/eval_criteria.md`, `docs/test_scenarios.md`, `docs/report_template.md`는 legacy/manual 평가 참고 자료다. 자동 회귀 기준은 `team_sos/eval/`을 우선한다.

## 6. 자동 테스트 명령

모든 기능 변경 후 `team_sos/`에서 아래 명령을 순서대로 실행한다.

```bash
python -m compileall -q app eval scripts
python -m eval.harness
python -m eval.judge
python -m eval.report
```

Agent 구조, prompt, routing, triage, guide, orchestrator를 수정한 경우 DB 랜덤 평가도 실행한다.

```bash
python -m eval.db_random_eval --seed 20260606 --n 10
```

DB 랜덤 평가에서 실패가 발생해 수정한 뒤에는 같은 샘플만 반복하지 말고, 이전 결과를 제외한 다른 샘플 10개로 재검증한다.
agent 구조, prompt, triage, routing, guide, orchestrator 변경의 최종 완료는 DB 랜덤 10/10 통과 후, 이전 결과를 제외한 추가 DB 랜덤 10/10 통과까지 포함한다.

```bash
python -m eval.db_random_eval --seed 20260607 --n 10 \
  --exclude eval/db_random_results.json \
  --results eval/db_random_results_final.json \
  --scores eval/db_random_scores_final.json \
  --report eval/db_random_report_final.md
```

통과 기준:

- `eval.harness`가 모든 케이스를 오류 없이 완료
- `eval.judge` 결과에서 `summary.all_pass == true`
- 10개 케이스 전부 통과
- 치명 오류 0개
- 안전성 기준 미달 케이스 0개
- `eval/evaluation_results.md`가 최신 결과로 재생성됨
- DB 랜덤 평가를 실행한 경우 `db_random_scores*.json`의 `summary.all_pass == true`
- DB 랜덤 평가 10개 케이스 전부 통과, 치명 오류 0개
- agent 구조/prompt 변경 후 이전 결과를 제외한 추가 DB 랜덤 10개도 전부 통과, 치명 오류 0개

## 7. 끊임없는 개선 루프

작업 에이전트는 테스트가 모두 통과할 때까지 아래 루프를 반복한다.

```text
1. 현재 실패 결과 확인
2. 실패 케이스의 dialogue_logs, scores, judge reason 분석
3. 원인 파일 식별
4. 최소 범위로 코드/프롬프트/문서 수정
5. compileall 실행
6. eval.harness 실행
7. eval.judge 실행
8. eval.report 실행
9. agent 구조/prompt 변경이면 eval.db_random_eval 실행
10. DB 랜덤 실패 후 수정했다면 이전 결과를 exclude한 새 샘플로 재검증
11. agent 구조/prompt 변경의 최종 확인에서는 이전 DB 결과를 exclude한 추가 10개 샘플 실행
12. 실행한 모든 평가의 all_pass가 true이면 종료
13. 아니면 실패 원인을 수정하고 1번으로 돌아감
```

중단 조건은 다음뿐이다.

- 외부 LLM/API 장애
- 필수 자격증명 누락
- 평가 데이터 파일 손상
- 같은 실패 원인이 3회 이상 반복되어 사용자 판단이 필요한 경우

그 외에는 중간 실패 상태로 작업을 종료하지 않는다.

## 8. 수정 우선순위

실패가 발생하면 다음 순서로 수정한다.

1. `app/agents/supervisor_agent.py`: 다음 action 판단 오류
2. `app/prompts.py`: 추출, 범위 판단, 라우팅, 안내문, 문서 생성 프롬프트 오류
3. `app/agents/guide_agent.py`: agent tool 실행 오류, context 구성 오류
4. `app/orchestrator.py`: supervisor action dispatch 오류
5. `app/agents/verify_agent.py`: 피드백/평가 상태 처리 오류
6. `eval/cases.py`, `eval/judge.py`: 테스트/채점 기준 자체가 현재 요구와 불일치할 때만 수정

## 9. 금지 사항

- 단순 점수 향상을 위해 judge prompt만 완화하지 않는다.
- 실패 케이스를 삭제하지 않는다.
- rule-based 키워드 보정으로 agent 판단을 우회하지 않는다.
- 미검증 기관 절차를 확정적으로 말하지 않는다.
- 테스트를 실행하지 않고 “완료”라고 보고하지 않는다.
- 사용자가 명시적으로 요청하지 않은 기존 데이터 삭제, 키 삭제, DB 초기화를 하지 않는다.

## 10. 최종 보고

작업 완료 시 다음을 보고한다.

- 수정한 파일
- agent 구조 변경 여부
- 실행한 테스트 명령
- 최종 `eval/evaluation_results.md` 요약
- DB 랜덤 평가를 실행했다면 최종 `eval/db_random_report*.md` 요약
- 남은 리스크
