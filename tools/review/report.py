"""Совместимая точка входа детерминированного review для команды в репозитории."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from foundary.resumes.domain.it_review import (  # noqa: E402, F401
    build_report, cross_job_similarity, duplicate_skill_groups, jaccard, job_stack,
    review_achievement, specificity_score,
)
