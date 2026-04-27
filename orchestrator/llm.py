import requests
from dataclasses import dataclass
from typing import Tuple, Dict, Any, List


@dataclass
class LLMUsage:
    prompt_tokens: int
    completion_tokens: int

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def ollama_chat(messages: List[Dict[str, str]], model: str = "llama3", num_ctx: int = 32768) -> Tuple[str, LLMUsage]:
    resp = requests.post("http://localhost:11434/api/chat", json={
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"num_ctx": num_ctx}
    })
    resp.raise_for_status()
    data = resp.json()
    usage = LLMUsage(
        prompt_tokens=data.get("prompt_eval_count", 0),
        completion_tokens=data.get("eval_count", 0),
    )
    return data["message"]["content"], usage


def ollama_chat_json(messages: List[Dict[str, str]], model: str = "llama3", num_ctx: int = 32768) -> Tuple[Dict[str, Any], LLMUsage]:
    resp = requests.post("http://localhost:11434/api/chat", json={
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"num_ctx": num_ctx}
    })
    resp.raise_for_status()
    data = resp.json()
    usage = LLMUsage(
        prompt_tokens=data.get("prompt_eval_count", 0),
        completion_tokens=data.get("eval_count", 0),
    )
    return data["message"]["content"], usage
