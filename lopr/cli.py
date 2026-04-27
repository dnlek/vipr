import argparse
import sys
from lopr.config import Config
from lopr.executor import run_tasks


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="lopr: LLM-powered PR reviewer")
    parser.add_argument("--base-branch", default="main", help="Target branch for PRs")
    parser.add_argument(
        "--isolated",
        action="store_true",
        default=False,
        help=(
            "Run in isolated mode: each task PR targets the base branch "
            "directly with no session branch and no auto-merge. "
            "(Default: session branch mode)"
        ),
    )
    parser.add_argument("--threshold", type=float, default=0.8, help="Review score threshold")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    config = Config(
        base_branch=args.base_branch,
        isolated=args.isolated,
        review_threshold=args.threshold,
    )
    # Placeholder for task loading logic
    tasks = [] 
    run_tasks(config, tasks)


if __name__ == "__main__":
    main()
