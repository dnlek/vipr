import logging
from typing import Dict, Any, Tuple, List
from .llm import ollama_chat, LLMUsage

logger = logging.getLogger("security")


def run_review(task: Dict[str, Any], context: Dict[str, str], model: str = "llama3", num_ctx: int = 32768) -> Tuple[Dict[str, Any], LLMUsage]:
    # Step 4: Replace character-count log with estimated token counts
    context_estimated_tokens = {k: round(len(v) / 3.5) for k, v in context.items()}
    logger.info(f"Context components estimated tokens: {context_estimated_tokens}")

    messages = build_review_messages(task, context)
    content, usage = ollama_chat(messages, model, num_ctx)

    # Step 2: Log per-call token usage
    pct = (usage.prompt_tokens / num_ctx * 100) if num_ctx else 0
    logger.info(f"LLM call: {usage.prompt_tokens} prompt + {usage.completion_tokens} completion = {usage.total} total ({num_ctx} ctx, {pct:.1f}% used)")

    # Log actuals alongside estimated for correlation
    logger.info(f"Context components actual tokens: {usage.prompt_tokens} prompt + {usage.completion_tokens} completion")

    result = parse_review_result(content)
    return result, usage
