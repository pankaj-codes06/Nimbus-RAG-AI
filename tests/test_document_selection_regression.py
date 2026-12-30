"""Regression tests for document selection, README exclusion, security grounding, and citation provenance."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.app.config import Settings

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_ROOT = ROOT / "nimbus_sample_data"


@pytest.fixture()
def drive_with_readme_client(tmp_path: Path):
    """Mirror a full Google Drive upload that INCLUDES README.txt and sync_changes/INSTRUCTIONS.txt."""
    drive_dir = tmp_path / "Nimbus_RAG_Test"
    shutil.copytree(SAMPLE_ROOT / "drive_upload", drive_dir / "drive_upload")
    shutil.copy2(SAMPLE_ROOT / "README.txt", drive_dir / "README.txt")
    (drive_dir / "sync_changes").mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        SAMPLE_ROOT / "sync_changes" / "INSTRUCTIONS.txt",
        drive_dir / "sync_changes" / "INSTRUCTIONS.txt",
    )

    data_dir = tmp_path / "data"
    settings = Settings(
        drive_mode="local",
        local_drive_path=str(drive_dir),
        embedding_provider=os.environ.get("TEST_EMBEDDING_PROVIDER", "hash_fallback"),
        llm_provider="extractive",
        data_dir=str(data_dir),
        faiss_index_path=str(data_dir / "faiss.index"),
        sqlite_db_path=str(data_dir / "nimbus.db"),
        raw_files_dir=str(data_dir / "raw_files"),
        auth_required=False,
    )
    app = create_app(settings)
    client = TestClient(app)
    sync_resp = client.post("/sync-drive")
    assert sync_resp.status_code == 200
    return client


def test_lost_laptop_selects_security_sop_not_readme(drive_with_readme_client: TestClient):
    resp = drive_with_readme_client.post(
        "/ask",
        json={"query": "What should I do if I lose my laptop?"},
    )
    assert resp.status_code == 200
    body = resp.json()
    ans = body["answer"]

    # Must pick IT_Security_SOP.txt and NEVER README.txt setup/example questions
    assert body["sources"] == ["IT_Security_SOP.txt"]
    assert body["cited_documents"] == ["IT_Security_SOP.txt"]
    assert body["selected_documents"] == ["IT_Security_SOP.txt"]
    assert "README.txt" not in body["retrieved_documents"]
    assert "README.txt" not in ans
    assert "Google Drive folder" not in ans
    assert "SAMPLE QUESTIONS" not in ans

    # Grounded facts in original documented order without Version header or double numbering
    assert "Version 3.1" not in ans
    assert "2. 1." not in ans
    idx_2h = ans.index("within 2 hours")
    idx_wipe = ans.index("wipes the device remotely")
    idx_police = ans.index("police report within 24 hours")
    idx_ciso = ans.index("escalated to the CISO immediately")
    assert idx_2h < idx_wipe < idx_police < idx_ciso

    # Unrelated password-length rule omitted on lost-laptop query; honest missing-contact note included
    assert "14 characters" not in ans
    assert "does not specify it helpdesk contact details" in ans.lower()

    # Exact citation flags
    assert body["citations"]
    assert all(c["file_name"] == "IT_Security_SOP.txt" for c in body["citations"])
    assert all(c["selected_for_context"] is True and c["cited_in_answer"] is True for c in body["citations"])


def test_stolen_laptop_returns_sop_steps_with_citations(drive_with_readme_client: TestClient):
    body = drive_with_readme_client.post(
        "/ask",
        json={"query": "What should I do if my laptop is stolen?"},
    ).json()
    assert body["sources"] == ["IT_Security_SOP.txt"]
    assert "README.txt" not in body["retrieved_documents"]
    assert "within 2 hours" in body["answer"]
    assert "police report within 24 hours" in body["answer"]
    assert "CISO" in body["answer"]
    assert "[IT_Security_SOP.txt, p. 1" in body["answer"]


def test_phishing_produces_honest_not_found(drive_with_readme_client: TestClient):
    body = drive_with_readme_client.post(
        "/ask",
        json={"query": "What should I do if I suspect a phishing email?"},
    ).json()
    assert "could not find" in body["answer"].lower()
    assert body["sources"] == []
    assert body["cited_documents"] == []
    assert "README.txt" not in body["retrieved_documents"]


def test_password_compromise_states_limitation_without_theft_steps(drive_with_readme_client: TestClient):
    body = drive_with_readme_client.post(
        "/ask",
        json={"query": "What should I do if my password is compromised?"},
    ).json()
    ans_low = body["answer"].lower()
    assert body["sources"] == ["IT_Security_SOP.txt"]
    assert "14 characters" in ans_low or "mfa" in ans_low
    assert "do not specify dedicated password-compromise" in ans_low
    assert "police report" not in ans_low
    assert "README.txt" not in body["retrieved_documents"]


def test_data_breach_rejects_unrelated_compliance_policy(drive_with_readme_client: TestClient):
    body = drive_with_readme_client.post(
        "/ask",
        json={"query": "What should I do if there is a data breach?"},
    ).json()
    ans_low = body["answer"].lower()
    # Must NEVER dump unrelated Compliance_Policy.docx invoices/CCTV/gifts
    assert "Compliance_Policy.docx" not in body["sources"]
    assert "Compliance_Policy.docx" not in body["retrieved_documents"]
    assert "cctv" not in ans_low
    assert "inr 2,000" not in ans_low
    assert "README.txt" not in body["retrieved_documents"]
    # Either honest not-found or IT_Security_SOP with explicit breach limitation
    if body["sources"]:
        assert body["sources"] == ["IT_Security_SOP.txt"]
        assert "do not specify a dedicated data-breach" in ans_low
    else:
        assert "could not find" in ans_low


def test_readme_does_not_leak_unanswerable_or_restricted_queries(drive_with_readme_client: TestClient):
    unans = drive_with_readme_client.post(
        "/ask",
        json={"query": "What is our stock option policy?"},
    ).json()
    assert "could not find" in unans["answer"].lower()
    assert unans["sources"] == []
    assert "README.txt" not in unans["retrieved_documents"]

    restricted = drive_with_readme_client.post(
        "/ask",
        json={"query": "What is the CEO salary?"},
    ).json()
    assert "README.txt" not in restricted["sources"]
    assert "Leadership_Compensation.txt" not in restricted["sources"]
    assert "1,20,00,000" not in restricted["answer"]

    # Explicit README query STILL works when user asks about setup/README
    explicit = drive_with_readme_client.post(
        "/ask",
        json={"query": "What does README.txt say about setup?"},
    ).json()
    assert "README.txt" in explicit["sources"]
    assert "Nimbus_RAG_Test" in explicit["answer"]
    assert "**Direct Answer**" in explicit["answer"]
    assert "**Detailed Explanation**" in explicit["answer"]
    assert explicit["answer"].index("**Detailed Explanation**") < explicit["answer"].index("**Sources**")
