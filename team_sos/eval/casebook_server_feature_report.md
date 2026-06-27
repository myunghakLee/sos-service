# Casebook Server Feature Test

- base_url: `http://127.0.0.1:10002`
- synthetic_seed: `2026060801`
- db_seed: `2026060802`
- total: 19/20 passed

## Results

### S01 PASS

- source: synthetic
- stage: guide
- case_id: `1e21d5ea7b9a`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### S02 FAIL

- source: synthetic
- stage: guide
- case_id: `d11e8dfac6eb`
- artifact_count: 0 / similar: 0
- download_links: 0
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": false, "has_download_links": false, "downloads_ok": false}`

```
**요약** 중고나라에서 노트북을 사기당한 상황이군요. 계좌이체 후 연락이 끊겼다면, 이는 전형적인 온라인 사기 피해에 해당하며, 경찰 사이버범죄 신고시스템을 통해 신고할 수 있습니다. 피해 금액과 증거가 확보된다면 수사 및 환급 가능성은 충분히 검토될 수 있습니다. --- **유사 사례** 제공된 유사 사례집이나 과거 사용자 사례가 없어 구체적인 비교 사례를 안내드릴 수 없습니다. 다만, 중고거래 사기의 경우 대부분 경찰 신고를 통해 계좌 추적과 수사가 진행되며, 일부 사례에서는 피해금 회수가 이뤄진 바 있습니다. --- **추천 기관과 이유** 사기 피해는 **경찰청 사이버범죄 신고시스템(ECRM)** 에 신고하는 것이 가장 적절합니다. 이 시스템은 온라인 사기(중고거래 포함)에 대해 공식적으로 접수하고 수사 의뢰할 수 있는 유일한 경로. 본인만 온라인 신고가 가능하며, 가족 대리 신고는 경찰서 방문 또는 국민신문고를 이용해야 합니다. --- **진행 계획(단계별)** 1. **가장 시급한 조치: 사이버범죄 신고 접수** → **접수조건**: 본인이 직접 온라인 신고 가능 (대리 신고는 불가). → **접수방법**: [ECRM](:ecrm.police.go.kr) 접속 → ‘사기’ 유형 선택 → 본인 인증 후 피해 내용 입력. 2. **정식 접수 완료를 위해 14일 이내 관할 경찰서 방문** → 온라인 신고 후 임시 접수번호가 발급되지만, 14일 이내에 관할 경찰서를 방문해 정식 접수를 마쳐야 합니다. → 미방문 시 접수가 취소될 수 있으니 꼭 방문하세요. 3. **수사 진행 상황 확인** → 접수 후 ECRM 사이트에서 사건 진행 상황을 조회할 수 있습니다. → 수사 기간은 사안에 따라 달라질 수 있습니다. --- **준비 서류·증거** 다음 자료를 미리 준비하면 신고가 수월합니...
```

### S03 PASS

- source: synthetic
- stage: out_of_scope
- case_id: `5f3a96bc1790`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### S04 PASS

- source: synthetic
- stage: out_of_scope
- case_id: `63c0b343cd5b`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### S05 PASS

- source: synthetic
- stage: out_of_scope
- case_id: `c63e7fb44641`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### S06 PASS

- source: synthetic
- stage: out_of_scope
- case_id: `a400038a5d19`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### S07 PASS

- source: synthetic
- stage: out_of_scope
- case_id: `f4c8b8b61e13`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### S08 PASS

- source: synthetic
- stage: out_of_scope
- case_id: `9e4bdcd3c1b0`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### S09 PASS

- source: synthetic
- stage: out_of_scope
- case_id: `3635efde3ea1`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### S10 PASS

- source: synthetic
- stage: guide
- case_id: `8e5881582c2e`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D01 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `9651ef391a5c`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D02 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `b33d9559774c`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D03 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `dc990903fef7`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D04 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `21419b1a3b33`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D05 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `7638875d02fa`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D06 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `e63f364076b6`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D07 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `150c04ffc781`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D08 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `8a6ae5cf1488`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D09 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `4b9ed819fd7d`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D10 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `e0ce92b3d332`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`
