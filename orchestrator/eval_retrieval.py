"""Replay recent commits through the reviewer with full-docs vs retrieved context."""

import argparse
import subprocess
from unittest.mock import patch

from . import config, llm
from .index import _encoding


def cases_from_git(repo: str, n: int) -> list[dict]:
    def git(*a: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), *a], capture_output=True, text=True, check=True
        ).stdout

    shas = git("log", "--no-merges", f"-n{n}", "--format=%H").split()
    return [
        {
            "id": sha[:8],
            "title": git("show", "-s", "--format=%s", sha).strip(),
            "diff": git("show", sha),
        }
        for sha in shas
    ]


def _run_mode(case: dict, perspectives: list[dict], cfg: dict, retriever) -> tuple[float, float]:
    from . import reviewer

    enc = _encoding()
    tokens: list[int] = []

    def spy(q: str) -> str:
        ctx = retriever(q)
        tokens.append(len(enc.encode(ctx)))
        return ctx

    task = {"id": case["id"], "title": case["title"]}
    with patch.object(reviewer, "doc_retrieve", spy):
        scores = [
            reviewer.run_review(case["diff"], task, p, 1, cfg).get("score", 0) for p in perspectives
        ]
    return sum(scores) / len(scores), sum(tokens) / max(len(tokens), 1)


def run_eval(cases: list[dict], perspectives: list[dict], cfg: dict) -> list[dict]:
    rows = []
    for c in cases:
        fs, ft = _run_mode(c, perspectives, cfg, lambda q: config.PROJECT_CONTEXT)
        rs, rt = _run_mode(c, perspectives, cfg, llm.doc_retrieve)
        rows.append(
            {"case": f"{c['id']} {c['title']}", "full_score": fs, "full_tokens": ft,
             "ret_score": rs, "ret_tokens": rt}
        )
    return rows


def format_table(rows: list[dict]) -> str:
    out = [
        "| case | full score | full tokens | retrieved score | retrieved tokens |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        out.append(
            f"| {r['case']} | {r['full_score']:.1f} | {r['full_tokens']:.0f} "
            f"| {r['ret_score']:.1f} | {r['ret_tokens']:.0f} |"
        )
    k = max(len(rows), 1)
    avg = {key: sum(r[key] for r in rows) / k for key in rows[0] if key != "case"} if rows else {
        "full_score": 0, "full_tokens": 0, "ret_score": 0, "ret_tokens": 0}
    out.append(
        f"| **average** | {avg['full_score']:.1f} | {avg['full_tokens']:.0f} "
        f"| {avg['ret_score']:.1f} | {avg['ret_tokens']:.0f} |"
    )
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--repo", default=".")
    a = ap.parse_args()
    cases = cases_from_git(a.repo, a.n)
    cfg = {"branch": "", "cycle_tool_results": []}
    print(format_table(run_eval(cases, config.PERSPECTIVES, cfg)))


if __name__ == "__main__":
    main()
