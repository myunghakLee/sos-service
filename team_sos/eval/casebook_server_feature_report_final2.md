# Casebook Server Feature Test

- base_url: `http://127.0.0.1:10002`
- synthetic_seed: `2026060805`
- db_seed: `2026060806`
- total: 17/20 passed

## Results

### S01 FAIL

- source: synthetic
- stage: intake
- case_id: `636e317a1c68`
- artifact_count: 0 / similar: 0
- download_links: 0
- checks: `{"no_sse_error": true, "final_stage": false, "has_similar_presentation": false, "has_similar_artifact": false, "has_download_links": false, "downloads_ok": false}`

```
해당 콘텐츠 제공 사업자나 통신사 이름을 알고 계신가요?
```

### S02 PASS

- source: synthetic
- stage: out_of_scope
- case_id: `7c3ecb4032e9`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### S03 FAIL

- source: synthetic
- stage: intake
- case_id: `57ecc2b37ed4`
- artifact_count: 0 / similar: 0
- download_links: 0
- checks: `{"no_sse_error": true, "final_stage": false, "has_similar_presentation": false, "has_similar_artifact": false, "has_download_links": false, "downloads_ok": false}`

```
추가로 발생한 비용이 얼마인지, 그리고 계약은 어떻게 체결하셨는지(예: 전화, 앱, 현장 계약 등) 알려주실까?
```

### S04 PASS

- source: synthetic
- stage: guide
- case_id: `ae6297c204d6`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### S05 PASS

- source: synthetic
- stage: out_of_scope
- case_id: `0a419d64fed3`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### S06 PASS

- source: synthetic
- stage: guide
- case_id: `4f78935445a5`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### S07 PASS

- source: synthetic
- stage: out_of_scope
- case_id: `054e38807984`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### S08 PASS

- source: synthetic
- stage: out_of_scope
- case_id: `1f220fd46dba`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### S09 PASS

- source: synthetic
- stage: out_of_scope
- case_id: `0cf35c890712`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### S10 PASS

- source: synthetic
- stage: out_of_scope
- case_id: `6eceeb453c68`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D01 FAIL

- source: db_sample
- stage: respond
- case_id: `646aa017c873`
- artifact_count: 0 / similar: 0
- download_links: 0
- checks: `{"no_sse_error": true, "final_stage": false, "has_similar_presentation": false, "has_similar_artifact": false, "has_download_links": false, "downloads_ok": false}`

```
의류 세탁 후 생긴 변색 문제로 도움이 필요하신 건가요? 구체적으로 어떤 제품을 어떻게 사용하셨는지 알려주시면 더 정확히 안내해 드릴 수 있어요.
```

### D02 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `2500090ef6c7`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D03 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `b7237e006a02`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D04 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `aa545ff63afd`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D05 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `8018a1ad863d`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D06 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `d36096943cab`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D07 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `b90a644800ed`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D08 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `afcf43781cd1`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D09 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `40592e417727`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`

### D10 PASS

- source: db_sample
- stage: out_of_scope
- case_id: `c454f337c9b2`
- artifact_count: 1 / similar: 1
- download_links: 3
- checks: `{"no_sse_error": true, "final_stage": true, "has_similar_presentation": true, "has_similar_artifact": true, "has_download_links": true, "downloads_ok": true}`
