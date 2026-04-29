from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Config:
    base_branch: str = "main"
    isolated: bool = False
    session_branch: Optional[str] = None
    review_threshold: float = 0.8
    squash_merge: bool = True
    no_git: bool = False
