"""Job contract: one JSON job in, one Result (text or vector plus every attempt's cost) out."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

OPS = ("chat", "vision", "embed", "estimate", "outcome")
DEFAULT_PROVIDER = "openrouter"


class JobError(ValueError):
    """Job JSON is malformed: unknown `v`/`op` or a missing field."""


@dataclass
class Job:
    v: int
    op: str
    kind: str
    task_id: str
    attempt: int = 1
    system: str = ""
    prompt: str = ""
    image: str | None = None  # base64
    mime: str | None = None
    texts: list[str] = field(default_factory=list)  # embed
    choices: list[dict[str, str]] = field(default_factory=list)  # [{model, provider?}]
    max_tokens: int = 2048
    max_price: dict[str, float] | None = None  # per M tokens: {prompt, completion}
    ignore: list[str] = field(default_factory=list)  # providers to skip
    budget_usd: float | None = None
    knowledge: dict[str, int] | None = None  # {k, max_tokens}
    learn: bool = True
    arm: str | None = None


@dataclass
class Result:
    ok: bool
    text: str | None = None
    vector: list[list[float]] | None = None
    calls: list[dict[str, Any]] = field(default_factory=list)
    estimate_usd: float | None = None
    knowledge_ids: list[str] = field(default_factory=list)
    error: dict[str, str] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


def parse_job(d: Any) -> Job:
    if not isinstance(d, dict):
        raise JobError("job must be a JSON object")
    if d.get("v") != 1:
        raise JobError(f"unknown v: {d.get('v')!r}")
    if d.get("op") not in OPS:
        raise JobError(f"unknown op: {d.get('op')!r}")
    for key in ("kind", "task_id"):
        if not d.get(key):
            raise JobError(f"missing field: {key}")
    if d["op"] == "chat":
        if not d.get("prompt"):
            raise JobError("missing field: prompt")
        if not d.get("choices"):
            raise JobError("missing field: choices")
    known = Job.__dataclass_fields__
    try:
        return Job(**{k: v for k, v in d.items() if k in known})
    except TypeError as e:
        raise JobError(str(e)) from e


def run_job(job: Job) -> Result:
    if job.op != "chat":
        err = {"code": "unsupported_op", "message": f"op {job.op!r} not supported yet"}
        return Result(ok=False, error=err)

    from orchestrator import config, usage
    from orchestrator.llm import ollama_chat

    choice = job.choices[0]
    provider = choice.get("provider") or DEFAULT_PROVIDER
    messages = ([{"role": "system", "content": job.system}] if job.system else []) + [
        {"role": "user", "content": job.prompt}
    ]
    calls: list[dict[str, Any]] = []

    def sink(ev: usage.UsageEvent) -> None:
        calls.append(
            {
                "model": ev.model,
                "provider": ev.provider,
                "tokens_in": ev.prompt_tokens,
                "tokens_out": ev.completion_tokens,
                "cached": ev.cached_tokens,
                "reasoning": 0,  # shortcut: providers report no reasoning tokens yet
                "cost_usd": ev.cost_usd,
                "ms": ev.duration_ms,
                "outcome": ev.outcome,
            }
        )

    # shortcut: swaps process-wide provider, not thread-safe; upgrade for concurrent jobs
    prev = config.LLM_PROVIDER
    config.LLM_PROVIDER = provider
    usage.set_sink(sink)
    try:
        text = ollama_chat(
            messages, max_tokens=job.max_tokens, model=choice["model"], tag="harness"
        )
    except Exception as e:
        return Result(ok=False, calls=calls, error={"code": "provider_error", "message": str(e)})
    finally:
        usage.set_sink(None)
        config.LLM_PROVIDER = prev
    return Result(ok=True, text=text, calls=calls)
