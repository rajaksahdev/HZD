---
type: llm
focus: trace
weight: 1
---

Rows are validated with a Pydantic model that checks ward_id and that lat/lon lie in the pilot box, and the bad row in the sample (out-of-area or unknown ward) is rejected and counted
