# 멀티모달(이미지) 입력 처리 — OCR/Vision 도구 조사 (초안)

> 상태: **조사 노트** — 구현계획서 §8-5 합의("K-EXAONE은 vision 부재, 활용 가능한 tool 조사").
> 결론을 먼저, 근거를 뒤에 정리한다.

## 0. 문제 정의
제안서는 **스크린샷·계좌이체 내역·문자/메신저 대화 캡처**(이미지)를 수집한다고 명시한다.
그러나 K-EXAONE(`/dedicated/v1/chat/completions`)은 **텍스트 전용**이며 vision 입력 명세가 없다.
→ 이미지 → 텍스트로 변환하는 **별도 OCR 전처리**가 필요하다.

## 1. 권장 아키텍처
```
[이미지 업로드] → [OCR 모듈] → 추출 텍스트 → (선택: 마스킹) → K-EXAONE 사건 구조화
```
- OCR로 텍스트만 뽑아 기존 텍스트 파이프라인(`extract_case`)에 그대로 흘려보낸다.
- 코드 영향 최소: `app/` 에 `ocr.py` 추가, 업로드 엔드포인트에서 OCR 후 사용자 메시지에 합류.

## 2. 후보 비교

| 옵션 | 한국어 | 형태 | GPU | 비용 | 비고 |
|---|---|---|---|---|---|
| **네이버 CLOVA OCR** | ★ 우수(필기체 포함) | 클라우드 API | 불필요 | 종량제(유료) | 한국어 특화·문서 정확도 높음, 영수증/표 템플릿 지원 |
| **Upstage Document Parse/OCR** | ★ 우수 | 클라우드 API | 불필요 | 종량제(유료) | 신청·사용 간편, 문서 구조(표) 파싱 강점 |
| **Google Cloud Vision** | 양호 | 클라우드 API | 불필요 | 종량제 | 범용·다국어, 한국 도메인 특화도는 위 둘보다 낮음 |
| **PaddleOCR (korean)** | 양호 | 오픈소스(로컬) | CPU 가능/GPU 가속 | 무료 | 자체 호스팅, 의존성 다소 무거움 |
| **EasyOCR (ko)** | 보통 | 오픈소스(로컬) | CPU 가능/GPU 가속 | 무료 | 설치 간단, 정확도는 상용 대비 낮음 |
| **Tesseract (kor)** | 보통↓ | 오픈소스(로컬) | CPU | 무료 | 가장 가벼움, 캡처/노이즈에 약함 |

## 3. 권장안
- **MVP/데모**: 비용·정확도·구축 속도 균형상 **클라우드 API(네이버 CLOVA OCR 또는 Upstage)** 를 1순위 권장.
  - K-EXAONE도 외부 API이므로, OCR도 API로 두면 **GPU 미사용 원칙(§8-1)과 일관**된다.
  - 단, 민감정보가 또 다른 외부 업체로 전송되므로 §8-7 정책(고지·위탁)에 OCR 사업자도 포함해야 한다.
- **외부 전송을 피하고 싶은 경우(개인정보 우려)**: **PaddleOCR/EasyOCR 로컬** 사용.
  보유한 A100을 OCR 가속에만 선택적으로 활용 가능(LLM은 여전히 외부 API).
  → 민감정보가 외부로 한 군데(LLM) 덜 나가는 장점.

## 4. 절충 트레이드오프
- 정확도(상용 클라우드) ↔ 개인정보(로컬) ↔ 비용/구축속도.
- 캡처 이미지는 폰트·해상도·말풍선 배경 등으로 OCR 난도가 높음 → **사용자에게 "가능하면 텍스트로도 입력"**
  옵션을 함께 제공해 OCR 실패에 대비하는 것을 권장.

## 5. 다음 단계
1. 도구 1종 선정(권장: 로컬 PaddleOCR로 PoC → 정확도 부족 시 CLOVA/Upstage 전환).
2. `app/ocr.py` + 파일 업로드 엔드포인트 추가, 추출 텍스트를 대화에 합류.
3. OCR 전송 대상이 외부 API면 §8-7 처리방침·고지 갱신.

---
**출처(조사):**
- [CLOVA OCR — NAVER Cloud Platform](https://www.ncloud.com/product/aiService/ocr)
- [CLOVA OCR 개요 — API 가이드](https://api.ncloud-docs.com/docs/ai-application-service-ocr)
- [Upstage OCR 모델 사용기](https://sooeun67.github.io/data%20science/ocr-upstage/)
- [네이버 클로바 OCR 사용기](https://sooeun67.github.io/data%20science/ocr-naver-clova/)
