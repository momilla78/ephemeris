"""Scores a README against the documentation rubric.

A fixed rubric (140 points, 70 to pass) so the question "can a stranger use
this project from its README?" gets the same answer on every project, every run.
"""

import re
from typing import Dict, List, Tuple

# (criterion, points, signals to look for). Signals are matched
# case-insensitively against the whole README body.
CRITERIA: List[Tuple[str, int, List[str]]] = [
    ("Describes the project", 15,
     ["is a", "provides", "manages", "tool", "app", "service", "sistema", "permette"]),
    ("Explains how to run it", 15,
     ["run", "start", "launch", "how to", "usage", "eseguire", "avviare", "python", "npm", "node"]),
    ("Dependencies / setup", 15,
     ["install", "requirements", "dependencies", "pip", "npm", "brew", "clone", "setup", "requisiti"]),
    ("Configuration", 15,
     ["config", "env", ".env", "environment", "settings", "variables", "variabili"]),
    ("Deployment / infrastructure", 10,
     ["deploy", "production", "aws", "gcp", "firebase", "docker", "cloud", "hosting"]),
    ("Architecture", 10,
     ["architecture", "stack", "struttura", "components", "moduli"]),
    ("Testing", 10,
     ["test", "jest", "pytest", "coverage", "unit", "integration"]),
    # Italian synonyms are kept on purpose: an English-only list scored a
    # section titled "Limiti noti" as missing.
    ("Known limits / TODO", 5,
     ["known issues", "todo", "limitations", "work in progress", "da fare",
      "limiti noti", "limitazioni", "problemi noti", "in sviluppo"]),
    ("Changelog / versioning", 5,
     ["changelog", "version", "release", "history"]),
]

MAX_SCORE = 140
PASS_SCORE = 70


def score_readme(body: str, has_env_example: bool = False) -> Dict:
    """Returns the score plus the list of criteria that failed."""
    if not body:
        return {
            "score": 10 if has_env_example else 0,
            "max": MAX_SCORE,
            "passing": False,
            "missing": ["README.md missing"],
        }

    score = 20  # file present
    missing = []
    lower = body.lower()

    if re.search(r"^#\s+\S", body, re.MULTILINE):
        score += 10
    else:
        missing.append("No title (# heading)")

    for label, points, needles in CRITERIA:
        if any(n in lower for n in needles):
            score += points
        else:
            missing.append(label)

    if has_env_example:
        score += 10
    else:
        missing.append(".env.example missing")

    return {
        "score": score,
        "max": MAX_SCORE,
        "passing": score >= PASS_SCORE,
        "missing": missing,
    }
