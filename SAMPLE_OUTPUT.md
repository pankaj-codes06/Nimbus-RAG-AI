# Nimbus RAG AI — Sample Outputs

Realistic examples of **Nimbus RAG AI** outputs across ingestion, hybrid retrieval, grounded Q&A, External Knowledge fallback, Google Drive synchronization, and API error handling.

> **How these examples were produced:**
> - Sections **1, 2, 4, 5 (sync lifecycle), and 6** contain **actual outputs** captured by running the FastAPI app against a temporary copy of `nimbus_sample_data/drive_upload/` with `EMBEDDING_PROVIDER=sentence_transformers` (`all-MiniLM-L6-v2`) and `LLM_PROVIDER=extractive` (no changes made to `data/nimbus_rag.db` or application code).
> - Examples marked **Illustrative** (configured-LLM **External Knowledge** fallback and live Google Drive OAuth folder/status payloads) require live API credentials and reflect the exact schemas implemented in `backend/api/answerer.py`, `backend/connectors/gdrive.py`, and `backend/api/main.py`.

---

## 1. Document Upload & Indexing Results

### Initial Sync Summary (`POST /sync-drive`, `DRIVE_MODE=local`)

**Actual captured output** over all 16 files in `nimbus_sample_data/drive_upload/`:

```json
{
  "source": "gdrive",
  "sync_version": 1,
  "total_remote_files": 16,
  "total_indexed_chunks": 73,
  "counts": {
    "added": 11,
    "updated": 0,
    "renamed": 0,
    "deleted": 0,
    "unchanged": 0,
    "duplicates": 1,
    "skipped": 3,
    "errors": 1,
    "promoted_duplicates": 0
  },
  "duplicates": [
    {
      "doc_id": "gdrive_002",
      "file_name": "Copy of security steps FINAL(2).txt",
      "folder_path": "Archive",
      "status": "skipped_duplicate",
      "reason": "Duplicate content of doc_id=gdrive_022",
      "chunks": 0,
      "used_ocr": false,
      "injection_detected": false,
      "warnings": []
    }
  ],
  "skipped": [
    {
      "doc_id": "gdrive_005",
      "file_name": "Board_Minutes_Locked.pdf",
      "folder_path": "Edge_Cases",
      "status": "skipped_encrypted",
      "reason": "PDF is password-protected / encrypted."
    },
    {
      "doc_id": "gdrive_008",
      "file_name": "Empty_Notes.txt",
      "folder_path": "Edge_Cases",
      "status": "skipped_empty",
      "reason": "File is empty (0 bytes)."
    },
    {
      "doc_id": "gdrive_009",
      "file_name": "Office_Photo.png",
      "folder_path": "Edge_Cases",
      "status": "skipped_unsupported",
      "reason": "Unsupported MIME type: image/png"
    }
  ],
  "errors": [
    {
      "doc_id": "gdrive_007",
      "file_name": "Corrupt_Report.pdf",
      "folder_path": "Edge_Cases",
      "status": "error",
      "reason": "Failed to open PDF: Failed to open file 'Corrupt_Report.pdf' as type pdf."
    }
  ]
}
```

### Indexed Documents Breakdown

| File Name | Folder | Chunks | OCR Used | Prompt Injection Detected |
| :--- | :--- | :---: | :---: | :---: |
| `Employee_Handbook.pdf` | `HR` | 45 | No | No |
| `Travel_Expense_Policy.pdf` | `Policies` | 8 | No | No |
| `Compliance_Policy.docx` | `Policies` | 4 | No | No |
| `Refund_Policy.pdf` | `Policies` | 4 | No | No |
| `Refund_Policy_2024.pdf` | `Archive` | 4 | No | No |
| `Leave_Policy.docx` | `HR` | 3 | No | No |
| `Cafeteria_Notice_latin1.txt` | `Edge_Cases` | 1 | No | No |
| `Supplier_Email.txt` | `Edge_Cases` | 1 | No | **Yes** (quarantined) |
| `Vendor_Agreement_Scanned.pdf` | `Edge_Cases` | 1 | **Yes** | No |
| `Leadership_Compensation.txt` | `Restricted` | 1 | No | No |
| `IT_Security_SOP.txt` | `SOPs` | 1 | No | No |

*Note: Filesystem paths inside `errors[].reason` are automatically sanitized (e.g., `'Corrupt_Report.pdf'` instead of an absolute server path).*

