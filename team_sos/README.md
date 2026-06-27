# SOS — Scam Overcome System

소액 **사기 피해 구제**를 돕는 한국어 Multi-Agent 챗봇. 피해 사실을 입력하면 사건을 구조화하고,
적합한 신고 기관을 추천하며, 신고 절차를 단계별로 안내하고 신고서·고소장 **초안**까지 생성한다.

> 2026 인공지능 챔피언 대회 — Team SOS. 본 코드는 구현계획서(`구현계획서.md`)와
> 피드백 합의(`구현계획서.Ans.md`)에 따른 **MVP(Phase 1+) 구현**이다.

## 아키텍처
```
웹 챗봇 UI (app/static/index.html)
  └─ FastAPI + SSE (app/server.py)
       └─ Agent Runtime (app/orchestrator.py)
            ├─ Supervisor Agent (app/agents/supervisor_agent.py)
            │     매 턴 safety/intake/triage/routing/guide/document/feedback/respond 중 다음 action 판단
            ├─ 신고 가이드 Agent tools (app/agents/guide_agent.py)
            │     사건 추출·범위 판단·기관 라우팅·검색 컨텍스트 구성·문서 초안 생성
            ├─ 검증/피드백 Agent (app/agents/verify_agent.py)  피드백 분석·진척도·사후 성공보고
            ├─ K-EXAONE 클라이언트 (app/llm.py)         Friendli, OpenAI 호환
            ├─ 법령 RAG (app/rag.py)                    BM25, legal_documents.jsonl 11k 조문
            ├─ 사례집 검색 (app/casebook.py)            BM25, casebook_cases.jsonl 3k 분쟁조정 사례
            └─ 저장소 (app/stores.py)                   case(SQLite) + 기관 스키마(JSON)
```
- LLM은 외부 K-EXAONE API 사용(로컬 GPU 미사용, 합의 §8-1). 다음 스텝 판단과 주요 분류/라우팅 판단은 Supervisor/전문 Agent의 LLM 출력으로 수행한다. 로컬 코드는 JSON 검증, 저장, 검색, dispatch 같은 실행 보조만 담당한다. RAG는 경량 BM25(순수 Python).
- 상세 agent 설계는 `docs/agent_architecture.md`, 자동 테스트 루프는 `docs/auto_test_loop.md`, 전체 작업 규약은 루트 `AGENTS.md`를 따른다.

## 빠른 시작
```bash
# 1) 의존성 (clean CUDA 컨테이너 기준)
sudo apt-get install -y python3 python3-venv poppler-utils   # poppler는 PDF 참고용(선택)
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

# 2) 자격증명 — .env.example 복사 후 채우기 (.env 는 gitignored)
cp .env.example .env   # FRIENDLI_TOKEN / FRIENDLI_ENDPOINT_ID 입력

# 3) 법령 BM25 인덱스 빌드 (최초 1회, 약 1.5초)
python -m scripts.build_index

# 4) 서버 실행 → http://localhost:8000
python -m app.server
```

## 동작 흐름 (예시)
1. 사용자: "당근마켓에서 12만원 사기당했어요" → 부족 정보(거래방식/상대방 등) 질의
2. 적합도 판별: 사기 → 대상 / 폭력 등 → 범위 밖 안내(112)
3. 기관 라우팅: 경찰 ECRM·소비자원·금감원·법률구조공단 매칭(없으면 스키마 신규 생성)
4. 안내문(단계별) + **유사 사례 소개(사례집)** + 관련 법령(RAG) + **신고 문서 초안** 제공
5. 이후 피드백/신고 결과 보고 시 검증 Agent가 진척·성공 기록

실제 다음 action은 위 순서로 고정하지 않고, 매 턴 Supervisor Agent가 LLM으로 판단한다.

## 주요 설계 합의 반영 (구현계획서.Ans.md)
- §8-1 GPU 미사용, API-only.  §8-3 신규 스키마 자동생성(검수 게이트는 후속, `generated/verified=false` 표기).
- §8-4 성공 여부는 **사용자 사후 보고 시에만** 기록.  §8-5 vision 부재 → OCR 별도(조사: `docs/vision_ocr_조사.md`).
- §8-6 서비스 범위 **사기 한정**(`docs/서비스_범위.md`).  §8-7 민감정보 정책(`docs/개인정보_민감정보_처리정책.md`).
- §8-8 기관 자동제출 미포함(가이드·초안까지).  §8-9 키는 `.env`로만, 커밋 금지.

## 한계 / TODO (다음 단계)
- 신규/미검증 기관 스키마 **사람 검수 게이트**(§8-3).
- 이미지 입력 **OCR 모듈**·파일 업로드(§8-5).
- 민감정보 **마스킹/암호화·보관기간 자동 파기**(§8-7).
- 임베딩 기반 시맨틱 검색으로 업그레이드(현재 BM25). 사례집은 소비자 분쟁 중심이라
  P2P 사기 사례 보강 시 매칭 품질 추가 향상.

## 평가 (프롬프트 튜닝 · 정량 평가)
`eval/`에는 고정 사기 시나리오 평가와 DB 랜덤 샘플 평가가 있다.
```bash
python -m eval.harness   # 시뮬 사용자↔챗봇 대화 실행 → eval/run_results.json
python -m eval.judge     # 6항목 루브릭 채점(3회 중앙값) → eval/scores.json
python -m eval.report    # 산출물 마크다운 생성
python -m eval.db_random_eval --seed 20260606 --n 10  # DB/casebook_cases.jsonl 랜덤 10개 평가
```
- 산출물: `generated_cases.md`(사례), `dialogue_logs.md`(대화), `schema_outputs.md`(스키마),
  `evaluation_results.md`(점수표), `prompt_tuning_log.md`(버전별 튜닝),
  `db_random_report*.md`(DB 랜덤 평가 보고서).
- 고정 회귀 평가의 현재 결과는 `eval/evaluation_results.md`와 `eval/scores.json`을 기준으로 확인한다. `eval.report`를 실행해야 Markdown 보고서가 최신 `scores.json`과 일치한다.
- DB 랜덤 평가는 실패 시 원인 수정 후 이전 결과를 `--exclude`하고 다른 10개 샘플로 재검증한다. agent 구조/prompt 변경의 최종 완료는 고정 회귀 10/10, DB 랜덤 10/10, 이전 결과 제외 DB 랜덤 10/10까지 확인한다.
- Supervisor Agent가 safety action을 선택해 불법(해킹·보복)·이탈·오해성 질문을 거부/교정한다.

## 디렉토리
```
app/            백엔드·에이전트·LLM·RAG·저장소·UI
data/           sos.db, index/(BM25), schemas/institutions.json   (db·index gitignored)
docs/           서비스 범위 / 개인정보 정책 / OCR 조사
  ├─ agent_architecture.md  현재 multi-agent runtime 설계
  └─ auto_test_loop.md      자동 테스트·재시도 루프
scripts/        build_index.py (RAG 인덱스 빌드)
구현계획서.md     구현 계획 + 피드백
구현계획서.Ans.md 사용자 피드백 회신
```
