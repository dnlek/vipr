import json
import logging
import re

from . import config

log = logging.getLogger(__name__)


def doc_retrieve(query: str) -> str:
    # Placeholder for semantic search / doc retrieval
    return ""


def ollama_chat(
    messages: list[dict], temperature: float = 0.3, max_tokens: int = 2048
) -> str:
    # Placeholder for Ollama API call
    return "{}"


def _log_thinking(raw: str, tag: str) -> None:
    pass


def extract_json(raw: str) -> dict | None:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _parse_plain_review(raw: str, perspective: dict) -> dict:
    return {
        "perspective": perspective["name"],
        "score": 0,
        "action_items": [],
        "verdict": "approve",
        "summary": "Could not parse review",
    }


def classify_diff(diff: str) -> list[dict]:
    return config.PERSPECTIVES[:]