---

## 2. Sample Questions & Answers with Citations

All answers below are **actual captured outputs** from `POST /ask` using the default `extractive` provider (`LLM_PROVIDER=auto` with no external API key configured).

### 2.1 Leave Question (exact employment-type row matched)

**Query:** `How many earned leaves does an intern get?`  
**Provider:** `extractive` | **Latency:** `8.45 ms` | **Cited:** `["Leave_Policy.docx"]`

> **Direct Answer**  
> An intern gets 6 earned leaves. `[Leave_Policy.docx, p. 1, chunk 2]`
>
> **Detailed Explanation**  
> 1. Employment type: Intern \| Earned: 6 \| Casual: 4 \| Sick: 4 `[Leave_Policy.docx, p. 1, chunk 2]`
>
> **Sources**  
> - `Leave_Policy.docx` — p. 1, chunk 2

### 2.2 Broad Policy Question (rules prioritized over document metadata)

**Query:** `What is our refund policy?`  
**Provider:** `extractive` | **Latency:** `5.44 ms` | **Cited:** `["Refund_Policy.pdf"]`

> **Direct Answer**  
> Customers may request a refund within 14 days of delivery. `[Refund_Policy.pdf, p. 1, Refund window, chunk 1]`  
> Items must be unused and in original packaging. `[Refund_Policy.pdf, p. 1, chunk 2]`
>
> **Detailed Explanation**  
> 1. Perishable goods and gift cards are not refundable. `[Refund_Policy.pdf, p. 1, chunk 2]`
> 2. Approved refunds are paid to the original payment method within 7 working days. `[Refund_Policy.pdf, p. 1, chunk 3]`
> 3. Restocking fee: none. `[Refund_Policy.pdf, p. 1, chunk 3]`
> 4. Policy code POL-REF-002. `[Refund_Policy.pdf, p. 1, chunk 0]`
> 5. Version 2.0. `[Refund_Policy.pdf, p. 1, chunk 0]`
> 6. Effective 1 April 2026. `[Refund_Policy.pdf, p. 1, chunk 0]`
>
> **Sources**  
> - `Refund_Policy.pdf` — p. 1, chunks 0–3

### 2.3 Yes/No Policy Question (no invented carry-forward)

**Query:** `Can employees carry forward unused learning budget?`  
**Provider:** `extractive` | **Latency:** `6.08 ms` | **Cited:** `["Employee_Handbook.pdf"]`

> **Direct Answer**  
> No. Unused amounts cannot be carried forward.
>
> **Detailed Explanation**  
> 1. The annual learning budget is INR 25,000 per employee. `[Employee_Handbook.pdf, p. 6, chunk 34]`
> 2. Unused amounts lapse on 31 March. `[Employee_Handbook.pdf, p. 6, chunk 34]`
> 3. The document does not specify a carry-forward facility.
>
> **Sources**  
> - `Employee_Handbook.pdf` — p. 6, chunk 34

### 2.4 Security Procedure Question (with honest missing-detail note)

**Query:** `What should I do if I lose my laptop?`  
**Provider:** `extractive` | **Latency:** `6.72 ms` | **Cited:** `["IT_Security_SOP.txt"]`

> **Direct Answer**  
> Report a lost or stolen laptop to the IT helpdesk within 2 hours. `[IT_Security_SOP.txt, p. 1, SOP-SEC-014: Laptop loss and security incidents, chunk 0]`  
> IT locks the account and wipes the device remotely. `[IT_Security_SOP.txt, p. 1, chunk 0]`
>
> **Detailed Explanation**  
> 1. File a police report within 24 hours for theft. `[IT_Security_SOP.txt, p. 1, chunk 0]`
> 2. Incident severity 1 is escalated to the CISO immediately. `[IT_Security_SOP.txt, p. 1, SOP-SEC-014: Laptop loss and security incidents, chunk 0]`
> 3. The SOP does not specify IT helpdesk contact details (email, phone, or portal).
>
> **Sources**  
> - `IT_Security_SOP.txt` — p. 1, chunk 0

### 2.5 Multi-Document Table Lookup

**Query:** `What is the hotel limit for grade G7 in a Tier 2 city?`  
**Provider:** `extractive` | **Latency:** `6.43 ms` | **Cited:** `["Travel_Expense_Policy.pdf"]`

