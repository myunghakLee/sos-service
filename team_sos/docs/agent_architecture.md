# SOS Multi-Agent Architecture

이 문서는 현재 구현 기준의 agent system 구조를 설명한다. 과거 구현계획서의 상태기계 설명보다 이 문서를 우선한다.

## 1. 핵심 설계

SOS는 고정 workflow가 아니라 Supervisor Agent가 다음 action을 판단하는 multi-agent runtime이다.
전문 agent가 반환하는 `next_action`은 같은 사용자 턴 안에서 이어갈 수 있는 LLM 판단 힌트로만 사용하며,
로컬 코드는 이를 keyword/rule로 덮어쓰지 않는다.

```text
User
  -> FastAPI/SSE server
  -> Agent Runtime orchestrator
  -> Supervisor Agent decision
  -> selected specialist agent/tool
  -> store/update/stream response
```

오케스트레이터는 `intake -> triage -> routing -> guide` 순서를 강제하지 않는다. 매 턴 현재 case 상태와 최근 대화를 supervisor에게 전달하고, supervisor가 선택한 action을 실행한다. 단, `triage`와 `routing`처럼 전문 LLM이 `next_action`을 함께 반환한 경우에는 같은 턴 안에서 그 LLM 판단을 이어받아 사용자가 불필요하게 기다리지 않도록 할 수 있다.

## 2. Action Set

Supervisor Agent는 다음 action 중 하나를 선택한다.

| Action | 목적 |
|---|---|
| `safety` | 불법, 보복, 해킹, 절차 우회, 결과 보장 요구, 주제 이탈 처리 |
| `intake` | 사건 정보 구조화와 추가 질문 생성 |
| `triage` | SOS 서비스 범위 해당 여부 판단 |
| `routing` | 추천 기관, 법령 검색 쿼리, 사례 검색 쿼리 판단 |
| `guide` | 기관/법령/사례 자료 기반 사용자 안내문 생성 |
| `document` | 신고서, 고소장, 피해구제 신청서 등 문서 초안 생성 |
| `feedback` | 완료 후 사용자 피드백, 수정 요청, 사후 결과 보고 분석 |
| `respond` | 도구 호출 없이 짧은 응답 생성 |

## 3. 파일별 책임

| 파일 | 책임 |
|---|---|
| `app/orchestrator.py` | Supervisor decision을 실행하는 agent runtime |
| `app/agents/supervisor_agent.py` | 다음 action 선택과 선택 근거 생성 |
| `app/agents/guide_agent.py` | 사건 추출, 범위 판단, 라우팅, 검색 context 구성, 문서 생성 |
| `app/agents/verify_agent.py` | 피드백 분석, outcome 기록, UI progress 계산 |
| `app/prompts.py` | 각 전문 agent/tool의 LLM instruction |
| `app/stores.py` | case, message, institution schema 저장 |
| `app/rag.py`, `app/casebook.py` | 법령/사례집 retrieval |

## 4. 판단 책임

LLM이 판단해야 하는 것:

- 다음 action
- safety 처리 필요성
- 추가 정보 수집 필요성
- 서비스 범위 해당 여부
- 추천 기관과 우선순위
- 안내문 작성 가능 여부
- 문서 초안 생성 필요성
- 피드백/결과 보고 여부

로컬 코드가 해도 되는 것:

- JSON 파싱
- DB 저장/조회
- 기관 스키마 ID 조회
- BM25 검색
- SSE 이벤트 스트리밍
- 파일/인덱스 로딩
- 명령 실행과 테스트 자동화
- LLM 출력이 비어 있거나 JSON 형식이 깨진 경우 재시도·fallback 처리
- 이미 LLM이 판단한 action/result를 저장하고 다음 도구에 전달하는 dispatch 처리

로컬 코드가 하면 안 되는 것:

- 키워드 기반 기관 강제 추천
- 피싱/카드/중고거래 같은 유형별 hard-coded 라우팅
- supervisor 판단을 건너뛰는 고정 stage 전이
- 서비스 범위, 안전성, 기관 추천, 문서 생성 필요성을 keyword if문으로 확정
- 점수 통과를 위한 테스트 케이스 삭제

## 5. 실패 처리

Supervisor가 부적절한 action을 고르면 prompt를 먼저 수정한다. 그래도 반복 실패하면 orchestrator dispatch가 현재 case 상태를 충분히 제공하는지 확인한다.

Specialist agent가 잘못된 결과를 내면 해당 instruction을 수정한다. 예를 들어 기관 라우팅 오류는 `ROUTE_INSTRUCTION`, 문서 환각은 `DOCUMENT_INSTRUCTION`, 안내문 환각은 `GUIDANCE_INSTRUCTION`을 먼저 본다.
