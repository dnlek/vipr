from dataclasses import dataclass


@dataclass
class Config:
    base_branch: str = "main"
    isolated: bool = False
    session_branch: str | None = None
    review_threshold: float = 0.8
    squash_merge: bool = True
    no_git: bool = False
