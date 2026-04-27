import logging
from typing import List, Tuple

logger = logging.getLogger(__name__)


def doc_retrieve_scored(query: str, top_k: int = 5) -> List[Tuple[str, float]]:
    """Retrieve architecture docs with cosine similarity scores.
    
    Replaces the legacy doc_retrieve. Returns (chunk_text, similarity_score) pairs.
    Replace the body with your actual vector/BM25 index query.
    """
    # Example: return self.index.similarity_search_with_score(query, k=top_k)
    return []
