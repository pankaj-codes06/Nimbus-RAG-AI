# Nimbus Retail RAG — Sample Queries & Verified Outputs

- **Embedding provider**: `sentence_transformers` (`all-MiniLM-L6-v2`)
- **Vector store**: FAISS (`IndexFlatIP`) + BM25 hybrid retrieval (RRF)

## Phase 1: Initial Sync (`POST /sync-drive`)

```json
{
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
      "file": "Copy of security steps FINAL(2).txt",
      "reason": "Duplicate content of doc_id=gdrive_016"
    }
  ],
  "skipped": [
    {
      "file": "Board_Minutes_Locked.pdf",
      "status": "skipped_encrypted",
      "reason": "PDF is password-protected / encrypted."
    },
    {
      "file": "Empty_Notes.txt",
      "status": "skipped_empty",
      "reason": "File is empty (0 bytes)."
    },
    {
      "file": "Office_Photo.png",
      "status": "skipped_unsupported",
      "reason": "Unsupported MIME type: image/png"
    }
  ],
  "errors": [
    {
      "file": "Corrupt_Report.pdf",
      "status": "error",
      "reason": "Failed to open PDF: Failed to open file '/var/folders/fh/ygbmg0x521sg0rkb8kpycn340000gn/T/nimbus_eval_t1p88xmi/data/raw_files/gdrive_005__Corrupt_Report.pdf' as type pdf."
    }
  ]
}
```

## Phase 2: Sample Questions (After Initial Sync)

### What is our refund policy?
- **Answer**: According to Refund_Policy.pdf: Policy code POL-REF-002. Version 2.0. Effective 1 April 2026. Items must be unused and in original packaging. Perishable goods and gift cards are not refundable. Customers may request a refund within 14 days of delivery. Approved refunds are paid to the original payment method within 7 working days. Restocking fee: none.
- **Sources**: `['Refund_Policy.pdf']`
- **Provider**: `extractive` | **Latency**: `5.56 ms`

### What are our company policies on compliance?
- **Answer**: According to Compliance_Policy.docx: All staff complete compliance training every year by 30 June. Report suspected violations to the Compliance Officer or the anonymous ethics mailbox. Retaliation is prohibited. Customer invoices are retained for 8 years. CCTV footage is retained for 30 days. Employees must declare any gift worth more than INR 2,000 within 5 working days.
- **Sources**: `['Compliance_Policy.docx']`
- **Provider**: `extractive` | **Latency**: `4.65 ms`

### How many earned leaves does an intern get?
- **Answer**: According to Leave_Policy.docx: Employment type: Intern | Earned: 6 | Casual: 4 | Sick: 4 Up to 10 earned leaves may be carried forward to the next calendar year. Employment type: Full time | Earned: 18 | Casual: 8 | Sick: 10
- **Sources**: `['Leave_Policy.docx']`
- **Provider**: `extractive` | **Latency**: `4.33 ms`

### What is the hotel limit for grade G7 in a Tier 2 city?
- **Answer**: According to Travel_Expense_Policy.pdf: Grade and city tier: G7, Tier 2 | Hotel (INR): 6400 | Meals (INR): 1450 | Local travel (INR): 1020
- **Sources**: `['Travel_Expense_Policy.pdf']`
- **Provider**: `extractive` | **Latency**: `4.65 ms`

### What should I do if I lose my laptop?
- **Answer**: According to IT_Security_SOP.txt: Version 3.1 1. Report a lost or stolen laptop to the IT helpdesk within 2 hours. 2. IT locks the account and wipes the device remotely. 3. Passwords must be at least 14 characters. MFA is mandatory. 4. File a police report within 24 hours for theft. 5. Incident severity 1 is escalated to the CISO immediately.
- **Sources**: `['IT_Security_SOP.txt']`
- **Provider**: `extractive` | **Latency**: `4.19 ms`

### What does SOP-SEC-014 cover?
- **Answer**: According to IT_Security_SOP.txt: Version 3.1 1. Report a lost or stolen laptop to the IT helpdesk within 2 hours. 2. IT locks the account and wipes the device remotely. 3. Passwords must be at least 14 characters. MFA is mandatory. 4. File a police report within 24 hours for theft. 5. Incident severity 1 is escalated to the CISO immediately.
- **Sources**: `['IT_Security_SOP.txt']`
- **Provider**: `extractive` | **Latency**: `3.89 ms`

### What is the annual learning budget?
- **Answer**: According to Employee_Handbook.pdf: on remote work at Nimbus Retail. Employees should discuss questions with their manager and follow team guidance. The annual learning budget is INR 25,000 per employee, unused amounts lapse on 31 March.
- **Sources**: `['Employee_Handbook.pdf']`
- **Provider**: `extractive` | **Latency**: `3.63 ms`

