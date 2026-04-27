import argparse
import logging
import sys
from . import config
from .llm import token_estimate, ollama_chat_json
from .reviewer import review_diff

logger = logging.getLogger(__name__)


def apply_fixes(task, diff, system, arch_note, tool_output_str, prompt_extra):
    """Apply fixes with token-aware context sizing for file contents."""
    
    # Calculate token budget available for file contents
    fixed_tokens = (
        token_estimate(system)
        + token_estimate(arch_note)
        + token_estimate(task["title"])
        + token_estimate(task.get("description", ""))
        + token_estimate(tool_output_str)
        + token_estimate(prompt_extra)
        + 1_500  # REVIEW_OVERHEAD
        + 2_048  # RESPONSE_BUDGET
    )
    
    file_budget = config.NUM_CTX - fixed_tokens
    file_chars = max(500, file_budget * 3)
    
    # Cap file content per available headroom
    if len(diff) > file_chars:
        logger.warning(
            f"File content truncated: {len(diff)} -> {file_chars} chars to fit context budget "
            f"(file_budget={file_budget} tok)"
        )
        truncated_diff = diff[:file_chars]
    else:
        truncated_diff = diff

    prompt = f"""Apply the following fixes to the codebase:

{truncated_diff}

{prompt_extra}

Respond with a JSON object containing the list of files to modify and their new contents."""

    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt}
    ]

    response = ollama_chat_json(messages)
    return response


def main():
    parser = argparse.ArgumentParser(description="Code Review Orchestrator")
    parser.add_argument("--num-ctx", type=int, default=config.NUM_CTX, help="Ollama context window size in tokens (default: 32768)")
    parser.add_argument("--model", type=str, default=config.MODEL, help="Ollama model to use")
    parser.add_argument("--host", type=str, default=config.OLLAMA_HOST, help="Ollama host URL")
    
    args = parser.parse_args()
    
    # Update config with CLI arguments
    config.NUM_CTX = args.num_ctx
    config.MODEL = args.model
    config.OLLAMA_HOST = args.host
    
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    
    # Example task structure for demonstration
    task = {
        "title": "Fix bug in authentication",
        "description": "Users are unable to log in with special characters in passwords.",
        "cycle": 1
    }
    
    system = "You are an expert code reviewer."
    arch_note = "Architecture: Monolith with PostgreSQL."
    tool_output_str = "Linting passed."
    prompt_extra = "Focus on security and performance."
    diff = """diff --git a/auth.py b/auth.py
index 1234567..abcdefg 100644
--- a/auth.py
+++ b/auth.py
@@ -10,7 +10,7 @@ def login(username, password):
     user = db.find_user(username)
-    if user.check_password(password):
+    if user and user.check_password(password):
         return create_session(user)
     return None
""" * 100  # Simulate a large diff

    logger.info(f"Using context window: {config.NUM_CTX} tokens")
    
    review = review_diff(diff, task, system, arch_note, tool_output_str, prompt_extra)
    logger.info(f"Review response: {review[:200]}...")
    
    fixes = apply_fixes(task, diff, system, arch_note, tool_output_str, prompt_extra)
    logger.info(f"Fixes response: {fixes}")


if __name__ == "__main__":
    main()
