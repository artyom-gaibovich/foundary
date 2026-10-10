#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Живая часть публикации на hh: резолв справочников и выполнение конвейера через браузер.

Дополняет детерминированную офлайн-сборку плана (`plan.py`) живым прогоном под сессией hh:
через Playwright-клиент (`hh_client.py`) разрешает справочники (профессиональная роль,
работодатели) и собирает тела запросов (`mapping.py`) по форме API резюме hh, затем —
при явном согласии вызывающей стороны — отправляет их.

Безопасность (публикация — необратимое внешнее действие):
  - резолв справочников — только чтение;
  - `execute_create` / `apply_plan` вызываются оркестратором только при живом прогоне;
  - видимость «всем работодателям» выставляется последним шагом и только при want_publish.
"""

from __future__ import annotations

import logging

import mapping
from hh_client import HhClient, SHARD_HOST, SITE_HOST
from plan import role_query, coverage

logger = logging.getLogger("publish.live")


# --- Сборка плана с резолвом справочников -----------------------------------------

def build_create_plan(resume: dict, client: HhClient, *, photo_id=None, want_publish=False) -> dict:
    """План создания резюме с нуля с резолвом справочников: create + экраны update + partial-edit.

    Порядок повторяет мастер hh: create(роль,заголовок) → common(личное) → educations →
    keyskills → skill_levels → experience → «о себе»/формат/фото → видимость.
    """
    role_id = None
    companies: dict = {}
    rq = role_query(resume)
    if rq:
        role_id = client.resolve_role(rq)
        logger.info("Роль %r → professionalRole id=%s", rq, role_id)
    for exp in resume.get("experience") or []:
        if exp.get("company"):
            companies[exp["company"]] = client.resolve_company(exp["company"])

    exp_entries = [mapping.build_experience_entry(e, resume_hash="<from-create>",
                   company=companies.get(e.get("company"))) for e in resume.get("experience") or []]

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


def build_plan(resume: dict, client: HhClient, *, resume_hash: str, photo_id=None,
               want_publish=False) -> dict:
    """План точечной правки существующего резюме с резолвом роли: блоки about/jobinfo/photo/visibility."""
    role_id = None
    rq = role_query(resume)
    if rq:
        role_id = client.resolve_role(rq)
        logger.info("Роль %r → professionalRole id=%s", rq, role_id)

    blocks: dict[str, dict] = {
        "about": mapping.build_about(resume),
        "jobinfo": mapping.build_jobinfo(resume, professional_role_id=role_id),
    }
    if photo_id is not None:
        blocks["photo"] = mapping.build_photo(resume_hash, photo_id)
    if want_publish:
        blocks["visibility"] = mapping.build_visibility()

    experience_preview = []
    for exp in resume.get("experience") or []:
        company = client.resolve_company(exp["company"]) if exp.get("company") else None
        experience_preview.append(
            mapping.build_experience_entry(exp, resume_hash=resume_hash, company=company))

    return {"mode": "edit", "resume_hash": resume_hash,
            "resolved": {"professional_role_id": role_id},
            "blocks": blocks, "experience_preview": experience_preview}


# --- Выполнение конвейера вживую ---------------------------------------------------

def execute_create(client: HhClient, plan: dict, *, want_publish: bool) -> dict:
    """Выполняет конвейер создания вживую: create → hash → экраны → partial-edit."""
    results: dict = {}
    rh: str | None = None
    skill_ids: list[int] = []
    existing_exp: list = []   # опыт профиля ДРУГИХ резюме — сохраняем, чтобы не затереть
    existing_edu: list = []
    for step in plan["steps"]:
        name, body = step["name"], dict(step["body"])
        if name == "create":
            r = client.post_json(step["host"], step["path"], body)
            rh = _extract_hash(r)
            results[name] = {"_status": r.get("_status"), "resume_hash": rh, "body": r.get("body")}
            if not rh:
                errs = (r.get("body") or {}).get("errors") if isinstance(r.get("body"), dict) else None
                if _is_duplicate_title(errs):
                    logger.error("create отклонён hh: резюме с таким заголовком уже есть (DUPLICATE title). "
                                 "Создать второе резюме с тем же названием нельзя — правь существующее через "
                                 "--resume-hash <hash> (hash — в URL резюме на hh: hh.ru/resume/<hash>).")
                else:
                    logger.error("create не вернул hash (ответ hh: %s) — прерываю конвейер.",
                                 errs or r.get("body"))
                break
            existing_exp, existing_edu = _profile_lists(r)
            logger.info("Резюме создано, hash=%s. В профиле уже опыта: %d, образования: %d (сохраняю).",
                        rh, len(existing_exp), len(existing_edu))
            continue
        if rh is None:
            break
        if name == "visibility" and not want_publish:
            continue
        # skill_levels: тело строим из id навыков, вернувшихся в ответе keyskills.
        if name == "skill_levels":
            if not skill_ids:
                logger.warning("skill_levels: нет id навыков из ответа keyskills — пропускаю "
                               "(резюме может не завершиться и не опубликоваться).")
                results[name] = {"_status": None, "body": {"_skipped": "нет skill_id"}}
                continue
            body = mapping.build_skill_levels(skill_ids)
            body["resumeHash"] = rh
            results[name] = client.post_json(step["host"], step["path"], body)
            logger.info("Уровни навыков: %d навыков → продвинутый", len(skill_ids))
            continue
        # Подставляем hash созданного резюме в тела update/experience/photo.
        if step["path"].endswith("resume/update"):
            body["resumeHash"] = rh
            # Опыт и образование — сущности профиля, общие для всех резюме. Привязываем свои
            # записи к этому резюме (resumes[]) и ДОБАВЛЯЕМ к существующим, а не заменяем —
            # иначе у других резюме пропадёт опыт/образование.
            if name == "experience":
                new = body.get("profile", {}).get("experience", [])
                for e in new:
                    e["resumes"] = [{"hash": rh}]
                body["profile"]["experience"] = existing_exp + new
            if name == "educations":
                new = body.get("profile", {}).get("primaryEducation", [])
                for e in new:
                    e["resumes"] = [{"hash": rh}]
                body["profile"]["primaryEducation"] = existing_edu + new
            results[name] = client.post_json(step["host"], step["path"], body)
            if name == "keyskills":
                skill_ids = mapping.advanced_skill_ids(results[name])
                logger.info("keyskills сохранены, распознано навыков с id: %d", len(skill_ids))
        elif name == "photo":
            for it in body.get("items", []):
                it["resumeHash"] = rh
            results[name] = client.update_photo(body)
        elif step["path"] == "PARTIAL":
            results[name] = client.partial_edit(rh, body)
    return results


def apply_plan(client: HhClient, plan: dict, *, want_publish: bool) -> dict:
    """Отправляет точечные правки блоков существующего резюме. Опыт не отправляется (preview-only)."""
    results: dict = {}
    rh = plan["resume_hash"]
    blocks = plan["blocks"]
    # Порядок: контент → фото → (в самом конце) видимость.
    if "about" in blocks:
        results["about"] = client.partial_edit(rh, blocks["about"])
    if "jobinfo" in blocks:
        results["jobinfo"] = client.partial_edit(rh, blocks["jobinfo"])
    if "photo" in blocks:
        results["photo"] = client.update_photo(blocks["photo"])
    if want_publish and "visibility" in blocks:
        results["visibility"] = client.partial_edit(rh, blocks["visibility"])
    return results


def resume_state(apply_results: dict) -> dict | None:
    """Извлекает реальное состояние резюме из ответов (а не просто HTTP 200).

    hh на partial-edit возвращает `resume._attributes` с фактическим статусом: опубликовано
    ли (`hasPublicVisibility`), можно ли публиковать сейчас (`canPublishOrUpdate`), готовность
    (`publishState`, `percent`). Ошибку hh часто отдаёт телом при HTTP 200 (`@code=400`),
    поэтому статус читаем из тела, а не из кода ответа.
    """
    for r in reversed(list(apply_results.values())):
        body = r.get("body") if isinstance(r, dict) else None
        attrs = (body or {}).get("resume", {}).get("_attributes") if isinstance(body, dict) else None
        if attrs:
            return {k: attrs.get(k) for k in (
                "status", "publishState", "percent", "canPublishOrUpdate",
                "hasPublicVisibility", "isSearchable", "nextPublishAt")}
    return None


def _is_duplicate_title(errors) -> bool:
    """Ответ create содержит ошибку дубля заголовка (резюме с таким title уже есть)."""
    if not isinstance(errors, list):
        return False
    return any(isinstance(e, dict) and e.get("field") == "title" and e.get("code") == "DUPLICATE"
               for e in errors)


def _extract_hash(create_resp: dict) -> str | None:
    body = create_resp.get("body") if isinstance(create_resp, dict) else None
    if isinstance(body, dict):
        attrs = (body.get("resume") or {}).get("_attributes") or {}
        return attrs.get("hash")
    return None


def _profile_lists(resp: dict) -> tuple[list, list]:
    """Существующие опыт и образование профиля из ответа create/update (`profile.fields.*`).

    hh возвращает полный текущий список опыта/образования профиля (с id и `resumes[]`) —
    его нужно сохранить и дополнить своими записями, иначе другие резюме потеряют данные.
    """
    body = resp.get("body") if isinstance(resp, dict) else None
    fields = ((body or {}).get("profile") or {}).get("fields") or {} if isinstance(body, dict) else {}
    exp = fields.get("experience") or []
    edu = fields.get("primaryEducation") or []
    return (exp if isinstance(exp, list) else []), (edu if isinstance(edu, list) else [])
