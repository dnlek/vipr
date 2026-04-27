import logging
from orchestrator.storage import doc_retrieve_scored

logger = logging.getLogger(__name__)


def run_review(no_index: bool = False, doc_threshold: float = 0.45):
    perspectives = [
        {"name": "security", "focus": "authentication and input validation"},
        {"name": "ux", "focus": "user interface and accessibility"},
    ]
    task = {"title": "Implement login flow"}
    sep = "-" * 40

    for perspective in perspectives:
        logger.info(f"Starting {perspective['name']} review")

        if no_index:
            # Fallback: include all docs without scoring as today
            raw_docs = ["Full BM25 fallback chunk 1", "Full BM25 fallback chunk 2"]
            doc_chunks = [(doc, 1.0) for doc in raw_docs]
        else:
            # Per-perspective retrieval using focus as primary query
            doc_chunks = doc_retrieve_scored(f"{perspective['focus']}\n{task['title']}", top_k=3)

        # Relevance-gated filtering
        relevant = [text for text, score in doc_chunks if score >= doc_threshold]

        if not relevant:
            max_score = max((score for _, score in doc_chunks), default=0.0)
            logger.info(f"[{perspective['name']}] Architecture docs skipped (max similarity {max_score:.2f} < threshold {doc_threshold})")
            arch_note = ""
        else:
            arch_note = f"PROJECT ARCHITECTURE:\n{'---'.join(relevant)}\n\n"

        # Simulate prompt construction
        prompt = f"{arch_note}{sep}\n\nReview task: {task['title']}"
        logger.info(f"[{perspective['name']}] Prompt built. Arch note length: {len(arch_note)}")
