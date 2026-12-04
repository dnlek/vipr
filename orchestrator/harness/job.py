"""Job contract: one JSON job in, one Result (text or vector plus every attempt's cost) out."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from orchestrator.harness import store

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
    scope: str | None = None  # knowledge scope: own + global items
    ok: bool | None = None  # outcome: did the caller accept the output
    problems: list[Any] = field(default_factory=list)  # outcome: why not


@dataclass
class Result:
    ok: bool
    text: str | None = None
    vector: list[list[float]] | None = None
    calls: list[dict[str, Any]] = field(default_factory=list)
    estimate_usd: float | None = None
    routed: bool | None = None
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
    if d["op"] in ("chat", "vision"):
        if not d.get("prompt"):
            raise JobError("missing field: prompt")
        if not d.get("choices"):
            raise JobError("missing field: choices")
    known = Job.__dataclass_fields__
    try:
        return Job(**{k: v for k, v in d.items() if k in known})
    except TypeError as e:
        raise JobError(str(e)) from e


def _bad(msg: str) -> Result:
    return Result(ok=False, error={"code": "bad_job", "message": msg})


def run_job(job: Job, db: str | None = None) -> Result:
    """Run one job; every call is logged to the store at `db` (see store.resolve_path)."""
    if job.op == "outcome":
        from orchestrator import index

        try:
            embed = index.default_embedder() if job.ok else None
        except Exception:  # no embedder: exemplar dedup falls back to exact text
            embed = None
        # shortcut: the exemplar embed at outcome time is not logged as a call;
        # log it when embed cost shows
        store.record_outcome(db, job.task_id, job.attempt, bool(job.ok), job.problems, embed=embed)
        return Result(ok=True)
    if job.op == "vision" and not job.image:
        return _bad("missing field: image")
    if job.op == "embed" and not job.texts:
        return _bad("missing field: texts")

    from orchestrator.harness import prices

    arms = _arms(job)
    if arms:
        job.arm = ",".join(f"{f}={a}" for f, a in sorted(arms.items()))
    knowledge, knowledge_ids, held_out, embed_calls = "", [], [], []
    knowledge_on = arms.get("knowledge", "a") == "a"
    if knowledge_on and job.knowledge and job.op in ("chat", "vision", "estimate"):
        knowledge, knowledge_ids, held_out, embed_calls = _knowledge(job, db)
    if job.op == "estimate":
        models = [c.get("model", "") for c in job.choices]
        per_choice = [
            {"model": m, "estimate_usd": prices.estimate(job, m, db, knowledge)} for m in models
        ]
        first = per_choice[0]["estimate_usd"] if per_choice else None
        return Result(ok=True, calls=per_choice, estimate_usd=first, knowledge_ids=knowledge_ids)
    est, routed = None, None
    if job.op in ("chat", "vision") and len(job.choices) > 1:
        from orchestrator import config as _cfg
        from orchestrator.harness import router
        from orchestrator.harness import stats as _stats

        if arms.get("route", "a") == "a" and _cfg.harness_route():
            costs = {
                c.get("model", ""): prices.estimate(job, c.get("model", ""), db, knowledge)
                for c in job.choices
            }
            job.choices, routed = router.order(job, _stats.stats(db), costs)
    if job.op in ("chat", "vision") and job.choices:
        est = prices.estimate(job, job.choices[0]["model"], db, knowledge)
        if job.budget_usd is not None and est is not None and est > job.budget_usd:
            msg = f"estimate ${est:.6f} exceeds budget ${job.budget_usd:.6f}"
            return Result(ok=False, estimate_usd=est, error={"code": "over_budget", "message": msg})

    from orchestrator import config, usage
    from orchestrator.harness.choices import run_choices
    from orchestrator.llm import ollama_chat
    from orchestrator.providers import openrouter

    choice = job.choices[0] if job.choices else {}
    calls: list[dict[str, Any]] = []

    route: dict[str, Any] = {}
    if job.max_price:
        route["max_price"] = job.max_price
    if job.ignore:
        route["ignore"] = job.ignore
    user: dict[str, Any] = {"role": "user", "content": job.prompt}
    if job.op == "vision":
        user["images"] = [f"data:{job.mime or 'image/png'};base64,{job.image}"]
    system = "\n\n".join(p for p in (knowledge, job.system) if p)
    messages = ([{"role": "system", "content": system}] if system else []) + [user]

    # shortcut: swaps process-wide provider, not thread-safe; upgrade for concurrent jobs
    def call(ch: dict[str, str]) -> str:
        config.LLM_PROVIDER = ch.get("provider") or DEFAULT_PROVIDER
        return ollama_chat(
            messages,
            max_tokens=job.max_tokens,
            model=ch["model"],
            tag="harness",
            route=route or None,
        )

    prev = config.LLM_PROVIDER
    res: Result | None = None
    try:
        if job.op == "embed":
            # shortcut: embed uses the first choice only, no fallback; upgrade when callers need it
            config.LLM_PROVIDER = choice.get("provider") or DEFAULT_PROVIDER
            usage.set_sink(
                lambda ev: calls.append(
                    {
                        "model": ev.model,
                        "provider": ev.served_by or ev.provider,
                        "tokens_in": ev.prompt_tokens,
                        "cost_usd": ev.cost_usd,
                        "ms": ev.duration_ms,
                        "outcome": ev.outcome,
                    }
                )
            )
            try:
                vector = openrouter.embed(job.texts, model=choice.get("model") or None)
                res = Result(ok=True, vector=vector, calls=calls)
            except Exception as e:
                res = Result(ok=False, calls=calls, error=_perr(e))
            finally:
                usage.set_sink(None)
        else:
            res = run_choices(job, call)
            res.calls = embed_calls + res.calls
    finally:
        config.LLM_PROVIDER = prev
        per_model = {job.choices[0]["model"]: est} if job.choices else {}
        for c in res.calls if res else calls:
            m = c.get("model")
            if c.get("embed"):
                continue
            if job.op in ("chat", "vision") and m and m not in per_model:
                per_model[m] = prices.estimate(job, m, db, knowledge)
            c["estimate_usd"] = per_model.get(m, est)
        if res:
            store.record_calls(
                db,
                job,
                uuid.uuid4().hex,
                res.calls,
                output=res.text,
                knowledge_ids=knowledge_ids,
                held_out=held_out,
            )
    res.estimate_usd = est
    res.routed = routed
    res.knowledge_ids = knowledge_ids
    return res


def _arms(job: Job) -> dict[str, str]:
    """Per-feature arm: from job.arm ("knowledge=b,route=a"), else [harness] ab by task_id hash."""
    import hashlib

    from orchestrator import config

    out = {}
    for part in (job.arm or "").split(","):
        f, _, a = part.partition("=")
        if f and a in ("a", "b"):
            out[f.strip()] = a
    for f, share in config.harness_ab().items():
        if f not in out:
            h = hashlib.sha256(f"{job.task_id}:{f}".encode()).digest()[0] / 256
            out[f] = "a" if h < share else "b"
    return out


def _knowledge(job: Job, db: str | None) -> tuple[str, list[str], list[str], list[dict[str, Any]]]:
    """Retrieve the knowledge block; the prompt embed (chat/vision only) is logged as a call."""
    from orchestrator import config, index, usage
    from orchestrator.harness import knowledge as kn

    k = job.knowledge or {}
    calls: list[dict[str, Any]] = []
    embedder = None
    if job.op != "estimate":  # estimates stay free: BM25 only
        try:
            embedder = index.default_embedder()
        except Exception:
            embedder = None
    qvec = None
    if embedder:
        usage.set_sink(
            lambda ev: calls.append(
                {
                    "model": ev.model,
                    "provider": ev.served_by or ev.provider,
                    "tokens_in": ev.prompt_tokens,
                    "cost_usd": ev.cost_usd,
                    "ms": ev.duration_ms,
                    "outcome": ev.outcome,
                    "embed": True,
                }
            )
        )
        try:
            qvec = embedder([job.prompt])[0]
            if not calls:  # embedder emitted no usage event: still log the call
                calls.append({"model": config.EMBED_MODEL, "outcome": "ok", "embed": True})
        except Exception as e:  # BM25 only when the embedder is down
            calls.append({"model": config.EMBED_MODEL, "outcome": f"error: {e}", "embed": True})
        finally:
            usage.set_sink(None)
    items, held = kn.search(
        job.kind, job.prompt, k.get("k", 5), k.get("max_tokens", 500), embed=qvec, db=db,
        task_id=job.task_id, scope=job.scope,
    )  # fmt: skip
    if job.op != "estimate":
        kn.bump_uses([i["id"] for i in items], db)
    return kn.format_block(items), [i["id"] for i in items], held, calls


def _perr(e: Exception) -> dict[str, str]:
    return {"code": "provider_error", "message": str(e)}
