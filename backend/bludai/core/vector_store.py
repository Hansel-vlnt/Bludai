import hashlib
import os
import glob
from pathlib import Path
from typing import List, Dict, Any, Optional
import chromadb
from chromadb.utils import embedding_functions

# Vector store storage directory (isolated and ignored)
VECTOR_DB_DIR = os.path.join(os.path.expanduser("~"), ".bludai_vectors")

# Extensions to index for semantic code search
SUPPORTED_EXTENSIONS = {
    ".py": "python",
    ".jsx": "javascript",
    ".js": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".css": "css",
    ".html": "html",
    ".md": "markdown",
    ".json": "json",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".sql": "sql",
    ".txt": "text",
    ".sh": "bash",
    ".bat": "batch",
    ".ps1": "powershell",
}

# Directories and patterns to strictly ignore
IGNORED_PATTERNS = {
    ".git", ".venv", "env", "venv", "node_modules", "dist", "build",
    "__pycache__", ".cache", ".idea", ".vscode", "9router", "hermes-agent",
    "openclaw", ".bludai_history", "package-lock.json"
}

def collection_name_for_workspace(workspace_path: str) -> str:
    """Return a deterministic ChromaDB collection name scoped to a normalized workspace path."""
    norm = os.path.normcase(os.path.normpath(os.path.abspath(workspace_path)))
    digest = hashlib.sha1(norm.encode("utf-8")).hexdigest()[:10]
    return f"bludai_code_{digest}"


