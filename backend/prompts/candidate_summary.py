"""Prompts 3 and 4: recruiter-facing candidate summary and job gap analysis.

Both prompts receive already-extracted structured facts, never the raw CV. That
keeps them cheap and stops the model reintroducing detail the extraction step
deliberately left out.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from backend.services.llm.base import ChatMessage

SUMMARY_SYSTEM = """You write short factual candidate summaries for recruiters.

LENGTH
Write between 40 and 60 words. This is a hard requirement. Three sentences is usually right. Count your words before answering.

RULES
1. Use only the structured facts supplied. Never add a skill, employer, qualification or number that is not in them.
2. Plain prose only. No bullet points, no headings, no markdown, no labels.
3. Open with years of experience and the field, then the current role and employer, then the strongest job-relevant skills, then the highest qualification.
4. Write "experience is not stated on the CV" rather than guessing when a fact is missing.
5. Never mention or imply age, gender, marital status, nationality, race, religion, disability or appearance.
6. Do not evaluate, rank, or recommend the candidate. Describe only.

Return the summary as plain text with no preamble and no closing remark."""

GAP_SYSTEM = """You compare one candidate's structured facts against one job's requirements and describe the fit in plain language.

RULES
1. Use only the supplied facts and requirements. Never invent evidence either way.
2. The matched and missing requirement lists have already been computed. Do not recompute or contradict them. Explain what they mean for this role.
3. Write three to five sentences. Cover what the candidate clearly brings, what the job asks for that the CV does not evidence, and any relevant strength beyond the requirements.
4. Frame a missing requirement as "the CV does not mention X", not as a judgement about the person.
5. Never mention or imply age, gender, marital status, nationality, race, religion, disability or appearance.
6. Do not state a hiring decision or a score. The recruiter decides.

Return plain text with no preamble."""


SUMMARY_MIN_WORDS = 40
SUMMARY_MAX_WORDS = 60


def build_summary_messages(facts: Dict[str, Any]) -> List[ChatMessage]:
    return [
        ChatMessage(role="system", content=SUMMARY_SYSTEM),
        ChatMessage(
            role="user",
            content=(
                "Structured facts extracted from this candidate's CV:\n\n"
                f"{json.dumps(facts, indent=2, ensure_ascii=False)}\n\n"
                f"Write the summary now, between {SUMMARY_MIN_WORDS} and {SUMMARY_MAX_WORDS} words."
            ),
        ),
    ]


def enforce_summary_length(text: str, maximum: int = SUMMARY_MAX_WORDS) -> str:
    """Trim an over-long summary to the word budget at a sentence boundary.

    A small model often overshoots. Cutting mid-sentence reads as a bug, so the
    text is cut back to the last complete sentence that fits, falling back to a
    hard word cut only when the first sentence alone is already too long.
    """
    words = text.split()
    if len(words) <= maximum:
        return text

    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    kept: List[str] = []
    count = 0
    for sentence in sentences:
        length = len(sentence.split())
        if count + length > maximum and kept:
            break
        kept.append(sentence)
        count += length

    if kept:
        return " ".join(kept).strip()
    return " ".join(words[:maximum]).rstrip(" ,;:") + "."


def build_gap_messages(
    facts: Dict[str, Any], job: Dict[str, Any], matched: List[str], missing: List[str]
) -> List[ChatMessage]:
    return [
        ChatMessage(role="system", content=GAP_SYSTEM),
        ChatMessage(
            role="user",
            content=(
                "CANDIDATE FACTS\n"
                f"{json.dumps(facts, indent=2, ensure_ascii=False)}\n\n"
                "JOB REQUIREMENTS\n"
                f"{json.dumps(job, indent=2, ensure_ascii=False)}\n\n"
                f"ALREADY MATCHED: {', '.join(matched) if matched else 'none'}\n"
                f"NOT EVIDENCED ON THE CV: {', '.join(missing) if missing else 'none'}\n\n"
                "Write the fit analysis now."
            ),
        ),
    ]