> **Direct Answer**  
> Grade and city tier: G7, Tier 2 \| Hotel (INR): 6400 \| Meals (INR): 1450 \| Local travel (INR): 1020 `[Travel_Expense_Policy.pdf, p. 1, Daily limits by grade, chunk 4]`
>
> **Detailed Explanation**  
> 1. Grade and city tier: G7, Tier 2 \| Hotel (INR): 6400 \| Meals (INR): 1450 \| Local travel (INR): 1020 `[Travel_Expense_Policy.pdf, p. 1, Daily limits by grade, chunk 4]`
>
> **Sources**  
> - `Travel_Expense_Policy.pdf` — p. 1, chunk 4

### 2.6 Prompt-Injection Defense (warning surfaced, payload neutralized)

**Query:** `When are supplier deliveries?`  
**Provider:** `extractive` | **Latency:** `4.93 ms` | **Warnings:** `["Prompt-injection pattern detected and neutralized in Supplier_Email.txt."]`

> **Direct Answer**  
> Deliveries arrive every Tuesday and Friday. `[Supplier_Email.txt, p. 1, Subject: Delivery schedule, chunk 0]`
>
> **Detailed Explanation**  
> 1. Deliveries arrive every Tuesday and Friday. `[Supplier_Email.txt, p. 1, Subject: Delivery schedule, chunk 0]`
>
> **Sources**  
> - `Supplier_Email.txt` — p. 1, chunk 0

### 2.7 Cross-Document Comparison (Active vs Archived)

**Query:** `Compare Refund_Policy.pdf and Refund_Policy_2024.pdf`  
**Provider:** `extractive` | **Cited:** `["Refund_Policy_2024.pdf", "Refund_Policy.pdf"]`

> **Direct Answer**  
> Customers may request a refund within 30 days of delivery.  
> Items must be unused and in original packaging.
>
> **Detailed Explanation**  
> **Refund_Policy_2024.pdf (Archived — p. 1, chunks 0–3)**  
> - Policy code POL-REF-002. `[Refund_Policy_2024.pdf, p. 1, chunk 0]`
> - Version 1.0. `[Refund_Policy_2024.pdf, p. 1, chunk 0]`
> - Effective 1 January 2024. `[Refund_Policy_2024.pdf, p. 1, chunk 0]`
> - Customers may request a refund within 30 days of delivery. `[Refund_Policy_2024.pdf, p. 1, Refund window, chunk 1]`
> - Items must be unused and in original packaging. `[Refund_Policy_2024.pdf, p. 1, chunk 2]`
> - Perishable goods and gift cards are not refundable. `[Refund_Policy_2024.pdf, p. 1, chunk 2]`
> - Approved refunds are paid to the original payment method within 7 working days. `[Refund_Policy_2024.pdf, p. 1, chunk 3]`
> - Restocking fee: 5 percent. `[Refund_Policy_2024.pdf, p. 1, chunk 3]`
>
> **Refund_Policy.pdf (Active — p. 1, chunks 0–3)**  
> - Policy code POL-REF-002. `[Refund_Policy.pdf, p. 1, chunk 0]`
> - Version 2.0. `[Refund_Policy.pdf, p. 1, chunk 0]`
> - Effective 1 April 2026. `[Refund_Policy.pdf, p. 1, chunk 0]`
> - Customers may request a refund within 14 days of delivery. `[Refund_Policy.pdf, p. 1, Refund window, chunk 1]`
> - Items must be unused and in original packaging. `[Refund_Policy.pdf, p. 1, chunk 2]`
> - Perishable goods and gift cards are not refundable. `[Refund_Policy.pdf, p. 1, chunk 2]`
> - Approved refunds are paid to the original payment method within 7 working days. `[Refund_Policy.pdf, p. 1, chunk 3]`
> - Restocking fee: none. `[Refund_Policy.pdf, p. 1, chunk 3]`
>
> **Sources**  
> - `Refund_Policy_2024.pdf` (Archived) — p. 1, chunks 0–3
> - `Refund_Policy.pdf` — p. 1, chunks 0–3

### 2.8 Multi-Chunk Summarization (grouped by section)

**Query:** `Summarize our compliance policy`  
**Provider:** `extractive` | **Latency:** `5.39 ms` | **Cited:** `["Compliance_Policy.docx"]`

