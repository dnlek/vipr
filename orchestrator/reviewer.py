import logging
from . import config
from .llm import token_estimate, ollama_chat

logger = logging.getLogger(__name__)

REVIEW_OVERHEAD = 1_500
RESPONSE_BUDGET = 2_048


def review_diff(diff, task, system, arch_note, tool_output_str, prompt_extra):
    """Review a diff with token-aware context sizing."""
    
    # Calculate token budget available for the diff
    fixed_tokens = (
        token_estimate(system)
        + token_estimate(arch_note)
        + token_estimate(task["title"])
        + token_estimate(task.get("description", ""))
        + token_estimate(tool_output_str)
        + token_estimate(prompt_extra)
        + REVIEW_OVERHEAD
        + RESPONSE_BUDGET
    )
    
    diff_budget = config.NUM_CTX - fixed_tokens
    diff_chars = max(500, diff_budget * 3)  # Convert tokens to chars conservatively
    
    if len(diff) > diff_chars:
        logger.warning(
            f"Diff truncated: {len(diff)} -> {diff_chars} chars to fit context budget "
            f"(diff_budget={diff_budget} tok)"
        )
        truncated_diff = diff[:diff_chars]
    else:
        truncated_diff = diff

    prompt = f"""Full diff (cycle {task.get('cycle', 1)}):
{truncated_diff}

{prompt_extra}

Please review the diff and provide feedback."""

    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt}
    ]

    response = ollama_chat(messages)
    return response
