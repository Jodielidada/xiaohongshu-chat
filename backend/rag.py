# backend/rag.py
#
# Chunk + embed post content, store it in a local Chroma collection, and
# retrieve the most relevant chunks for a given chat query. Falls back to
# "no retrieval" (caller should inject full content instead) below
# DIRECT_INJECT_THRESHOLD, since chunking short posts only loses context.

import threading

CHUNK_SIZE = 400
CHUNK_OVERLAP = 60
DIRECT_INJECT_THRESHOLD = 1200  # chars

_model = None
_model_lock = threading.Lock()
_collection = None
_collection_lock = threading.Lock()


def _ensure_model():
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:
                from sentence_transformers import SentenceTransformer
                print("🔄 初始化embedding模型...")
                # multilingual: Xiaohongshu content is mostly Chinese, sometimes mixed with
                # English brand/product names (OCR'd text, captions, etc.)
                _model = SentenceTransformer("paraphrase-multilingual-MiniLM-L12-v2")
                print("✅ embedding模型初始化完成")
    return _model


def _ensure_collection():
    global _collection
    if _collection is None:
        with _collection_lock:
            if _collection is None:
                import chromadb
                client = chromadb.EphemeralClient()
                _collection = client.get_or_create_collection("posts")
    return _collection


def _chunk_text(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list:
    text = text.strip()
    if not text:
        return []
    chunks = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + chunk_size, n)
        chunks.append(text[start:end])
        if end == n:
            break
        start = end - overlap
    return chunks


def should_retrieve(content_length: int) -> bool:
    return content_length > DIRECT_INJECT_THRESHOLD


def index_content(post_id: str, text: str) -> None:
    """Chunk + embed `text` and (re)index it under `post_id`."""
    delete_post(post_id)
    chunks = _chunk_text(text)
    if not chunks:
        return
    collection = _ensure_collection()
    model = _ensure_model()
    embeddings = model.encode(chunks, show_progress_bar=False).tolist()
    ids = [f"{post_id}::{i}" for i in range(len(chunks))]
    metadatas = [{"post_id": post_id} for _ in chunks]
    collection.add(ids=ids, embeddings=embeddings, documents=chunks, metadatas=metadatas)


def retrieve(post_id: str, query: str, top_k: int = 6) -> str:
    """Return the top_k most relevant chunks for `query`, joined by blank lines."""
    collection = _ensure_collection()
    model = _ensure_model()
    query_embedding = model.encode([query], show_progress_bar=False).tolist()
    results = collection.query(
        query_embeddings=query_embedding,
        n_results=top_k,
        where={"post_id": post_id},
    )
    documents = results.get("documents") or [[]]
    return "\n\n".join(documents[0])


def delete_post(post_id: str) -> None:
    """Remove all chunks for `post_id` (called on re-crawl and on TTL eviction)."""
    collection = _ensure_collection()
    try:
        collection.delete(where={"post_id": post_id})
    except Exception:
        pass
