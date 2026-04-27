import json
import logging
import requests
from . import config

logger = logging.getLogger(__name__)


def token_estimate(text: str) -> int:
    """Estimate token count for a given text string.
    
    Uses tiktoken if available for accuracy, otherwise falls back to
    a character-based heuristic (chars / 3.5).
    """
    try:
        import tiktoken
        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))
    except ImportError:
        return max(1, len(text) * 10 // 35)


def ollama_chat(messages, model=None, num_ctx=None):
    if model is None:
        model = config.MODEL
    if num_ctx is None:
        num_ctx = config.NUM_CTX

    url = f"{config.OLLAMA_HOST}/api/chat"
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {
            "num_ctx": num_ctx
        }
    }

    try:
        response = requests.post(url, json=payload, timeout=120)
        response.raise_for_status()
        data = response.json()
        return data.get("message", {}).get("content", "")
    except Exception as e:
        logger.error(f"Ollama chat error: {e}")
        return ""


def ollama_chat_json(messages, model=None, num_ctx=None):
    if model is None:
        model = config.MODEL
    if num_ctx is None:
        num_ctx = config.NUM_CTX

    url = f"{config.OLLAMA_HOST}/api/chat"
    payload = {
        "model": model,
        "messages": messages,
        "format": "json",
        "stream": False,
        "options": {
            "num_ctx": num_ctx
        }
    }

    try:
        response = requests.post(url, json=payload, timeout=120)
        response.raise_for_status()
        data = response.json()
        content = data.get("message", {}).get("content", "")
        return json.loads(content)
    except Exception as e:
        logger.error(f"Ollama chat JSON error: {e}")
        return {}