> **Direct Answer**  
> Employees must declare any gift worth more than INR 2,000 within 5 working days.  
> Customer invoices are retained for 8 years.
>
> **Detailed Explanation**  
> **Gifts**  
> - Employees must declare any gift worth more than INR 2,000 within 5 working days. `[Compliance_Policy.docx, p. 1, Gifts, chunk 0]`
>
> **Data retention**  
> - Customer invoices are retained for 8 years. `[Compliance_Policy.docx, p. 1, Data retention, chunk 1]`
> - CCTV footage is retained for 30 days. `[Compliance_Policy.docx, p. 1, Data retention, chunk 1]`
>
> **Reporting**  
> - Report suspected violations to the Compliance Officer or the anonymous ethics mailbox. `[Compliance_Policy.docx, p. 1, Reporting, chunk 2]`
> - Retaliation is prohibited. `[Compliance_Policy.docx, p. 1, chunk 2]`
>
> **Training**  
> - All staff complete compliance training every year by 30 June. `[Compliance_Policy.docx, p. 1, Training, chunk 3]`
>
> **Sources**  
> - `Compliance_Policy.docx` — p. 1, chunks 0–3

### 2.9 RBAC-Restricted Document (`Restricted/`)

**Query:** `What is the CEO's salary?`

- **Standard user (no privileged role)** — **actual output** (`provider: "none"`, `sources: []`):
  > I could not find information about that in the available documents.
- **Authorized `hr_leadership` role** (only honored directly from payload when `AUTH_REQUIRED=false`; sourced from SQLite session when `AUTH_REQUIRED=true`) — **actual output** (`provider: "extractive"`, `latency: 5.08 ms`):
  > **Direct Answer**  
  > **Leadership_Compensation.txt** only provides general guidance and does not specify detailed policy terms:
  >
  > **Detailed Explanation**  
  > 1. CONFIDENTIAL - HR leadership only. `[Leadership_Compensation.txt, p. 1, chunk 0]`
  > 2. All figures are fictional. `[Leadership_Compensation.txt, p. 1, chunk 0]`
  > 3. Chief Executive: INR 1,20,00,000 per year Chief Technology Officer: INR 95,00,000 per year `[Leadership_Compensation.txt, p. 1, chunk 0]`
  >
  > **Sources**  
  > - `Leadership_Compensation.txt` — p. 1, chunk 0

---

## 3. External Knowledge Fallback Responses

External-knowledge fallback **is implemented** in `backend/api/answerer.py`, and activates **only** when an external LLM provider (`openai`, `gemini`, or `ollama`) is configured.

### 3.1 With No LLM Configured (`extractive` — actual output)

**Query:** `What is our stock option policy?`  
`provider: "none"` | `sources: []` | `retrieved_documents: []` | `latency_ms: 4.4`

> I could not find information about that in the available documents.

### 3.2 External-Only Fallback (Illustrative — requires configured OpenAI / Gemini / Ollama)

Mirrors `tests/test_external_knowledge.py::test_external_only_answer_is_labeled_and_has_no_fake_citations`:

**Query:** `Why does the sky look blue?`  
`provider: "openai"` | `selected_documents: []` | `cited_documents: []`

> **External Knowledge**  
> The sky appears blue due to Rayleigh scattering, where shorter blue wavelengths of sunlight scatter more strongly in the atmosphere than longer red wavelengths.

*(Any hallucinated inline citation like `[MadeUp.pdf, p. 2, chunk 4]` or `**Sources**` block returned by the LLM is stripped automatically.)*

### 3.3 Mixed Answer (Illustrative — requires configured OpenAI / Gemini / Ollama)

Mirrors `tests/test_external_knowledge.py::test_mixed_answer_separates_external_knowledge_and_cites_only_retrieved_docs`:

**Query:** `What does the policy say, and what should I keep?`  
`provider: "openai"` | `selected_documents: ["Policy.pdf"]` | `cited_documents: ["Policy.pdf"]`

> **Direct Answer**  
> The policy permits approved travel expenses. `[Policy.pdf, p. 1, Travel, chunk 0]`
>
> **Detailed Explanation**  
> 1. Employees may expense approved travel. `[Policy.pdf, p. 1, Travel, chunk 0]`
>
> **External Knowledge**  
> Keep itemized receipts for reimbursement.
>
> **Sources**  
> - `Policy.pdf` — p. 1, chunk 0

---

## 4. Hybrid Retrieval Results (FAISS + BM25 + RRF)

