"""Data quality checks (requirement 38).

Every check reports an inconsistency for recruiter review. Nothing here rewrites
a candidate's data: a CV claiming ten years while its dates show six is flagged,
not silently corrected.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Optional

_EMAIL_RE = re.compile(r"^[\w.!#$%&'*+/=?^`{|}~-]+@[\w-]+(?:\.[\w-]+)+$")
_PHONE_DIGITS_RE = re.compile(r"\d")
_URL_RE = re.compile(r"^(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}(?:/\S*)?$", re.I)


@dataclass
class QualityFlag:
    code: str
    severity: str  # info | warning | error
    message: str
    field: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "severity": self.severity, "message": self.message, "field": self.field}


def validate_email(email: Optional[str]) -> Optional[str]:
    """Return a cleaned address, or ``None`` when it cannot be an email."""
    if not email:
        return None
    cleaned = email.strip().strip("<>").rstrip(".,;").lower()
    cleaned = re.sub(r"^(?:mailto:|e-?mail:?\s*)", "", cleaned, flags=re.I).strip()
    return cleaned if _EMAIL_RE.match(cleaned) else None


def normalize_phone(phone: Optional[str]) -> Optional[str]:
    """Reduce a phone number to digits (plus leading +) for duplicate matching."""
    if not phone:
        return None
    digits = "".join(_PHONE_DIGITS_RE.findall(phone))
    if len(digits) < 7 or len(digits) > 15:
        return None
    # Compare on the last 10 digits so +44 7700 900123 and 07700 900123 collide.
    return digits[-10:] if len(digits) >= 10 else digits


def validate_url(url: Optional[str], expect_domain: Optional[str] = None) -> Optional[str]:
    if not url:
        return None
    cleaned = url.strip().rstrip(".,;)")
    if not _URL_RE.match(cleaned):
        return None
    if expect_domain and expect_domain not in cleaned.lower():
        return None
    return cleaned if cleaned.lower().startswith("http") else f"https://{cleaned}"


def check_candidate_quality(
    *,
    stated_experience: Optional[float],
    computed_experience: Optional[float],
    computed_span: Optional[float],
    employment_rows: List[Dict[str, Any]],
    education_rows: List[Dict[str, Any]],
    email: Optional[str],
    raw_email: Optional[str],
    phone: Optional[str],
    name: Optional[str],
    skills_count: int,
    undated_roles: int,
    gap_months: int,
) -> List[QualityFlag]:
    """Run every consistency check and return the flags that fired."""
    flags: List[QualityFlag] = []
    this_year = date.today().year

    if not name:
        flags.append(QualityFlag("missing_name", "warning", "No candidate name was found on the CV.", "name"))
    if not email and not phone:
        flags.append(
            QualityFlag("missing_contact", "warning", "No email address or phone number was found.", "contact")
        )
    if raw_email and not email:
        flags.append(
            QualityFlag("invalid_email", "warning", f"The extracted email '{raw_email}' is not a valid address.", "email")
        )

    # Requirement 38's worked example.
    if stated_experience is not None and computed_experience:
        difference = abs(stated_experience - computed_experience)
        if difference >= 2.0:
            flags.append(
                QualityFlag(
                    "experience_mismatch",
                    "warning",
                    (
                        f"The CV states about {stated_experience:g} years of experience, but the employment "
                        f"dates account for approximately {computed_experience:g} years."
                    ),
                    "total_experience_years",
                )
            )

    if undated_roles:
        flags.append(
            QualityFlag(
                "undated_roles",
                "info",
                f"{undated_roles} role(s) have no usable dates, so they are excluded from the experience calculation.",
                "employment",
            )
        )

    if gap_months >= 12:
        years = gap_months / 12.0
        flags.append(
            QualityFlag(
                "employment_gap",
                "info",
                f"Employment dates show roughly {years:.1f} year(s) not covered by a listed role.",
                "employment",
            )
        )

    # Chronology: a role that starts before the previous one ended is fine
    # (concurrent work), but a role ending before it starts is a data error.
    this_month = f"{date.today():%Y-%m}"
    for row in employment_rows:
        start, end = row.get("start_date"), row.get("end_date")
        if start and str(start) > this_month:
            # Its end is capped at today, so without this it read as "ends before it starts".
            flags.append(
                QualityFlag(
                    "future_dates",
                    "warning",
                    f"'{row.get('job_title') or 'A role'}' at {row.get('company') or 'an employer'} is dated in the "
                    f"future (from {start}), so it is not counted in experience. Check the dates on the CV.",
                    "employment",
                )
            )
        elif start and end and str(end) < str(start):
            flags.append(
                QualityFlag(
                    "reversed_dates",
                    "warning",
                    f"'{row.get('job_title') or 'A role'}' at {row.get('company') or 'an employer'} ends before it starts ({start} to {end}).",
                    "employment",
                )
            )

    current_roles = [r for r in employment_rows if r.get("is_current")]
    if len(current_roles) > 1:
        flags.append(
            QualityFlag(
                "multiple_current_roles",
                "info",
                f"{len(current_roles)} roles are marked as current.",
                "employment",
            )
        )

    for row in education_rows:
        year = row.get("graduation_year")
        if isinstance(year, int) and year > this_year + 6:
            flags.append(
                QualityFlag(
                    "future_graduation",
                    "warning",
                    f"Graduation year {year} is implausibly far in the future.",
                    "education",
                )
            )

    # Someone cannot have more career than time since leaving education.
    grad_years = [
        r.get("graduation_year") for r in education_rows if isinstance(r.get("graduation_year"), int)
    ]
    if grad_years and computed_span:
        earliest_grad = min(grad_years)  # type: ignore[type-var]
        years_since = this_year - int(earliest_grad)
        if computed_span > years_since + 8:
            flags.append(
                QualityFlag(
                    "timeline_implausible",
                    "warning",
                    (
                        f"Employment spans about {computed_span:g} years, but the earliest qualification "
                        f"is dated {earliest_grad}."
                    ),
                    "employment",
                )
            )

    if not employment_rows:
        flags.append(QualityFlag("no_employment", "info", "No employment history was found on the CV.", "employment"))
    if not education_rows:
        flags.append(QualityFlag("no_education", "info", "No education was found on the CV.", "education"))
    if skills_count == 0:
        flags.append(QualityFlag("no_skills", "warning", "No skills were extracted from this CV.", "skills"))

    return flags
