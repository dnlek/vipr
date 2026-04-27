import logging
from .executor import execute_task, print_run_summary
from .llm import ollama_chat_json, LLMUsage

logger = logging.getLogger("orchestrator")


def implement(task: Dict[str, Any], model: str = "llama3", num_ctx: int = 32768) -> Dict[str, Any]:
    messages = build_implement_messages(task)
    content, usage = ollama_chat_json(messages, model, num_ctx)
    pct = (usage.prompt_tokens / num_ctx * 100) if num_ctx else 0
    logger.info(f"LLM call: {usage.prompt_tokens} prompt + {usage.completion_tokens} completion = {usage.total} total ({num_ctx} ctx, {pct:.1f}% used)")
    return {"task_id": task["id"], "usage": usage, "implementation": content}


def apply_fixes(task: Dict[str, Any], model: str = "llama3", num_ctx: int = 32768) -> Dict[str, Any]:
    messages = build_fix_messages(task)
    content, usage = ollama_chat_json(messages, model, num_ctx)
    pct = (usage.prompt_tokens / num_ctx * 100) if num_ctx else 0
    logger.info(f"LLM call: {usage.prompt_tokens} prompt + {usage.completion_tokens} completion = {usage.total} total ({num_ctx} ctx, {pct:.1f}% used)")
    return {"task_id": task["id"], "usage": usage, "fixes": content}


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s  [%(name)s] %(message)s")
    tasks = load_tasks()
    results = []
    for task in tasks:
        res = execute_task(task, cycles=2)
        results.append(res)
    print_run_summary(results)


if __name__ == "__main__":
    main()
