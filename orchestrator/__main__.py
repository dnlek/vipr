import argparse
import logging
from orchestrator.config import load_config, get_doc_threshold
from orchestrator.reviewer import run_review

logger = logging.getLogger(__name__)


def main():
    parser = argparse.ArgumentParser(description="Architecture Review Orchestrator")
    parser.add_argument("--no-index", action="store_true", help="Skip semantic index, use full BM25")
    parser.add_argument("--doc-threshold", type=float, default=None,
                        help="Min similarity score for architecture doc inclusion (default: 0.45)")
    parser.add_argument("--config", type=str, default=".orchestrator.toml", help="Path to config file")
    args = parser.parse_args()

    config = load_config(args.config)
    doc_threshold = get_doc_threshold(args.doc_threshold, config)

    run_review(no_index=args.no_index, doc_threshold=doc_threshold)


if __name__ == "__main__":
    main()
