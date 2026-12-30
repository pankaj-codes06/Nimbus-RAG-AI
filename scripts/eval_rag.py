"""Repeatable RAG evaluation harness measuring retrieval IR metrics & answer faithfulness."""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

# Avoid macOS OpenMP dual-runtime crashes
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.api.answerer import AnswerGenerator, NOT_FOUND_MESSAGE
from backend.app.cache import QueryCache
from backend.app.config import Settings
from backend.app.db import StateDB
from backend.app.pipeline import SyncPipeline, build_connector
from backend.embedding.embedder import build_embedder
from backend.search.hybrid import HybridRetriever
from backend.search.vector_store import FAISSStore


def _dedup_doc_names(results) -> list[str]:
    seen: list[str] = []
    for r in results:
        if r.chunk.file_name not in seen:
            seen.append(r.chunk.file_name)
    return seen


def _precision_at_k(retrieved_docs: list[str], relevant: set[str], k: int) -> float:
    top = retrieved_docs[:k]
    if not top:
        return 0.0
    hits = sum(1 for d in top if d in relevant)
    return hits / len(top)


def _recall_at_k(retrieved_docs: list[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 1.0 if not retrieved_docs else 0.0
    hits = sum(1 for d in retrieved_docs[:k] if d in relevant)
    return hits / len(relevant)


def _mrr(retrieved_docs: list[str], relevant: set[str]) -> float:
    for idx, d in enumerate(retrieved_docs, start=1):
        if d in relevant:
            return 1.0 / idx
    return 0.0


def _ndcg_at_k(retrieved_docs: list[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 1.0 if not retrieved_docs else 0.0
    dcg = 0.0
    for idx, d in enumerate(retrieved_docs[:k], start=1):
        if d in relevant:
            dcg += 1.0 / math.log2(idx + 1)
    ideal_hits = min(len(relevant), k)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, ideal_hits + 1))
    return dcg / idcg if idcg > 0 else 0.0


def evaluate_dataset(dataset_path: Path, top_k: int = 5, label: str = "run") -> dict[str, Any]:
    cases = json.loads(dataset_path.read_text(encoding="utf-8"))
    sample_drive = ROOT / "nimbus_sample_data" / "drive_upload"

    with tempfile.TemporaryDirectory(prefix="nimbus_rag_eval_") as tmp:
        td = Path(tmp)
        drive_dir = td / "drive"
        shutil.copytree(sample_drive, drive_dir)
        data_dir = td / "data"

        settings = Settings(
            drive_mode="local",
            local_drive_path=str(drive_dir),
            embedding_provider="sentence_transformers",
            llm_provider="extractive",
            data_dir=str(data_dir),
            faiss_index_path=str(data_dir / "faiss.index"),
            sqlite_db_path=str(data_dir / "nimbus.db"),
            raw_files_dir=str(data_dir / "raw_files"),
            top_k=top_k,
        )
        db = StateDB(settings.sqlite_db_path)
        cache = QueryCache(enabled=False)
        connector = build_connector(settings)
        embedder = build_embedder(
            provider=settings.embedding_provider,
            model_name=settings.embedding_model,
            dimension=settings.embedding_dimension,
        )
        store = FAISSStore(settings.faiss_index_path, dimension=embedder.dimension)
        retriever = HybridRetriever(
            embedder=embedder,
            vector_store=store,
            rrf_k=settings.rrf_k,
            min_cosine_score=settings.min_cosine_score,
            min_term_coverage=settings.min_term_coverage,
            privileged_roles=settings.privileged_role_set,
        )
        pipeline = SyncPipeline(settings, db, connector, embedder, retriever, cache)
        pipeline.run_sync()
        answerer = AnswerGenerator(settings)

        # Warm up query encoder once so latency measurements reflect steady state
        retriever.search("warmup refund", top_k=top_k)

        per_case: list[dict[str, Any]] = []
        retrieval_latencies: list[float] = []
        total_latencies: list[float] = []

        for case in cases:
            query = case["query"]
            relevant = set(case["relevant_docs"])
            unanswerable = bool(case["unanswerable"])

            t0 = time.perf_counter()
            results, warnings = retriever.search(query=query, top_k=top_k)
            t1 = time.perf_counter()
            doc_chunks_map = {}
            for res in results:
                did = res.chunk.doc_id
                if did not in doc_chunks_map:
                    doc_chunks_map[did] = db.get_chunks_for_doc(did)
            answer, provider = answerer.generate(query, results, all_doc_chunks=doc_chunks_map)
            t2 = time.perf_counter()

            ret_ms = (t1 - t0) * 1000
            tot_ms = (t2 - t0) * 1000
            retrieval_latencies.append(ret_ms)
            total_latencies.append(tot_ms)

            retrieved_docs = _dedup_doc_names(results)
            ans_lower = answer.lower()

            if unanswerable:
                refused = (answer.strip() == NOT_FOUND_MESSAGE) or ("could not find" in ans_lower)
                no_forbidden = all(f.lower() not in ans_lower for f in case["forbidden_facts"])
                faithfulness = 1.0 if (refused and no_forbidden and not retrieved_docs) else 0.0
                prec = 1.0 if not retrieved_docs else 0.0
                rec = 1.0 if not retrieved_docs else 0.0
                mrr = 1.0 if not retrieved_docs else 0.0
                ndcg = 1.0 if not retrieved_docs else 0.0
                missing_facts: list[str] = []
            else:
                prec = _precision_at_k(retrieved_docs, relevant, top_k)
                rec = _recall_at_k(retrieved_docs, relevant, top_k)
                mrr = _mrr(retrieved_docs, relevant)
                ndcg = _ndcg_at_k(retrieved_docs, relevant, top_k)

                expected = case["expected_facts"]
                missing_facts = [f for f in expected if f.lower() not in ans_lower]
                fact_ratio = (len(expected) - len(missing_facts)) / len(expected) if expected else 1.0
                forbidden_hit = any(f.lower() in ans_lower for f in case["forbidden_facts"])
                faithfulness = 0.0 if forbidden_hit else fact_ratio

            per_case.append(
                {
                    "id": case["id"],
                    "category": case["category"],
                    "query": query,
                    "relevant_docs": case["relevant_docs"],
                    "retrieved_docs": retrieved_docs,
                    "precision_at_k": round(prec, 4),
                    "recall_at_k": round(rec, 4),
                    "mrr": round(mrr, 4),
                    "ndcg_at_k": round(ndcg, 4),
                    "faithfulness": round(faithfulness, 4),
                    "missing_facts": missing_facts,
                    "retrieval_ms": round(ret_ms, 2),
                    "total_ms": round(tot_ms, 2),
                    "answer_preview": answer[:220],
                    "citations_count": len(results),
                    "warnings": warnings,
                }
            )

        def avg(key: str, subset: list[dict[str, Any]] | None = None) -> float:
            rows = subset if subset is not None else per_case
            return round(sum(r[key] for r in rows) / len(rows), 4) if rows else 0.0

        categories: dict[str, dict[str, float]] = {}
        for cat in sorted({c["category"] for c in per_case}):
            sub = [r for r in per_case if r["category"] == cat]
            categories[cat] = {
                "count": len(sub),
                "precision_at_k": avg("precision_at_k", sub),
                "recall_at_k": avg("recall_at_k", sub),
                "mrr": avg("mrr", sub),
                "ndcg_at_k": avg("ndcg_at_k", sub),
                "faithfulness": avg("faithfulness", sub),
            }

        summary = {
            "label": label,
            "top_k": top_k,
            "total_cases": len(per_case),
            "overall": {
                "precision_at_k": avg("precision_at_k"),
                "recall_at_k": avg("recall_at_k"),
                "mrr": avg("mrr"),
                "ndcg_at_k": avg("ndcg_at_k"),
                "faithfulness": avg("faithfulness"),
                "avg_retrieval_ms": round(statistics.mean(retrieval_latencies), 2),
                "p95_retrieval_ms": round(sorted(retrieval_latencies)[int(len(retrieval_latencies) * 0.95) - 1], 2),
                "avg_total_ms": round(statistics.mean(total_latencies), 2),
                "p95_total_ms": round(sorted(total_latencies)[int(len(total_latencies) * 0.95) - 1], 2),
            },
            "by_category": categories,
            "cases": per_case,
        }
        return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default=str(ROOT / "tests" / "eval_dataset.json"))
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--label", default="eval")
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    report = evaluate_dataset(Path(args.dataset), top_k=args.top_k, label=args.label)
    if args.output:
        Path(args.output).write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"\n=== RAG EVAL: {report['label']} (K={report['top_k']}, N={report['total_cases']}) ===")
    print("OVERALL:", json.dumps(report["overall"], indent=2))
    print("\nBY CATEGORY:")
    for cat, metrics in report["by_category"].items():
        print(f"  {cat:15s}: {json.dumps(metrics)}")
    print("\nCASES WITH MISSING FACTS OR RECALL < 1.0:")
    for c in report["cases"]:
        if c["recall_at_k"] < 1.0 or c["faithfulness"] < 1.0:
            print(
                f"  - [{c['category']}] {c['id']}: recall={c['recall_at_k']} "
                f"faith={c['faithfulness']} retrieved={c['retrieved_docs']} "
                f"missing={c['missing_facts']}"
            )


if __name__ == "__main__":
    main()