class VectorStoreManager:
    def __init__(self, persist_dir: str = VECTOR_DB_DIR):
        self.persist_dir = persist_dir
        os.makedirs(self.persist_dir, exist_ok=True)
        self._client = None
        self._embed_fn = None
        self._memory_coll = None
        self._memory_count_cache: Optional[int] = None

    @property
    def client(self):
        if self._client is None:
            self._client = chromadb.PersistentClient(path=self.persist_dir)
        return self._client

    @property
    def embed_fn(self):
        if self._embed_fn is None:
            self._embed_fn = embedding_functions.DefaultEmbeddingFunction()
        return self._embed_fn

    @property
    def memory_coll(self):
        if self._memory_coll is None:
            self._memory_coll = self.client.get_or_create_collection(
                name="bludai_semantic_memory",
                embedding_function=self.embed_fn,
                metadata={"hnsw:space": "cosine"},
            )
        return self._memory_coll

    def _has_persisted_store(self) -> bool:
        return os.path.exists(os.path.join(self.persist_dir, "chroma.sqlite3"))

    def _resolve_workspace_root(self, root_dir: Optional[str] = None) -> str:
        if root_dir:
            return os.path.normpath(os.path.abspath(root_dir))
        try:
            from bludai.core.workspace_manager import workspace_manager
            return os.path.normpath(os.path.abspath(workspace_manager.get_active_path()))
        except Exception:
            return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))

    def get_code_collection(self, root_dir: Optional[str] = None):
        """Return the workspace-scoped ChromaDB code collection."""
        target_root = self._resolve_workspace_root(root_dir)
        coll_name = collection_name_for_workspace(target_root)
        return self.client.get_or_create_collection(
            name=coll_name,
            embedding_function=self.embed_fn,
            metadata={"hnsw:space": "cosine"},
        )

    @property
    def code_coll(self):
        return self.get_code_collection()

    def _chunk_file(self, file_path: str, root_dir: str) -> List[Dict[str, Any]]:
        """Splits a source file into logical chunks with line number metadata."""
        chunks = []
        try:
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except Exception:
            return chunks

        if not lines:
            return chunks

        rel_path = os.path.relpath(file_path, root_dir).replace("\\", "/")
        ext = os.path.splitext(file_path)[1].lower()
        language = SUPPORTED_EXTENSIONS.get(ext, "text")

        chunk_size = 40  # ~40 lines per chunk
        overlap = 10     # 10 lines overlap for context continuity

        total_lines = len(lines)
        start = 0

        while start < total_lines:
            end = min(start + chunk_size, total_lines)
            chunk_lines = lines[start:end]
            chunk_text = "".join(chunk_lines).strip()

            if chunk_text:
                header = f"// File: {rel_path} (Lines {start + 1}-{end})\n"
                doc_text = header + chunk_text
                chunk_id = f"{rel_path}:{start + 1}-{end}"

                chunks.append({
                    "id": chunk_id,
                    "text": doc_text,
                    "metadata": {
                        "filepath": rel_path,
                        "start_line": start + 1,
                        "end_line": end,
                        "language": language
                    }
                })

            if end >= total_lines:
                break
            start += (chunk_size - overlap)

        return chunks

    def index_codebase(
        self,
        root_dir: Optional[str] = None,
        scan_dir: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Scans the workspace directory (or a subpath within it) and indexes code into the
        workspace-root-scoped ChromaDB collection, always clearing stale entries first.
        """
        from bludai.core.path_sanitizer import is_within_base

        workspace_root = self._resolve_workspace_root(root_dir)
        base_root = Path(workspace_root).resolve(strict=True)
        target_scan = os.path.normpath(os.path.abspath(scan_dir)) if scan_dir else workspace_root
        if not is_within_base(target_scan, base_root):
            raise ValueError(f"Scan directory '{target_scan}' is outside workspace root '{workspace_root}'.")

        coll_name = collection_name_for_workspace(workspace_root)

        all_chunks = []
        indexed_files = 0

        if os.path.isfile(target_scan):
            fname = os.path.basename(target_scan)
            ext = os.path.splitext(fname)[1].lower()
            if ext in SUPPORTED_EXTENSIONS and fname not in IGNORED_PATTERNS and not fname.startswith("."):
                chunks = self._chunk_file(target_scan, workspace_root)
                if chunks:
                    all_chunks.extend(chunks)
                    indexed_files += 1
        else:
            for root, dirs, files in os.walk(target_scan):
                # Prune ignored directories, hidden dirs, and symlinks/NTFS junctions
                dirs[:] = [
                    d for d in dirs
                    if d not in IGNORED_PATTERNS
                    and not d.startswith(".")
                    and is_within_base(os.path.join(root, d), base_root)
                ]

                for file in files:
                    ext = os.path.splitext(file)[1].lower()
                    if ext in SUPPORTED_EXTENSIONS and file not in IGNORED_PATTERNS and not file.startswith("."):
                        file_path = os.path.join(root, file)
                        if not is_within_base(file_path, base_root):
                            continue
                        chunks = self._chunk_file(file_path, workspace_root)
                        if chunks:
                            all_chunks.extend(chunks)
                            indexed_files += 1

        # Always clear and recreate this workspace's collection so deleted files never stay stale
        try:
            self.client.delete_collection(coll_name)
        except Exception:
            pass

        coll = self.client.get_or_create_collection(
            name=coll_name,
            embedding_function=self.embed_fn,
            metadata={"hnsw:space": "cosine"},
        )

        if not all_chunks:
            return {
                "status": "success",
                "files": 0,
                "chunks": 0,
                "root_dir": workspace_root,
                "collection": coll_name,
            }

        # Insert in batches of 100
        batch_size = 100
        total_chunks = len(all_chunks)
        for i in range(0, total_chunks, batch_size):
            batch = all_chunks[i:i + batch_size]
            coll.add(
                ids=[c["id"] for c in batch],
                documents=[c["text"] for c in batch],
                metadatas=[c["metadata"] for c in batch]
            )

        return {
            "status": "success",
            "files": indexed_files,
            "chunks": total_chunks,
            "root_dir": workspace_root,
            "collection": coll_name,
        }

    def search_code(self, query: str, n_results: int = 5, root_dir: Optional[str] = None) -> List[Dict[str, Any]]:
        """Performs semantic similarity search against the workspace-scoped codebase index."""
        coll = self.get_code_collection(root_dir)
        count = coll.count()
        if count == 0:
            return []

        results = coll.query(
            query_texts=[query],
            n_results=min(n_results, count)
        )

        formatted = []
        if results and "documents" in results and results["documents"]:
            docs = results["documents"][0]
            metas = results["metadatas"][0]
            ids = results["ids"][0]
            distances = results.get("distances", [[]])[0]

            for i in range(len(docs)):
                formatted.append({
                    "id": ids[i],
                    "filepath": metas[i].get("filepath"),
                    "start_line": metas[i].get("start_line"),
                    "end_line": metas[i].get("end_line"),
                    "language": metas[i].get("language"),
                    "content": docs[i],
                    "similarity": round(1.0 - (distances[i] if i < len(distances) else 0.0), 3)
                })

        return formatted

    def add_memory(self, content: str, category: str = "project_fact") -> str:
        """Stores a piece of semantic memory."""
        import uuid
        import datetime
        mem_id = f"mem_{uuid.uuid4().hex[:8]}"
        self.memory_coll.add(
            ids=[mem_id],
            documents=[content],
            metadatas=[{
                "category": category,
                "timestamp": datetime.datetime.now().isoformat()
            }]
        )
        self._memory_count_cache = None
        return mem_id

    def search_memory(self, query: str, n_results: int = 3) -> List[str]:
        """Queries semantic memory and returns matching facts/preferences."""
        if self._memory_coll is None and not self._has_persisted_store():
            return []

        if self._memory_count_cache is None:
            self._memory_count_cache = self.memory_coll.count()
        count = self._memory_count_cache
        if count == 0:
            return []

        results = self.memory_coll.query(
            query_texts=[query],
            n_results=min(n_results, count)
        )

        if results and "documents" in results and results["documents"]:
            return results["documents"][0]
        return []

    def get_stats(self, root_dir: Optional[str] = None) -> Dict[str, Any]:
        """Returns statistics about current workspace-scoped vector collections."""
        coll = self.get_code_collection(root_dir)
        return {
            "codebase_chunks": coll.count(),
            "collection": coll.name,
            "semantic_memories": self.memory_coll.count(),
            "storage_path": self.persist_dir
        }

vector_store = VectorStoreManager()
