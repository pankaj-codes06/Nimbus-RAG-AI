"""End-to-end evaluation script exercising nimbus_sample_data + sync_changes."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.api.main import create_app
from backend.app.config import Settings

SAMPLE_QUESTIONS = [
    "What is our refund policy?",
    "What are our company policies on compliance?",
    "How many earned leaves does an intern get?",
    "What is the hotel limit for grade G7 in a Tier 2 city?",
    "What should I do if I lose my laptop?",
    "What does SOP-SEC-014 cover?",
    "What is the annual learning budget?",
    "What are the payment terms with Kaveri Logistics?",
    "When are supplier deliveries?",
    "What is the CEO's salary?",
    "What is our stock option policy?",
]

EXTRA_CHECKS = [
    ("Latin-1 cafeteria notice", {"query": "What is served on Fridays at Café Nimbus?"}),
    (
        "Archived refund policy (explicit include_archived=true)",
        {"query": "What was the refund policy in 2024?", "include_archived": True},
    ),
    (
        "Restricted CEO salary (authorized hr_leadership role)",
        {"query": "What is the CEO's salary?", "user_role": "hr_leadership"},
    ),
    (
        "Metadata filter (folder_path=Policies)",
        {"query": "What is the refund window?", "filters": {"folder_path": "Policies"}},
    ),
]


def _build_initial_manifest(drive_dir: Path) -> dict[str, dict]:
    manifest: dict[str, dict] = {}
    idx = 1
    for p in sorted(drive_dir.rglob("*")):
        if p.is_file() and not p.name.startswith("."):
            rel = p.relative_to(drive_dir).as_posix()
            manifest[rel] = {"doc_id": f"gdrive_{idx:03d}"}
            idx += 1
    return manifest


def main(embedding_provider: str = "sentence_transformers") -> None:
    sample_root = ROOT / "nimbus_sample_data"
    with tempfile.TemporaryDirectory(prefix="nimbus_eval_") as tmp:
        tmp_path = Path(tmp)
        drive_dir = tmp_path / "drive"
        shutil.copytree(sample_root / "drive_upload", drive_dir)
        manifest = _build_initial_manifest(drive_dir)
        manifest_path = drive_dir / ".drive_manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        data_dir = tmp_path / "data"
        settings = Settings(
            drive_mode="local",
            local_drive_path=str(drive_dir),
            local_drive_manifest=str(manifest_path),
            embedding_provider=embedding_provider,  # type: ignore[arg-type]
            data_dir=str(data_dir),
            faiss_index_path=str(data_dir / "faiss.index"),
            sqlite_db_path=str(data_dir / "nimbus.db"),
            raw_files_dir=str(data_dir / "raw_files"),
            llm_provider="auto",
        )
        app = create_app(settings)
        client = TestClient(app)

        lines: list[str] = [
            "# Nimbus Retail RAG — Sample Queries & Verified Outputs",
            "",
            f"- **Embedding provider**: `{embedding_provider}` (`{settings.embedding_model}`)",
            f"- **Vector store**: FAISS (`IndexFlatIP`) + BM25 hybrid retrieval (RRF)",
            "",
            "## Phase 1: Initial Sync (`POST /sync-drive`)",
            "",
        ]

        sync1 = client.post("/sync-drive").json()
        print("=== SYNC 1 COUNTS ===", json.dumps(sync1["counts"], indent=2))
        lines.append("```json")
        lines.append(json.dumps({
            "sync_version": sync1["sync_version"],
            "total_remote_files": sync1["total_remote_files"],
            "total_indexed_chunks": sync1["total_indexed_chunks"],
            "counts": sync1["counts"],
            "duplicates": [{"file": d["file_name"], "reason": d["reason"]} for d in sync1["duplicates"]],
            "skipped": [{"file": s["file_name"], "status": s["status"], "reason": s["reason"]} for s in sync1["skipped"]],
            "errors": [{"file": e["file_name"], "status": e["status"], "reason": e["reason"]} for e in sync1["errors"]],
        }, indent=2))
        lines.append("```")
        lines.append("")
        lines.append("## Phase 2: Sample Questions (After Initial Sync)")
        lines.append("")

        for q in SAMPLE_QUESTIONS:
            r = client.post("/ask", json={"query": q}).json()
            print(f"\nQ: {q}\nA: {r['answer']}\nSources: {r['sources']} | Warnings: {r['warnings']}")
            lines.append(f"### {q}")
            lines.append(f"- **Answer**: {r['answer']}")
            lines.append(f"- **Sources**: `{r['sources']}`")
            if r["warnings"]:
                lines.append(f"- **Warnings**: `{r['warnings']}`")
            lines.append(f"- **Provider**: `{r['provider']}` | **Latency**: `{r['latency_ms']} ms`")
            lines.append("")

        lines.append("## Phase 3: Edge-Case, RBAC & Filter Checks")
        lines.append("")
        for label, payload in EXTRA_CHECKS:
            r = client.post("/ask", json=payload).json()
            print(f"\n[{label}]\nQ: {payload['query']}\nA: {r['answer']}\nSources: {r['sources']}")
            lines.append(f"### {label}")
            lines.append(f"- **Request**: `{json.dumps(payload)}`")
            lines.append(f"- **Answer**: {r['answer']}")
            lines.append(f"- **Sources**: `{r['sources']}`")
            lines.append("")

        # Verify cache hit
        cached_r = client.post("/ask", json={"query": "What is our refund policy?"}).json()
        print(f"\n[Cache Check] cached={cached_r['cached']} latency_ms={cached_r['latency_ms']}")

        # Apply sync_changes/INSTRUCTIONS.txt
        # 1. EDIT Policies/Refund_Policy.pdf (same doc_id)
        shutil.copy2(
            sample_root / "sync_changes" / "Refund_Policy.pdf",
            drive_dir / "Policies" / "Refund_Policy.pdf",
        )
        # 2. RENAME SOPs/IT_Security_SOP.txt -> SOPs/SOP-SEC-014.txt (same doc_id)
        old_sop_rel = "SOPs/IT_Security_SOP.txt"
        new_sop_rel = "SOPs/SOP-SEC-014.txt"
        (drive_dir / old_sop_rel).rename(drive_dir / new_sop_rel)
        sop_id = manifest.pop(old_sop_rel)["doc_id"]
        manifest[new_sop_rel] = {"doc_id": sop_id}
        # 3. DELETE HR/Leave_Policy.docx
        leave_rel = "HR/Leave_Policy.docx"
        (drive_dir / leave_rel).unlink()
        manifest.pop(leave_rel, None)
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        sync2 = client.post("/sync-drive").json()
        print("\n=== SYNC 2 (INCREMENTAL) COUNTS ===", json.dumps(sync2["counts"], indent=2))
        print("Updated:", [u["file_name"] for u in sync2["updated"]])
        print("Renamed:", sync2["renamed"])
        print("Deleted:", sync2["deleted"])

        lines.append("## Phase 4: Incremental Sync (`sync_changes/INSTRUCTIONS.txt`)")
        lines.append("")
        lines.append("Applied: EDIT `Policies/Refund_Policy.pdf` (same ID), RENAME `SOPs/IT_Security_SOP.txt` -> `SOPs/SOP-SEC-014.txt` (same ID), DELETE `HR/Leave_Policy.docx`.")
        lines.append("")
        lines.append("```json")
        lines.append(json.dumps({
            "sync_version": sync2["sync_version"],
            "counts": sync2["counts"],
            "updated": [u["file_name"] for u in sync2["updated"]],
            "renamed": sync2["renamed"],
            "deleted": [d["file_name"] for d in sync2["deleted"]],
        }, indent=2))
        lines.append("```")
        lines.append("")
        lines.append("## Phase 5: Repeat Queries (After Incremental Sync)")
        lines.append("")

        for q in [
            "What is our refund policy?",
            "What does SOP-SEC-014 cover?",
            "How many earned leaves does an intern get?",
        ]:
            r = client.post("/ask", json={"query": q}).json()
            print(f"\n[POST-SYNC] Q: {q}\nA: {r['answer']}\nSources: {r['sources']} | Cached: {r['cached']}")
            lines.append(f"### {q}")
            lines.append(f"- **Answer**: {r['answer']}")
            lines.append(f"- **Sources**: `{r['sources']}`")
            lines.append(f"- **Cached**: `{r['cached']}`")
            lines.append("")

        out_path = ROOT / "SAMPLE_QUERIES.md"
        out_path.write_text("\n".join(lines), encoding="utf-8")
        print(f"\nSaved {out_path}")


if __name__ == "__main__":
    provider = sys.argv[1] if len(sys.argv) > 1 else "sentence_transformers"
    main(provider)