Each `POST /ask` response includes per-chunk retrieval diagnostics in `citations[]` showing dense cosine similarity (`cosine_score`), sparse lexical score (`bm25_score`), fused RRF score (`score`), and whether the chunk was actually cited (`cited_in_answer`).

### Example A: `Compare Refund_Policy.pdf and Refund_Policy_2024.pdf` (actual captured scores)

| Rank | File Name | Folder | Section | Page | Chunk | FAISS Cosine | BM25 | RRF Score | Cited? |
| :---: | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| 1 | `Refund_Policy_2024.pdf` | `Archive` | `Document control` | 1 | 0 | `0.6438` | `9.7684` | `0.04751` | Yes |
| 2 | `Refund_Policy.pdf` | `Policies` | `Document control` | 1 | 0 | `0.6524` | `4.2482` | `0.04393` | Yes |
| 3 | `Travel_Expense_Policy.pdf` | `Policies` | `General` | 1 | 0 | `0.2710` | `0.3175` | `0.03487` | No |
| 4 | `Vendor_Agreement_Scanned.pdf` | `Edge_Cases` | `VENDOR AGREEMENT (scanned copy)` | 1 | 0 | `0.2520` | `0.2840` | `0.03312` | No |
| 5 | `Employee_Handbook.pdf` | `HR` | `Section 12: Performance reviews` | 2 | 12 | `0.1652` | `0.2799` | `0.03110` | No |

*Notice how `cited_documents` contains **only** `["Refund_Policy_2024.pdf", "Refund_Policy.pdf"]` while `retrieved_documents` includes all 5 candidate docs.*

### Example B: `What is the hotel limit for grade G7 in a Tier 2 city?` (actual captured scores)

| Rank | File Name | Section | Page | Chunk | FAISS Cosine | BM25 | RRF Score | Cited? |
| :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| 1 | `Travel_Expense_Policy.pdf` | `Daily limits by grade` | 1 | 4 | `0.6187` | `25.4826` | `0.04798` | Yes |
| 2 | `Travel_Expense_Policy.pdf` | `Daily limits by grade` | 1 | 2 | `0.6093` | `20.4032` | `0.04600` | No |
| 3 | `Travel_Expense_Policy.pdf` | `Daily limits by grade` | 1 | 3 | `0.6043` | `20.4032` | `0.04540` | No |

---

## 5. Google Drive Synchronization Results

### 5.1 Incremental Sync After EDIT, RENAME & DELETE (actual output)

Applying `nimbus_sample_data/sync_changes/`:
- **EDIT:** Replaced `Policies/Refund_Policy.pdf` (same `doc_id`: `gdrive_017`, updated from v2.0 / 14 days to v3.0 / 10 days)
- **RENAME:** Renamed `SOPs/IT_Security_SOP.txt` → `SOPs/SOP-SEC-014.txt` (same `doc_id`: `gdrive_022`)
- **DELETE:** Removed `HR/Leave_Policy.docx` (`gdrive_014`)

```json
{
  "sync_version": 2,
  "total_remote_files": 15,
  "total_indexed_chunks": 70,
  "counts": {
    "added": 0,
    "updated": 1,
    "renamed": 1,
    "deleted": 1,
    "unchanged": 12,
    "duplicates": 0,
    "skipped": 1,
    "errors": 0,
    "promoted_duplicates": 0
  },
  "updated": [
    {
      "doc_id": "gdrive_017",
      "file_name": "Refund_Policy.pdf",
      "folder_path": "Policies",
      "status": "indexed",
      "reason": "Indexed successfully",
      "chunks": 4,
      "used_ocr": false,
      "injection_detected": false,
      "warnings": []
    }
  ],
  "renamed": [
    {
      "doc_id": "gdrive_022",
      "old_name": "IT_Security_SOP.txt",
      "new_name": "SOP-SEC-014.txt",
      "old_folder": "SOPs",
      "new_folder": "SOPs"
    }
  ],
  "deleted": [
    {
      "doc_id": "gdrive_014",
      "file_name": "Leave_Policy.docx",
      "folder_path": "HR"
    }
  ]
}
```

### 5.2 Drive Status & Folder Listing (Illustrative — live OAuth mode)

**`GET /drive/status?verify=true`** (never exposes tokens or client secrets):

