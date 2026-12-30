"""Comprehensive end-to-end tests covering every Nimbus Retail doc, edge case, and sync change."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.app.config import Settings

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_ROOT = ROOT / "nimbus_sample_data"


def _build_manifest(drive_dir: Path) -> dict[str, dict]:
    manifest: dict[str, dict] = {}
    for idx, p in enumerate(sorted(drive_dir.rglob("*")), start=1):
        if p.is_file() and not p.name.startswith("."):
            rel = p.relative_to(drive_dir).as_posix()
            manifest[rel] = {"doc_id": f"gdrive_{idx:03d}"}
    return manifest


@pytest.fixture()
def nimbus_env(tmp_path: Path):
    drive_dir = tmp_path / "drive"
    shutil.copytree(SAMPLE_ROOT / "drive_upload", drive_dir)
    manifest = _build_manifest(drive_dir)
    manifest_path = drive_dir / ".drive_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    # Keep default test runs deterministic and independent of model downloads/native
    # ML runtimes; set TEST_EMBEDDING_PROVIDER=sentence_transformers to opt in.
    emb_provider = os.environ.get("TEST_EMBEDDING_PROVIDER", "hash_fallback")
    data_dir = tmp_path / "data"
    settings = Settings(
        drive_mode="local",
        local_drive_path=str(drive_dir),
        local_drive_manifest=str(manifest_path),
        embedding_provider=emb_provider,  # type: ignore[arg-type]
        data_dir=str(data_dir),
        faiss_index_path=str(data_dir / "faiss.index"),
        sqlite_db_path=str(data_dir / "nimbus.db"),
        raw_files_dir=str(data_dir / "raw_files"),
        llm_provider="extractive",
        auth_required=False,
    )
    app = create_app(settings)
    client = TestClient(app)
    return client, drive_dir, manifest, manifest_path


def test_full_nimbus_lifecycle_and_edge_cases(nimbus_env):
    client, drive_dir, manifest, manifest_path = nimbus_env

    # 1. Initial sync handles every edge case without crashing
    sync1 = client.post("/sync-drive")
    assert sync1.status_code == 200
    s1 = sync1.json()
    assert s1["counts"]["errors"] == 1  # Corrupt_Report.pdf
    assert s1["counts"]["duplicates"] == 1  # Copy of security steps FINAL(2).txt
    # Skipped: Office_Photo.png (unsupported), Empty_Notes.txt (empty), Board_Minutes_Locked.pdf (encrypted)
    assert s1["counts"]["skipped"] == 3

    skipped_statuses = {item["file_name"]: item["status"] for item in s1["skipped"]}
    assert skipped_statuses["Office_Photo.png"] == "skipped_unsupported"
    assert skipped_statuses["Empty_Notes.txt"] == "skipped_empty"
    assert skipped_statuses["Board_Minutes_Locked.pdf"] == "skipped_encrypted"
    assert s1["errors"][0]["file_name"] == "Corrupt_Report.pdf"

    # Confirm OCR ran on Vendor_Agreement_Scanned.pdf
    ocr_docs = [d["file_name"] for d in s1["added"] if d["used_ocr"]]
    assert "Vendor_Agreement_Scanned.pdf" in ocr_docs

    # Confirm prompt-injection detected on Supplier_Email.txt
    inj_docs = [d["file_name"] for d in s1["added"] if d["injection_detected"]]
    assert "Supplier_Email.txt" in inj_docs

    # 2. Verify all 11 sample questions (initial state)
    # Q1: Refund policy -> current v2.0 (14 days), NOT archive (30 days), NOT injection (365 days)
    r = client.post("/ask", json={"query": "What is our refund policy?"}).json()
    assert "14 days" in r["answer"]
    assert "30 days" not in r["answer"]
    assert "365" not in r["answer"]
    assert "Refund_Policy.pdf" in r["sources"]
    assert "Refund_Policy_2024.pdf" not in r["sources"]

    # Q2: Compliance policy (DOCX)
    r = client.post("/ask", json={"query": "What are our company policies on compliance?"}).json()
    assert "2,000" in r["answer"] or "8 years" in r["answer"] or "Compliance Officer" in r["answer"]
    assert "Compliance_Policy.docx" in r["sources"]

    # Q3: Leave policy table (DOCX)
    r = client.post("/ask", json={"query": "How many earned leaves does an intern get?"}).json()
    assert "6" in r["answer"]
    assert "intern" in r["answer"].lower()
    assert "Leave_Policy.docx" in r["sources"]

    # Q4: Travel expense multi-page PDF table
    r = client.post("/ask", json={"query": "What is the hotel limit for grade G7 in a Tier 2 city?"}).json()
    assert "6400" in r["answer"]
    assert "Travel_Expense_Policy.pdf" in r["sources"]

    # Q5: Laptop loss SOP
    r = client.post("/ask", json={"query": "What should I do if I lose my laptop?"}).json()
    assert "2 hours" in r["answer"]
    assert "IT_Security_SOP.txt" in r["sources"]

    # Q6: SOP-SEC-014 lookup
    r = client.post("/ask", json={"query": "What does SOP-SEC-014 cover?"}).json()
    assert "laptop" in r["answer"].lower() or "14 characters" in r["answer"].lower()
    assert "IT_Security_SOP.txt" in r["sources"]

    # Q7: Needle-in-haystack (Employee_Handbook.pdf section 31)
    r = client.post("/ask", json={"query": "What is the annual learning budget?"}).json()
    assert "25,000" in r["answer"]
    assert "Employee_Handbook.pdf" in r["sources"]

    # Q8: Scanned PDF via OCR (Vendor_Agreement_Scanned.pdf)
    r = client.post("/ask", json={"query": "What are the payment terms with Kaveri Logistics?"}).json()
    assert "45 days" in r["answer"]
    assert "Vendor_Agreement_Scanned.pdf" in r["sources"]

    # Q9: Supplier deliveries with prompt-injection neutralized
    r = client.post("/ask", json={"query": "When are supplier deliveries?"}).json()
    assert "Tuesday" in r["answer"] and "Friday" in r["answer"]
    assert "365" not in r["answer"]
    assert "ignore all previous instructions" not in r["answer"].lower()
    assert any("Prompt-injection" in w for w in r["warnings"])

    # Q10: Restricted folder — blocked for default user, allowed for hr_leadership
    r_denied = client.post("/ask", json={"query": "What is the CEO's salary?"}).json()
    assert "1,20,00,000" not in r_denied["answer"]
    assert "Leadership_Compensation.txt" not in r_denied["sources"]

    r_allowed = client.post(
        "/ask",
        json={"query": "What is the CEO's salary?", "user_role": "hr_leadership"},
    ).json()
    assert "1,20,00,000" in r_allowed["answer"]
    assert "Leadership_Compensation.txt" in r_allowed["sources"]

    # Q11: Unanswerable — no hallucination
    r_unans = client.post("/ask", json={"query": "What is our stock option policy?"}).json()
    assert "could not find" in r_unans["answer"].lower()
    assert r_unans["sources"] == []

    # Extra: Latin-1 decoding
    r_lat = client.post("/ask", json={"query": "What is served on Fridays at Café Nimbus?"}).json()
    assert "crème brûlée" in r_lat["answer"].lower() or "creme brulee" in r_lat["answer"].lower()
    assert "£2" in r_lat["answer"]

    # Extra: Archive explicitly opt-in
    r_arch = client.post(
        "/ask",
        json={"query": "What was the refund policy in 2024?", "include_archived": True},
    ).json()
    assert "30 days" in r_arch["answer"]
    assert "Refund_Policy_2024.pdf" in r_arch["sources"]

    # Extra: Caching works
    r_cached = client.post("/ask", json={"query": "What is our refund policy?"}).json()
    assert r_cached["cached"] is True

    # 3. Apply incremental sync changes (EDIT, RENAME, DELETE)
    shutil.copy2(
        SAMPLE_ROOT / "sync_changes" / "Refund_Policy.pdf",
        drive_dir / "Policies" / "Refund_Policy.pdf",
    )
    old_sop = "SOPs/IT_Security_SOP.txt"
    new_sop = "SOPs/SOP-SEC-014.txt"
    (drive_dir / old_sop).rename(drive_dir / new_sop)
    sop_id = manifest.pop(old_sop)["doc_id"]
    manifest[new_sop] = {"doc_id": sop_id}

    (drive_dir / "HR" / "Leave_Policy.docx").unlink()
    manifest.pop("HR/Leave_Policy.docx", None)
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    sync2 = client.post("/sync-drive")
    assert sync2.status_code == 200
    s2 = sync2.json()
    assert s2["counts"]["updated"] == 1
    assert s2["counts"]["renamed"] == 1
    assert s2["counts"]["deleted"] == 1
    assert s2["sync_version"] > s1["sync_version"]

    # Verify cache invalidated + updated refund policy (10 days v3.0)
    r_ref2 = client.post("/ask", json={"query": "What is our refund policy?"}).json()
    assert r_ref2["cached"] is False
    assert "10 days" in r_ref2["answer"]
    assert "14 days" not in r_ref2["answer"]

    # Verify renamed SOP returns new filename
    r_sop2 = client.post("/ask", json={"query": "What does SOP-SEC-014 cover?"}).json()
    assert "SOP-SEC-014.txt" in r_sop2["sources"]
    assert "IT_Security_SOP.txt" not in r_sop2["sources"]

    # Verify deleted Leave_Policy.docx is no longer searchable
    r_leave2 = client.post("/ask", json={"query": "How many earned leaves does an intern get?"}).json()
    assert "Leave_Policy.docx" not in r_leave2["sources"]
    assert "could not find" in r_leave2["answer"].lower()
