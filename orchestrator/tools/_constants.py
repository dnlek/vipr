"""Shared limits and tool-name lists for agent phases."""

MAX_FILE_CHARS = 8000
MAX_SEARCH_RESULTS = 30
MAX_CMD_CHARS = 3000

AGENT_TEST_FAILURES_TO_SHOW = 2
AGENT_LINTER_ISSUES_TO_SHOW = 10
AGENT_TEST_MSG_CHARS = 100
# One-line linter summaries (path:line CODE message [| help]); cap total width
AGENT_LINTER_MSG_CHARS = 140
LINTER_COMPACT_LINE_MAX = 160
LINTER_COMPACT_MAX_ISSUES = 80

# get_chunks planner tool: cap total rows and per-chunk text in the tool response
GET_CHUNKS_DEFAULT_MAX = 60
GET_CHUNKS_HARD_MAX = 200
GET_CHUNKS_MAX_TEXT_PER_CHUNK = 6000

# vector_search planner tool
VECTOR_SEARCH_DEFAULT_TOP_K = 10
VECTOR_SEARCH_MAX_TOP_K = 40
VECTOR_SEARCH_MAX_ROWS_SCAN = 12000
VECTOR_SEARCH_MAX_TEXT_PER_CHUNK = 4000

# get_chunk_text (implement): max chars per chunk body; max chunks per batch call
GET_CHUNK_TEXT_MAX_CHARS = 8000
GET_CHUNK_TEXT_MAX_BATCH = 25

PLAN_TOOLS = [
    "repo_map",
    "get_chunks",
    "vector_search",
    "get_code",
    "get_function",
    "search_repo",
    "search_file",
    "move_path",
]
# Read-heavy tools for `lopr ask` / Q&A (no tests/linter/run_command)
ASK_TOOLS = [
    "repo_map",
    "get_chunk_text",
    "get_code",
    "get_function",
    "get_lines",
    "search_file",
    "search_repo",
]

IMPLEMENT_TOOLS = [
    "repo_map",
    "search_file",
    "get_chunk_text",
    "get_code",
    "get_function",
    "get_lines",
    "apply_patch",
    "move_path",
    "search_repo",
    "run_command",
    "run_tests",
    "run_linter",
]
REVIEW_TOOLS = [
    "repo_map",
    "get_code",
    "get_function",
    "get_lines",
    "search_file",
    "search_repo",
    "move_path",
]
