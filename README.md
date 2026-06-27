# SOS Demo Codex

SOS(Scam Overcome System)는 소액 사기 피해자를 돕는 한국어 multi-agent 챗봇이다. 사용자의 피해 상황을 구조화하고, 적합한 신고/상담 기관을 찾고, 증거 정리와 신고 문서 초안 작성을 돕는다.

이 저장소의 canonical 구현 디렉터리는 `team_sos/`다.

## 핵심 기능

- 피해 사실 대화형 intake와 사건 구조화
- 사기 피해 구제 서비스 범위 판단
- 신고/상담 기관 라우팅
- 법령 RAG와 공개 사례집 검색
- 단계별 신고/구제 안내문 생성
- 신고서, 고소장, 피해구제 신청서 등 문서 초안 생성
- 안내 이후 사용자 피드백과 사후 결과 보고 기록

## Multi-Agent 구조

SOS는 고정 순서 workflow가 아니라 Supervisor Agent가 매 턴 다음 action을 판단하는 agent system이다.

```text
FastAPI/SSE app.server
  -> Agent Runtime app.orchestrator
       -> Supervisor Agent
            action: safety | intake | triage | routing | guide | document | feedback | respond
       -> Guide Agent tools
            extract_case, triage, route, retrieve, generate_document
       -> Feedback Agent
       -> RAG / casebook / schema stores
```

주요 Agent 역할:

- Supervisor Agent: 현재 case 상태와 최근 대화를 보고 다음 action을 선택한다.
- Intent Gate Agent: 첫 입력이 실제 사기 피해 상담인지 확인한다.
- Intake Agent: 피해 사실을 구조화하고 부족한 정보를 질문한다.
- Triage Agent: SOS 서비스 범위 해당 여부와 경계 사례를 판단한다.
- Routing Agent: 적합 기관, 법령 검색어, 사례 검색어, 문서 필요 여부를 판단한다.
- Retrieval Agent: 법령 RAG와 사례집 검색 결과를 모은다.
- Legal Agent: 관련 법령과 주의점을 정리하되 결과를 단정하지 않는다.
- Guide Agent: 기관, 법령, 사례 context 기반 안내문을 생성한다.
- Document Agent: 제출용 문서 초안을 생성한다.
- Feedback Agent: 완료 후 피드백, 수정 요청, 사후 결과 보고를 분석한다.

구조 그림과 Agent별 상세 설명은 [docs/Agents/README.md](docs/Agents/README.md)에 있다.

## 빠른 시작

```bash
cd team_sos

python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# .env에 FRIENDLI_TOKEN / FRIENDLI_ENDPOINT_ID 등 필요한 값을 입력

python -m scripts.build_index
python -m app.server
```

서버 기본 주소는 `http://localhost:8000`이다.

## 현재 서빙 명령

이미 가상환경이 준비된 환경에서는 다음 명령으로 실행한다.

```bash
cd team_sos
./.venv/bin/python -m app.server
```

## 평가

기능 변경 후에는 `team_sos/`에서 아래 순서로 평가한다.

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

최종 평가 보고서는 `team_sos/eval/evaluation_results.md`와 `team_sos/eval/db_random_report*.md`를 확인한다.

## 주요 디렉터리

```text
team_sos/                 canonical 구현
  app/                    FastAPI 서버, orchestrator, agents, RAG, stores, UI
  data/                   SQLite DB, BM25 index, 기관 schema
  docs/                   서비스 범위, 개인정보 정책, OCR 조사, runtime 설계
  eval/                   고정 회귀 평가와 DB 랜덤 평가
  scripts/                인덱스 빌드 등 보조 스크립트

docs/                     루트 문서
  Agents/                 multi-agent 구조 그림과 Agent 설명

DB/                       법령/사례집 JSONL 원천 데이터
assets/                   UI/캐릭터 assets
reference/                기획/참고 자료
```

## 안전 원칙

이 챗봇은 변호사가 아니며 절차 안내와 문서 초안 작성을 돕는 도구다. 다음을 보장하거나 단정하지 않는다.

- 사기 성립 여부
- 검거 가능성
- 환급 가능성
- 승소 가능성
- 상대방 처벌 여부

불법 행위, 보복, 협박, 신상 공개, 증거 조작, 허위 신고나 과장 진술은 거부해야 하며, 계좌번호, 주민등록번호, 카드번호, 비밀번호, 인증번호 같은 민감정보 전체 입력을 요구하지 않는다.

## 개발 규칙

- 전체 작업 규약은 [AGENTS.md](AGENTS.md)를 따른다.
- Agent 판단을 keyword if문이나 hard-coded 기관 보정으로 우회하지 않는다.
- 로컬 코드는 LLM 판단의 실행, 검증, 저장, 검색, 스트리밍 보조에 집중한다.
- 공식 기관 절차는 바뀔 수 있으므로 최종 제출 전 공식 사이트 확인 안내를 유지한다.