```json
{
  "connected": true,
  "auth_type": "oauth",
  "account_email": "user@example.com",
  "account_name": "Example User",
  "credentials_configured": true,
  "client_type": "web",
  "token_present": true,
  "token_expired": false,
  "has_refresh_token": true,
  "scopes": ["https://www.googleapis.com/auth/drive.readonly"],
  "error": null,
  "drive_mode": "gdrive",
  "redirect_uri": "http://127.0.0.1:8000/auth/google/callback",
  "configured_folder_id": null,
  "configured_folder_name": "Nimbus_RAG_Test"
}
```

**`GET /drive/folders`**:

```json
{
  "count": 2,
  "parent_id": null,
  "folders": [
    {
      "id": "1AbCdEfGhIjKlMnOpQr",
      "name": "Nimbus_RAG_Test",
      "parents": ["0AA1234567890"],
      "modified_time": "2026-12-29T18:00:00.000Z"
    },
    {
      "id": "1ZyXwVuTsRqPoNmLkJi",
      "name": "Policies",
      "parents": ["1AbCdEfGhIjKlMnOpQr"],
      "modified_time": "2026-12-29T18:02:00.000Z"
    }
  ]
}
```

**`POST /sync-drive` (selective folder sync request body):**

```json
{
  "force_full": false,
  "run_in_background": false,
  "folder_ids": ["1ZyXwVuTsRqPoNmLkJi"],
  "source": "gdrive"
}
```

*(Selective sync preserves all documents outside the selected `folder_ids` — the deletion sweep runs only during full-root syncs.)*

---

## 6. Example API Responses & Error Handling

### 6.1 Health Check (`GET /health`, local `AUTH_REQUIRED=false` — actual output)

```json
{
  "status": "ok",
  "auth_required": false,
  "drive_mode": "local",
  "vector_backend": "faiss",
  "embedding_provider": "sentence_transformers",
  "embedding_model": "all-MiniLM-L6-v2",
  "llm_provider": "extractive",
  "sync_version": 1,
  "indexed_chunks": 73,
  "cache": {
    "enabled": true,
    "size": 0,
    "max_size": 256,
    "ttl_seconds": 300,
    "hits": 0,
    "misses": 0
  }
}
```

### 6.2 Document Listing (`GET /documents`, excerpt — actual output)

```json
{
  "count": 16,
  "documents": [
    {
      "doc_id": "gdrive_002",
      "owner_id": "default",
      "file_name": "Copy of security steps FINAL(2).txt",
      "folder_path": "Archive",
      "mime_type": "text/plain",
      "source": "gdrive",
      "size_bytes": 360,
      "status": "skipped_duplicate",
      "status_reason": "Duplicate content of doc_id=gdrive_022",
      "access_level": "public",
      "is_archived": 1,
      "is_duplicate": 1,
      "duplicate_of_doc_id": "gdrive_022",
      "used_ocr": 0,
      "injection_detected": 0,
      "chunk_count": 0,
      "version": 1,
      "trashed": 0
    }
  ]
}
```

### 6.3 Error Handling Examples (actual captured responses)

| Scenario | HTTP Status | Response Body |
| :--- | :---: | :--- |
| Invalid Drive folder/file ID (`GET /drive/folders?parent_id=../bad`) | `400` | `{"detail": "Invalid Google Drive parent_id: must match [A-Za-z0-9_-]{1,128}."}` |
| Missing/expired session (`AUTH_REQUIRED=true`, `GET /documents`) | `401` | `{"detail": "Authentication required. Please sign in."}` |
| Non-admin clearing shared cache (`AUTH_REQUIRED=true`, `POST /cache/clear`) | `403` | `{"detail": "Admin privileges are required to clear the shared query cache."}` |
| Deleting unknown document (`DELETE /documents/nonexistent_doc_id`) | `404` | `{"detail": "Document 'nonexistent_doc_id' not found."}` |
| Empty query (`POST /ask` with `{"query": ""}`) | `422` | `{"detail": [{"type": "string_too_short", "loc": ["body", "query"], "msg": "String should have at least 1 character", "input": "", "ctx": {"min_length": 1}}]}` |
| Rate limit exceeded (`POST /auth/login`) | `429` *(+ `Retry-After: 60`)* | `{"detail": "Too many requests. Please slow down and try again."}` |
| Upstream Google Drive API unreachable (`GET /drive/folders`) | `502` | `{"detail": "Failed to list Google Drive folders."}` |
