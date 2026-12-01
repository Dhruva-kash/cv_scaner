"""Generate sample cover letters for the synthetic candidates.

Each letter names the role the person applied for, which is the fact a CV
usually does not carry and the candidate profile now shows.

    python scripts/generate_cover_letters.py
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

SAMPLE_DIR = BASE_DIR / "cv_uploads" / "samples"

LETTERS: List[Dict[str, str]] = [
    {
        "file": "aisha_rahman_cover_letter.txt",
        "name": "Aisha Rahman",
        "email": "aisha.rahman@example.com",
        "location": "London, United Kingdom",
        "role": "Senior Data Engineer",
        "company": "Northwind Financial Services",
        "body": (
            "With eight years building batch and streaming data platforms in regulated "
            "financial services, I believe my background maps closely to what your team needs.\n\n"
            "At Northgate Payments I lead the pipelines that process forty million payment events "
            "a day, and I ran the migration of our reporting warehouse from Oracle to Snowflake, "
            "cutting query cost by thirty-eight percent without interrupting regulatory reporting.\n\n"
            "I would welcome the chance to discuss how that experience could help Northwind."
        ),
    },
    {
        "file": "priya_venkatesan_cover_letter.txt",
        "name": "Priya Venkatesan",
        "email": "priya.v@example.com",
        "location": "Bengaluru, India",
        "role": "Machine Learning Engineer",
        "company": "Helix Health",
        "body": (
            "I am a machine learning engineer with six years applying NLP and recommendation "
            "systems in consumer healthcare products, and your clinical decision support work is "
            "exactly the kind of problem I want to keep solving.\n\n"
            "At Medivance Health I built a clinical note classification model in PyTorch that "
            "reached 0.91 F1, and I took it to production on Vertex AI with an offline evaluation "
            "harness that four other model teams now use.\n\n"
            "I am available at sixty days' notice and would be glad to talk further."
        ),
    },
    {
        "file": "marcus_oduya_application.txt",
        "name": "Marcus Oduya",
        "email": "m.oduya@example.com",
        "location": "Manchester, UK",
        "role": "Principal Engineer",
        "company": "Northwind Financial Services",
        "body": (
            "I am writing to apply for the Principal Engineer position. I have eleven years in "
            "backend engineering across e-commerce and logistics, the last five leading teams.\n\n"
            "At Vantage Logistics I lead a platform team of seven and re-architected a monolith "
            "into twelve Go and Python microservices on Kubernetes, taking p99 API latency from "
            "1.8 seconds to 240 milliseconds.\n\n"
            "I would welcome a conversation about the role."
        ),
    },
    {
        "file": "nadia_haddad_cover_letter.txt",
        "name": "Nadia Haddad",
        "email": "nadia.haddad@example.com",
        "location": "Lyon, France",
        "role": "Cloud Security Engineer",
        "company": "Northwind Financial Services",
        "body": (
            "Your Cloud Security Engineer opening matches what I do now at Aurelia Bank, where I "
            "design and enforce guardrails across forty AWS accounts in a regulated environment.\n\n"
            "Before that I spent nearly three years in security operations, monitoring SIEM alerts "
            "in Splunk and running internal penetration tests against web applications.\n\n"
            "I hold CISSP and the AWS Security specialty certification."
        ),
    },
]

TEMPLATE = """{name}
{location} | {email}

{date}

Dear Hiring Manager,

Re: {role}

{body}

Yours sincerely,
{name}
"""


def generate(target: Path = SAMPLE_DIR) -> List[Path]:
    target.mkdir(parents=True, exist_ok=True)
    created: List[Path] = []

    for letter in LETTERS:
        path = target / letter["file"]
        path.write_text(
            TEMPLATE.format(
                name=letter["name"],
                location=letter["location"],
                email=letter["email"],
                date="14 March 2026",
                role=letter["role"],
                body=letter["body"],
            ),
            encoding="utf-8",
        )
        created.append(path)

    return created


if __name__ == "__main__":
    files = generate()
    print(f"Created {len(files)} cover letter(s) in {SAMPLE_DIR}")
    for path in files:
        print(f"  {path.name}")
