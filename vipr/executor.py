import logging

logger = logging.getLogger(__name__)


class Task:
    def __init__(self, id: int, link: str):
        self.id = id
        self.link = link


def run_tasks(config, tasks: list):
    session_branch = None

    if not config.isolated:
        # Session branch mode
        # Note: github client needs to be initialized here or passed in
        # For this example, we assume a global or injected github client
        # github = GitHubClient(repo="example/repo", token="...")
        # session_branch = setup_session(github, config.base_branch, timestamp, no_git=no_git)
        # config.session_branch = session_branch
        logger.info("Session branch mode: %s", session_branch)
    else:
        logger.info("Isolated mode: each task targets base branch directly")

    for task in tasks:

        # Determine base branch for task PR
        if config.isolated:
            base = config.base_branch
        else:
            base = config.session_branch

        logger.info("Processing task %s against %s", task.id, base)

        # 1. Create task branch and PR
        # pr_url = github.create_pr(task_branch, base, f"Task {task.id}", "...")

        # 2. Wait for review / fix cycle
        # review_score = await wait_for_review(pr_url)
        review_score = 0.9  # Placeholder

        if review_score >= config.review_threshold:
            logger.info("Task %s approved (score: %s)", task.id, review_score)

            if config.isolated:
                # Merge directly to base branch
                # github.merge_pr(pr_number, merge_method="squash")
                logger.info("Merged task %s into %s", task.id, config.base_branch)
            else:
                # Merge into session branch
                # merge_task_into_session(
                #     github, task_branch, config.session_branch, squash=config.squash_merge
                # )
                logger.info("Merged task %s into %s", task.id, config.session_branch)
        else:
            logger.warning("Task %s failed review (score: %s)", task.id, review_score)

    if not config.isolated and session_branch:
        # Create final session PR
        # pr_url = finalize_session(github, session_branch, config.base_branch, tasks)
        logger.info("Session complete. Final PR created.")
    else:
        logger.info("Isolated mode complete.")
