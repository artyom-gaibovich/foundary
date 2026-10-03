#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Детерминированная сборка плана публикации резюме на hh (без сети и Playwright).

Перенесён из cv-system/tools/publish/publish.py (офлайн-часть). Собирает план (экраны мастера
создания или блоки точечной правки) из канонического резюме и маппинга mapping.py, не разрешая
справочники hh и ничего не отправляя. Разрешение id справочников и живая отправка через браузер
(hh_client на Playwright) в foundary-порт не входят — это отдельный шаг публикации.

Хост-константы заданы локально (в cv-system они жили в hh_client.py, тянущем Playwright).
Чистый Python 3.
"""

import re

import mapping

# Хосты запросов hh (из разведки resume-api): шард профиля резюме и сайт.
SHARD_HOST = "https://resume-profile-front.hh.ru"
SITE_HOST = "https://hh.ru"

_SENIORITY = ("junior", "middle", "senior", "lead", "teamlead", "team lead", "principal", "intern",
              "джуниор", "миддл", "мидл", "синьор", "сеньор", "сениор", "лид", "тимлид", "стажёр",
              "стажер", "младший", "старший", "ведущий", "главный")

# Поля, обязательные для полной публикации (гейт покрытия против «франкенштейна»).
REQUIRED_COVERAGE = ("title", "keySkills", "experience", "about", "photo")


def _strip_seniority(title: str) -> str:
    words = [w for w in title.split() if w.strip(",").lower() not in _SENIORITY]
    return " ".join(words) or title


def _strip_parenthetical(title: str) -> str:
    return re.sub(r"\s*\([^)]*\)", "", title).strip() or title


def role_query(resume: dict):
    """Строка для резолва профессиональной роли (живым клиентом); здесь — только подготовка."""
    dp = resume.get("desired_position") or {}
    if dp.get("title"):
        return _strip_seniority(_strip_parenthetical(dp["title"]))
    exp = resume.get("experience") or []
    return exp[0].get("position") if exp else None


def coverage(resume: dict, photo_id):
    """Проверка полноты резюме перед публикацией (не публиковать кусками)."""
    skills = (resume.get("skills") or {}).get("professional") or []
    return {
        "keySkills": bool(skills),
        "experience": bool(resume.get("experience")),
        "about": bool((resume.get("about") or {}).get("summary")),
        "photo": photo_id is not None,
        "title": bool((resume.get("desired_position") or {}).get("title")),
    }


def publish_ready(cov: dict) -> bool:
    return all(cov.get(k) for k in REQUIRED_COVERAGE)


def missing_coverage(cov: dict) -> list:
    return [k for k in REQUIRED_COVERAGE if not cov.get(k)]


def build_create_plan(resume: dict, photo_id=None, want_publish=False) -> dict:
    """План создания резюме с нуля (офлайн): create + экраны update + partial-edit блоки.

    Справочники не разрешаются (role_id=None, компании без id) — их подставит живой шаг публикации.
    """
    role_id = None
    exp_entries = [mapping.build_experience_entry(e, resume_hash="<from-create>", company=None)
                   for e in resume.get("experience") or []]

    steps = [
        {"name": "create", "host": SHARD_HOST, "path": "/profile/shards/resume/create",
         "body": mapping.build_create(resume, professional_role_id=role_id)},
        {"name": "common", "host": SHARD_HOST, "path": "/profile/shards/resume/update",
         "body": mapping.build_common(resume)},
        {"name": "educations", "host": SHARD_HOST, "path": "/profile/shards/resume/update",
         "body": mapping.build_education(resume)},
        {"name": "keyskills", "host": SHARD_HOST, "path": "/profile/shards/resume/update",
         "body": mapping.build_keyskills(resume)},
        {"name": "skill_levels", "host": SHARD_HOST, "path": "/profile/shards/resume/update",
         "body": {"currentScreenId": "skill_levels", "_note": "userSkillLevels из ответа keyskills (все → продвинутый)"}},
        {"name": "experience", "host": SHARD_HOST, "path": "/profile/shards/resume/update",
         "body": {"currentScreenId": "experience", "resume": {}, "profile": {"experience": exp_entries}}},
        {"name": "about", "host": SITE_HOST, "path": "PARTIAL", "body": mapping.build_about(resume)},
        {"name": "jobinfo", "host": SITE_HOST, "path": "PARTIAL",
         "body": mapping.build_jobinfo(resume, professional_role_id=role_id)},
    ]
    if photo_id is not None:
        steps.append({"name": "photo", "host": SHARD_HOST, "path": "/profile/shards/resume/update_resumes",
                      "body": {"items": [{"resumeHash": "<from-create>", "photo": [photo_id]}]}})
    if want_publish:
        steps.append({"name": "visibility", "host": SITE_HOST, "path": "PARTIAL", "body": mapping.build_visibility()})

    return {"mode": "create", "resolved": {"professional_role_id": role_id}, "steps": steps,
            "coverage": coverage(resume, photo_id)}


def build_edit_plan(resume: dict, resume_hash: str, photo_id=None, want_publish=False) -> dict:
    """План точечной правки существующего резюме (офлайн): блоки about/jobinfo/photo/visibility."""
    blocks = {
        "about": mapping.build_about(resume),
        "jobinfo": mapping.build_jobinfo(resume, professional_role_id=None),
    }
    if photo_id is not None:
        blocks["photo"] = mapping.build_photo(resume_hash, photo_id)
    if want_publish:
        blocks["visibility"] = mapping.build_visibility()

    experience_preview = [mapping.build_experience_entry(e, resume_hash=resume_hash, company=None)
                          for e in resume.get("experience") or []]

    return {"mode": "edit", "resume_hash": resume_hash,
            "resolved": {"professional_role_id": None},
            "blocks": blocks, "experience_preview": experience_preview}
