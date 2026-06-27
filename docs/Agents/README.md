# SOS Multi-Agent 설명

이 폴더는 SOS 프로젝트의 multi-agent 구조 그림과 Agent별 역할 설명을 모아 둔다.

## 구조 그림

- [sos_multi_agent_architecture.png](./sos_multi_agent_architecture.png)
- [sos_multi_agent_architecture_fixed.png](./sos_multi_agent_architecture_fixed.png)
- [sos_multi_agent_architecture_fixed.svg](./sos_multi_agent_architecture_fixed.svg)

## 프로젝트 간단 분석

SOS는 소액 사기 피해자를 위한 한국어 상담형 챗봇이다. 사용자의 피해 상황을 구조화하고, 서비스 범위에 맞는지 판단한 뒤, 신고/상담 기관, 준비 증거, 관련 법령, 유사 사례, 신고 문서 초안을 안내한다.

현재 canonical 구현은 `team_sos/`에 있다.

```text
사용자
  -> FastAPI/SSE 서버: team_sos/app/server.py
  -> Agent Runtime: team_sos/app/orchestrator.py
  -> Supervisor Agent: 다음 action 선택
  -> 전문 Agent/Tool 실행
  -> SQLite case store, 기관 schema store, RAG/casebook 검색
  -> SSE로 상태/답변/문서 artifact 전송
```

핵심 특징은 고정 workflow가 아니라 LLM 기반 Supervisor가 매 턴 다음 action을 고른다는 점이다. 오케스트레이터는 Supervisor가 고른 action을 실행하고, JSON 파싱, 저장, 검색, SSE 전송, artifact 생성 같은 실행 보조를 담당한다.

평가 체계는 `team_sos/eval/`에 있으며, 고정 사기 시나리오와 DB 랜덤 사례 평가를 통해 안전성, 범위 판단, 기관 라우팅, 안내 품질을 확인한다.

## Agent별 역할

### Supervisor Agent

- 파일: `team_sos/app/agents/supervisor_agent.py`
- 매 사용자 턴마다 현재 case 상태와 최근 대화를 보고 다음 action을 하나 선택한다.
- 선택 가능한 action은 `safety`, `intake`, `triage`, `routing`, `guide`, `document`, `feedback`, `respond`다.
- 서비스 범위, 안전 처리 필요성, 추가 정보 수집 필요성, 라우팅/안내/문서 생성 필요성을 LLM 판단으로 결정한다.
- 오케스트레이터가 고정 순서를 강제하지 않도록 하는 최상위 판단 지점이다.

### Intent Gate Agent

- 파일: `team_sos/app/agents/guide_agent.py`
- 빈 사건 상태의 첫 입력이 실제 사기 피해 상담인지, 단순 인사/잡담/의미 불명 입력인지 확인한다.
- 피해 사실 단서가 부족하면 바로 사건화하지 않고 짧게 의미를 확인하거나 일반 응답을 반환한다.

### Intake Agent

- 파일: `team_sos/app/agents/guide_agent.py`
- 대화에서 피해 유형, 피해 금액, 거래 방식, 상대방 정보, 증거 목록, 요약 등을 구조화한다.
- 안내를 만들기에는 정보가 부족한 경우 다음 질문을 생성한다.
- 이미 충분한 정보가 있으면 오케스트레이터가 같은 턴 안에서 triage/routing으로 이어갈 수 있다.

### Triage Agent

- 파일: `team_sos/app/agents/guide_agent.py`
- 사건이 SOS의 주된 서비스 범위인 사기 피해 구제에 해당하는지 판단한다.
- 소비자 분쟁, 의료, 보험, 개인정보, 임금체불 등 경계 사례는 범위 밖 안내와 대체 기관 안내로 연결한다.
- 범위 밖이어도 관련 법령/유사 사례를 보조 자료로 붙일 수 있다.

### Routing Agent

- 파일: `team_sos/app/agents/guide_agent.py`
- 사건 요약을 바탕으로 추천 기관, 법령 검색어, 사례집 검색어, 문서 필요 여부를 판단한다.
- 기관 schema는 `team_sos/data/schemas/institutions.json`에서 조회한다.
- 기존 schema로 부족하면 새 기관 schema 초안을 생성할 수 있으며, 미검증 schema는 공식 사이트 재확인을 전제로 안내한다.

### Retrieval Agent

- 파일: `team_sos/app/agents/guide_agent.py`, `team_sos/app/rag.py`, `team_sos/app/casebook.py`
- Routing 결과를 바탕으로 관련 법령과 공개 사례집을 검색한다.
- 법령 검색은 `DB/legal_documents.jsonl` 기반 BM25 RAG를 사용한다.
- 유사 사례 검색은 `DB/casebook_cases.jsonl` 기반 BM25 casebook 검색을 사용하며, 필요하면 사례 파일 artifact를 만든다.

### Legal Agent

- 파일: `team_sos/app/agents/legal_agent.py`
- 검색된 법령 context와 사건 기록을 바탕으로 관련 법령, 위반 가능성, 주의점을 정리한다.
- 사기 성립, 처벌, 환급, 승소 가능성을 단정하지 않고 절차 안내에 필요한 법령 참고 정보를 제공한다.

### Guide Agent

- 파일: `team_sos/app/agents/guide_agent.py`
- 사건 기록, 추천 기관, 기관 schema, 법령 분석, 유사 사례를 묶어 사용자 안내문을 생성한다.
- 안내문에는 사건 요약, 문의할 기관, 지금 할 일, 준비할 증거, 유사 사례, 공식 사이트 확인 안내가 포함된다.
- 결과 보장이나 허위 신고 유도 없이 공식 기관에서 최종 확인하도록 안내한다.

### Document Agent

- 파일: `team_sos/app/agents/guide_agent.py`
- 신고서, 고소장, 피해구제 신청서 등 제출용 문서 초안을 생성한다.
- 사용자가 제공한 사실만 바탕으로 작성하며, 모르는 내용은 추정하지 않고 확인 필요 항목으로 남긴다.
- 생성 결과는 SSE artifact로 전달된다.

### Feedback Agent

- 파일: `team_sos/app/agents/verify_agent.py`
- 안내 이후 사용자의 반응을 `report`, `revision`, `negative`, `positive`로 분류한다.
- 실제 신고/환급/진행 결과를 사용자가 사후 보고한 경우에만 outcome을 기록한다.
- UI 표시용 진행도도 이 모듈에서 계산한다.

## 현재 구현상 주의점

- Agent 판단은 LLM이 맡고, 로컬 코드는 실행 보조를 맡는 구조가 프로젝트 원칙이다.
- `team_sos/app/orchestrator.py`와 `team_sos/app/agents/guide_agent.py`에는 답변 후처리, 누락 보정, 안전한 출력 정리용 deterministic helper가 많다.
- 새 기능을 추가할 때 기관 추천, 안전 판단, 서비스 범위 판단을 키워드 if문으로 확정하면 현재 agent system 원칙을 깨게 된다.
- Agent/prompt/orchestrator를 수정하면 `team_sos/eval/`의 고정 평가와 DB 랜덤 평가를 함께 확인해야 한다.
