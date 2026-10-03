"""Запись сопроводительного письма в домен analysis (cover_letter).

У письма нет детерминированного ядра — текст пишет агент по правилам CL; здесь только
сохранение готового артефакта (md + plain-text тело) со структурированными метаданными.
"""

from __future__ import annotations

from datetime import datetime, timezone

from .client import next_id

_POLICIES = {"honest", "augment", "overreach"}


def save_cover_letter(client, resume_version, candidate_slug, body_md, body_txt=None,
                      vacancy_id=None, vacancy_title=None, employer=None, platform=None,
                      credibility_policy="honest", language=None):
    """Готовое письмо (md + txt) + метаданные → строка analysis.cover_letter. Возвращает id."""
    if credibility_policy not in _POLICIES:
        raise ValueError(f"credibility_policy должно быть одним из {sorted(_POLICIES)}, а не {credibility_policy!r}")

    cover_id = next_id(client, "analysis.cover_letter")
    client.insert(
        "analysis.cover_letter",
        [[
            cover_id, resume_version, candidate_slug, vacancy_id, vacancy_title, employer,
            platform, credibility_policy, language, datetime.now(timezone.utc), body_md, body_txt,
        ]],
        column_names=[
            "id", "resume_version", "candidate_slug", "vacancy_id", "vacancy_title", "employer",
            "platform", "credibility_policy", "language", "generated_at", "body_md", "body_txt",
        ],
    )
    return cover_id
