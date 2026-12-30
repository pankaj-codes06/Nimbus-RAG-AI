"""FAISS vector store (default) + optional OpenSearch backend adapter."""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

import numpy as np

from backend.app.models import DocumentChunk

logger = logging.getLogger(__name__)


class FAISSStore:
    """Persistent FAISS IndexFlatIP store (cosine similarity on L2-normalized vectors)."""

    def __init__(self, index_path: str, dimension: int = 384) -> None:
        self.index_path = Path(index_path)
        self.meta_path = self.index_path.with_suffix(".ids.json")
        self.dimension = dimension
        self._lock = threading.RLock()
        self._index: Any = None
        self._chunk_ids: list[str] = []
        self._id_to_pos: dict[str, int] = {}

    def _new_index(self, dim: int):
        import faiss

        return faiss.IndexFlatIP(dim)

    def load(self) -> bool:
        import faiss

        with self._lock:
            if not self.index_path.exists() or not self.meta_path.exists():
                self._index = self._new_index(self.dimension)
                self._chunk_ids = []
                self._id_to_pos = {}
                return False
            try:
                index = faiss.read_index(str(self.index_path))
                chunk_ids = json.loads(self.meta_path.read_text(encoding="utf-8"))
                if not isinstance(chunk_ids, list) or int(index.ntotal) != len(chunk_ids):
                    raise ValueError(
                        f"FAISS vector count ({index.ntotal}) != metadata IDs ({len(chunk_ids) if isinstance(chunk_ids, list) else 'invalid'})"
                    )
                self._index = index
                self.dimension = int(index.d)
                self._chunk_ids = [str(cid) for cid in chunk_ids]
                self._id_to_pos = {cid: i for i, cid in enumerate(self._chunk_ids)}
                return True
            except Exception as exc:
                logger.warning(
                    "Persisted FAISS index is corrupted or unreadable (%s); starting empty for rebuild.",
                    exc,
                )
                self._index = self._new_index(self.dimension)
                self._chunk_ids = []
                self._id_to_pos = {}
                return False

    @property
    def chunk_ids(self) -> list[str]:
        with self._lock:
            return list(self._chunk_ids)

    def rebuild(self, chunk_ids: list[str], embeddings: np.ndarray) -> None:
        with self._lock:
            if embeddings.size == 0 or not chunk_ids:
                self._index = self._new_index(self.dimension)
                self._chunk_ids = []
                self._id_to_pos = {}
            else:
                dim = int(embeddings.shape[1])
                self.dimension = dim
                index = self._new_index(dim)
                index.add(np.ascontiguousarray(embeddings, dtype=np.float32))
                self._index = index
                self._chunk_ids = list(chunk_ids)
                self._id_to_pos = {cid: i for i, cid in enumerate(self._chunk_ids)}
            self.save()

    def save(self) -> None:
        import faiss

        with self._lock:
            self.index_path.parent.mkdir(parents=True, exist_ok=True)
            if self._index is None:
                self._index = self._new_index(self.dimension)
            tmp_index = self.index_path.with_suffix(self.index_path.suffix + ".tmp")
            tmp_meta = self.meta_path.with_suffix(self.meta_path.suffix + ".tmp")
            try:
                faiss.write_index(self._index, str(tmp_index))
                tmp_meta.write_text(json.dumps(self._chunk_ids), encoding="utf-8")
                os.replace(tmp_index, self.index_path)
                os.replace(tmp_meta, self.meta_path)
            except Exception:
                tmp_index.unlink(missing_ok=True)
                tmp_meta.unlink(missing_ok=True)
                raise

    @property
    def size(self) -> int:
        with self._lock:
            return len(self._chunk_ids)

    def search(
        self,
        query_vector: np.ndarray,
        top_k: int = 20,
    ) -> list[tuple[str, float]]:
        with self._lock:
            if self._index is None or self._index.ntotal == 0:
                return []
            q = np.ascontiguousarray(query_vector.reshape(1, -1), dtype=np.float32)
            if q.shape[1] != int(self._index.d):
                raise ValueError(
                    f"Query embedding dimension ({q.shape[1]}) does not match FAISS index dimension ({self._index.d})."
                )
            k = min(top_k, int(self._index.ntotal))
            scores, indices = self._index.search(q, k)
            out: list[tuple[str, float]] = []
            for score, idx in zip(scores[0], indices[0]):
                if idx < 0 or idx >= len(self._chunk_ids):
                    continue
                out.append((self._chunk_ids[int(idx)], float(score)))
            return out


class OpenSearchStore:
    """Optional OpenSearch kNN + BM25 backend adapter (requires opensearch-py)."""

    def __init__(
        self,
        host: str = "localhost",
        port: int = 9200,
        index_name: str = "nimbus_rag_chunks",
        dimension: int = 384,
        use_ssl: bool = False,
        username: str = "",
        password: str = "",
    ) -> None:
        self.host = host
        self.port = port
        self.index_name = index_name
        self.dimension = dimension
        self.use_ssl = use_ssl
        self.username = username
        self.password = password
        self._client = None

    def _get_client(self):
        if self._client is None:
            from opensearchpy import OpenSearch

            auth = (self.username, self.password) if self.username else None
            self._client = OpenSearch(
                hosts=[{"host": self.host, "port": self.port}],
                http_auth=auth,
                use_ssl=self.use_ssl,
                verify_certs=False,
            )
        return self._client

    def ensure_index(self) -> None:
        client = self._get_client()
        if client.indices.exists(index=self.index_name):
            return
        body = {
            "settings": {"index": {"knn": True}},
            "mappings": {
                "properties": {
                    "chunk_id": {"type": "keyword"},
                    "doc_id": {"type": "keyword"},
                    "file_name": {"type": "keyword"},
                    "folder_path": {"type": "keyword"},
                    "source": {"type": "keyword"},
                    "access_level": {"type": "keyword"},
                    "is_archived": {"type": "boolean"},
                    "text": {"type": "text"},
                    "embedding": {
                        "type": "knn_vector",
                        "dimension": self.dimension,
                        "method": {"name": "hnsw", "space_type": "cosinesimil"},
                    },
                }
            },
        }
        client.indices.create(index=self.index_name, body=body)

    def index_chunks(self, chunks: list[DocumentChunk], embeddings: np.ndarray) -> None:
        from opensearchpy.helpers import bulk

        self.ensure_index()
        client = self._get_client()
        actions = []
        for chunk, vec in zip(chunks, embeddings):
            doc = chunk.to_dict()
            doc["embedding"] = vec.tolist()
            actions.append(
                {
                    "_index": self.index_name,
                    "_id": chunk.chunk_id,
                    "_source": doc,
                }
            )
        if actions:
            bulk(client, actions)
            client.indices.refresh(index=self.index_name)

    def delete_by_doc_id(self, doc_id: str) -> None:
        client = self._get_client()
        if not client.indices.exists(index=self.index_name):
            return
        client.delete_by_query(
            index=self.index_name,
            body={"query": {"term": {"doc_id": doc_id}}},
            refresh=True,
        )
