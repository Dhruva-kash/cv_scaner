"""What a reading of one file ends as.

Separate from the pipeline itself so that every stage can raise and return
these without importing the module that orchestrates them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional


class ExtractionError(RuntimeError):
    """The CV could not be turned into a candidate record."""

    def __init__(self, message: str, stage: str = "unknown") -> None:
        super().__init__(message)
        self.stage = stage


@dataclass
class ExtractionOutcome:
    candidate_id: Optional[int] = None
    candidate_code: Optional[str] = None
    status: str = "success"
    stage: str = "complete"
    error: Optional[str] = None
    model: Optional[str] = None
    attempts: int = 0
    duration_ms: int = 0
    warnings: List[str] = field(default_factory=list)
    was_duplicate_of: Optional[str] = None
