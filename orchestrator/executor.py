import logging
from typing import Dict, Any, List
from .reviewer import run_review
from .llm import LLMUsage

logger = logging.getLogger("executor")


def execute_task(task: Dict[str, Any], cycles: int, model: str = "llama3", num_ctx: int = 32768) -> Dict[str, Any]:
    task_usage = LLMUsage(0, 0)
    results = []
    reviewers = get_reviewers()

    for i in range(cycles):
        cycle_usage = LLMUsage(0, 0)
        for reviewer in reviewers:
            res, usage = reviewer.run(task, get_context(task), model, num_ctx)
            cycle_usage = LLMUsage(
                cycle_usage.prompt_tokens + usage.prompt_tokens,
                cycle_usage.completion_tokens + usage.completion_tokens
            )

        task_usage = LLMUsage(
            task_usage.prompt_tokens + cycle_usage.prompt_tokens,
            task_usage.completion_tokens + cycle_usage.completion_tokens
        )

        avg = cycle_usage.total // len(reviewers) if reviewers else 0
        logger.info(f"Cycle {i+1} total: {cycle_usage.total} tokens ({len(reviewers)} reviewers × ~{avg} avg)")
        results.append(res)

    logger.info(f"Task #{task['id']} total: {task_usage.total} tokens across {cycles} cycles")
    return {"task_id": task["id"], "cycles": cycles, "usage": task_usage, "results": results}


def print_run_summary(task_results: List[Dict[str, Any]]) -> None:
    print(f"{'Task':<6}| {'Cycles':<6}| {'Prompt tok':<10}| {'Completion tok':<14}| {'Total':<6}")
    print(f"{'---':<6}-+- {'---':<6}-+- {'---':<10}-+- {'---':<14}-+- {'---':<6}")

    total_prompt = 0
    total_completion = 0
    total_total = 0

    for res in task_results:
        usage = res["usage"]
        total_prompt += usage.prompt_tokens
        total_completion += usage.completion_tokens
        total_total += usage.total
        print(f"#{res['task_id']:<5}| {res['cycles']:<6}| {usage.prompt_tokens:<10}| {usage.completion_tokens:<14}| {usage.total:<6}")

    print(f"{'Total':<6}| {'':<6}| {total_prompt:<10}| {total_completion:<14}| {total_total:<6}")