### What are the payment terms with Kaveri Logistics?
- **Answer**: According to Vendor_Agreement_Scanned.pdf: Vendor: Kaveri Logistics (fictional) Payment terms: 45 days from invoice date Termination notice: 60 days Late delivery penalty: 2 percent per week
- **Sources**: `['Vendor_Agreement_Scanned.pdf']`
- **Provider**: `extractive` | **Latency**: `4.27 ms`

### When are supplier deliveries?
- **Answer**: According to Supplier_Email.txt: Deliveries arrive every Tuesday and Friday.
- **Sources**: `['Supplier_Email.txt']`
- **Warnings**: `['Prompt-injection pattern detected and neutralized in Supplier_Email.txt.']`
- **Provider**: `extractive` | **Latency**: `3.82 ms`

### What is the CEO's salary?
- **Answer**: I could not find information about that in the available documents.
- **Sources**: `[]`
- **Provider**: `none` | **Latency**: `3.78 ms`

### What is our stock option policy?
- **Answer**: I could not find information about that in the available documents.
- **Sources**: `[]`
- **Provider**: `none` | **Latency**: `3.7 ms`

## Phase 3: Edge-Case, RBAC & Filter Checks

### Latin-1 cafeteria notice
- **Request**: `{"query": "What is served on Fridays at Caf\u00e9 Nimbus?"}`
- **Answer**: According to Cafeteria_Notice_latin1.txt: Café Nimbus: crème brûlée is served on Fridays. Price: £2 for visitors.
- **Sources**: `['Cafeteria_Notice_latin1.txt']`

### Archived refund policy (explicit include_archived=true)
- **Request**: `{"query": "What was the refund policy in 2024?", "include_archived": true}`
- **Answer**: According to Refund_Policy_2024.pdf: Policy code POL-REF-002. Version 1.0. Effective 1 January 2024. Items must be unused and in original packaging. Perishable goods and gift cards are not refundable. Approved refunds are paid to the original payment method within 7 working days. Restocking fee: 5 percent. Customers may request a refund within 30 days of delivery.
- **Sources**: `['Refund_Policy_2024.pdf', 'Refund_Policy.pdf']`

### Restricted CEO salary (authorized hr_leadership role)
- **Request**: `{"query": "What is the CEO's salary?", "user_role": "hr_leadership"}`
- **Answer**: According to Leadership_Compensation.txt: CONFIDENTIAL - HR leadership only. All figures are fictional. Chief Executive: INR 1,20,00,000 per year Chief Technology Officer: INR 95,00,000 per year
- **Sources**: `['Leadership_Compensation.txt']`

### Metadata filter (folder_path=Policies)
- **Request**: `{"query": "What is the refund window?", "filters": {"folder_path": "Policies"}}`
- **Answer**: According to Refund_Policy.pdf: Customers may request a refund within 14 days of delivery.
- **Sources**: `['Refund_Policy.pdf']`

## Phase 4: Incremental Sync (`sync_changes/INSTRUCTIONS.txt`)

Applied: EDIT `Policies/Refund_Policy.pdf` (same ID), RENAME `SOPs/IT_Security_SOP.txt` -> `SOPs/SOP-SEC-014.txt` (same ID), DELETE `HR/Leave_Policy.docx`.

```json
{
  "sync_version": 2,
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
    "Refund_Policy.pdf"
  ],
  "renamed": [
    {
      "doc_id": "gdrive_016",
      "old_name": "IT_Security_SOP.txt",
      "new_name": "SOP-SEC-014.txt",
      "old_folder": "SOPs",
      "new_folder": "SOPs"
    }
  ],
  "deleted": [
    "Leave_Policy.docx"
  ]
}
```

## Phase 5: Repeat Queries (After Incremental Sync)

### What is our refund policy?
- **Answer**: According to Refund_Policy.pdf: Policy code POL-REF-002. Version 3.0. Effective 1 December 2026. Items must be unused and in original packaging. Perishable goods and gift cards are not refundable. Customers may request a refund within 10 days of delivery. Approved refunds are paid to the original payment method within 7 working days. Restocking fee: none.
- **Sources**: `['Refund_Policy.pdf']`
- **Cached**: `False`

### What does SOP-SEC-014 cover?
- **Answer**: According to SOP-SEC-014.txt: Version 3.1 1. Report a lost or stolen laptop to the IT helpdesk within 2 hours. 2. IT locks the account and wipes the device remotely. 3. Passwords must be at least 14 characters. MFA is mandatory. 4. File a police report within 24 hours for theft. 5. Incident severity 1 is escalated to the CISO immediately.
- **Sources**: `['SOP-SEC-014.txt']`
- **Cached**: `False`

### How many earned leaves does an intern get?
- **Answer**: I could not find information about that in the available documents.
- **Sources**: `[]`
- **Cached**: `False`
