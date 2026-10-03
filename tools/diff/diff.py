#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Детерминированное ядро diff-отчёта адаптации «что было → что стало».

Перенесён из cv-system/tools/diff/diff.py. Отличие адаптации под foundary: build_report принимает
базовое и адаптированное резюме как dict (обе версии читаются из resume.*), а план — опциональный
dict с терминами (собирается из analysis.adapt_plan). Файлы не читает.

Сравнивает мутируемые адаптацией каналы: список навыков (skills.professional/target_keywords),
стек проектов (technologies), формулировки (achievements, about.summary/motivation). Записи опыта
матчатся по (company, period.start), проекты — позиционно. Если дан план, добавленные ключи
размечаются covered/manual, а совпадение с gap-термином поднимает warning gap_leak (evidence-гейт).
Чистый Python 3.
"""

import re
from datetime import datetime, timezone

TOKEN_RE = re.compile(r"[a-zа-яё0-9+#/.]+", re.IGNORECASE)


def normalize(text):
    return (text or "").strip().lower()


def tokenize(text):
    return [t for t in TOKEN_RE.findall(normalize(text)) if t]


def list_diff(base_list, adapted_list):
    """(added, removed) по нормализованному ключу, сохраняя исходное написание."""
    base_norm = {normalize(x): x for x in (base_list or [])}
    adapted_norm = {normalize(x): x for x in (adapted_list or [])}
    added = [adapted_norm[k] for k in adapted_norm if k not in base_norm]
    removed = [base_norm[k] for k in base_norm if k not in adapted_norm]
    return added, removed


def align_achievements(base_list, adapted_list):
    """Позиционное сопоставление формулировок (адаптация переписывает пункт на месте)."""
    base_list = base_list or []
    adapted_list = adapted_list or []
    changed = []
    common = min(len(base_list), len(adapted_list))
    for i in range(common):
        if normalize(base_list[i]) != normalize(adapted_list[i]):
            changed.append({"before": base_list[i], "after": adapted_list[i]})
    added = list(adapted_list[common:])
    removed = list(base_list[common:])
    return changed, added, removed


def plan_key_index(plan):
    """Множества нормализованных ключей плана: planned (channel1 ∪ channel2) и gap."""
    def terms(items):
        out = set()
        for it in items or []:
            term = it.get("term") if isinstance(it, dict) else it
            if term:
                out.add(normalize(term))
        return out

    planned = terms(plan.get("channel1_skills")) | terms(plan.get("channel2_terms"))
    gap = terms(plan.get("gap"))
    return planned, gap


def key_matches(key, term_set):
    """Мягкое сопоставление ключа с термином: равенство, подстрока или покрытие токенов."""
    nk = normalize(key)
    if not nk:
        return False
    if nk in term_set:
        return True
    ktoks = set(tokenize(key))
    for term in term_set:
        if term and (term in nk or nk in term):
            return True
        ttoks = set(tokenize(term))
        if ttoks and ttoks <= ktoks:
            return True
    return False


def label_added(keys, planned, gap):
    """Размечает добавленные ключи covered/manual и ловит gap-утечку."""
    labeled, gap_leak = [], []
    for key in keys:
        covered = key_matches(key, planned)
        labeled.append({"key": key, "origin": "covered" if covered else "manual"})
        if key_matches(key, gap):
            gap_leak.append(key)
    return labeled, gap_leak


def exp_key(entry):
    period = entry.get("period") or {}
    return (normalize(entry.get("company")), normalize(period.get("start")))


def diff_projects(base_projects, adapted_projects, label, planned, gap):
    """Диффит проекты записи опыта позиционно по индексу."""
    base_projects = base_projects or []
    adapted_projects = adapted_projects or []
    proj_entries, warnings, gap_leak = [], [], []

    if len(base_projects) != len(adapted_projects):
        warnings.append(
            f"«{label}»: изменилось число проектов "
            f"({len(base_projects)} → {len(adapted_projects)}) — проверить факты")

    for pi in range(min(len(base_projects), len(adapted_projects))):
        bp = base_projects[pi] or {}
        ap = adapted_projects[pi] or {}

        if normalize(bp.get("name")) != normalize(ap.get("name")):
            warnings.append(
                f"«{label}»: изменено название проекта (факт): "
                f"«{bp.get('name')}» → «{ap.get('name')}»")

        tech_added, tech_removed = list_diff(bp.get("technologies"), ap.get("technologies"))
        ach_changed, ach_added, ach_removed = align_achievements(
            bp.get("achievements"), ap.get("achievements"))

        tech_labeled, tech_leak = label_added(tech_added, planned, gap)
        gap_leak.extend(tech_leak)

        if tech_added or tech_removed or ach_changed or ach_added or ach_removed:
            proj_entries.append({
                "project": ap.get("name"),
                "technologies_added": tech_labeled,
                "technologies_removed": tech_removed,
                "achievements_changed": ach_changed,
                "achievements_added": ach_added,
                "achievements_removed": ach_removed,
            })

    return proj_entries, warnings, gap_leak


def diff_experience(base_exp, adapted_exp, planned, gap):
    """Матчит записи опыта по (company, period.start), проекты — позиционно."""
    base_by = {exp_key(e): e for e in (base_exp or [])}
    adapted_by = {exp_key(e): e for e in (adapted_exp or [])}

    entries, warnings, gap_leak = [], [], []

    for key, a in adapted_by.items():
        label = a.get("company") or "—"
        period = a.get("period") or {}
        if key not in base_by:
            warnings.append(f"Запись опыта добавлена целиком: «{label}» ({period.get('start')}) — проверить факты")
            continue
        b = base_by[key]

        if normalize(b.get("position")) != normalize(a.get("position")):
            warnings.append(
                f"«{label}»: изменена должность (факт): «{b.get('position')}» → «{a.get('position')}»")

        proj_entries, proj_warnings, proj_leak = diff_projects(
            b.get("projects"), a.get("projects"), label, planned, gap)
        warnings.extend(proj_warnings)
        gap_leak.extend(proj_leak)

        if proj_entries:
            entries.append({
                "company": a.get("company"),
                "position": a.get("position"),
                "period_start": period.get("start"),
                "projects": proj_entries,
            })

    for key, b in base_by.items():
        if key not in adapted_by:
            period = b.get("period") or {}
            warnings.append(
                f"Запись опыта удалена: «{b.get('company')}» ({period.get('start')}) — проверить факты")

    return entries, warnings, gap_leak


def diff_about(base_about, adapted_about):
    base_about = base_about or {}
    adapted_about = adapted_about or {}
    out = {}
    for field in ("summary", "motivation"):
        before, after = base_about.get(field), adapted_about.get(field)
        if normalize(before) != normalize(after):
            out[field] = {"before": before, "after": after}
    return out


def build_report(base, adapted, plan=None, base_label="", adapted_label="", plan_label=None):
    """Базовое и адаптированное резюме (dict) + опц. план (dict терминов) → diff-отчёт (dict)."""
    planned, gap = plan_key_index(plan) if plan else (set(), set())

    base_skills = base.get("skills") or {}
    adapted_skills = adapted.get("skills") or {}

    prof_added, prof_removed = list_diff(
        base_skills.get("professional"), adapted_skills.get("professional"))
    kw_added, kw_removed = list_diff(
        base_skills.get("target_keywords"), adapted_skills.get("target_keywords"))

    prof_labeled, prof_leak = label_added(prof_added, planned, gap)
    kw_labeled, kw_leak = label_added(kw_added, planned, gap)

    exp_entries, exp_warnings, exp_leak = diff_experience(
        base.get("experience"), adapted.get("experience"), planned, gap)

    about = diff_about(base.get("about"), adapted.get("about"))

    gap_leak = sorted(set(prof_leak) | set(kw_leak) | set(exp_leak), key=normalize)
    warnings = list(exp_warnings)
    if gap_leak:
        warnings.append(
            "Нарушение evidence-гейта: в резюме попали gap-ключи (не подтверждены опытом): "
            + ", ".join(gap_leak))

    tech_added_total = sum(
        len(p["technologies_added"]) for e in exp_entries for p in e["projects"])
    ach_changed_total = sum(
        len(p["achievements_changed"]) for e in exp_entries for p in e["projects"])

    return {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "base": base_label,
            "adapted": adapted_label,
            "plan": plan_label,
        },
        "summary": {
            "professional_added": len(prof_added),
            "professional_removed": len(prof_removed),
            "target_keywords_added": len(kw_added),
            "target_keywords_removed": len(kw_removed),
            "technologies_added": tech_added_total,
            "achievements_changed": ach_changed_total,
            "about_changed": len(about),
            "gap_leaks": len(gap_leak),
            "warnings": len(warnings),
        },
        "skills": {
            "professional_added": prof_labeled,
            "professional_removed": prof_removed,
            "target_keywords_added": kw_labeled,
            "target_keywords_removed": kw_removed,
        },
        "experience": exp_entries,
        "about": about,
        "gap_leak": gap_leak,
        "warnings": warnings,
    }
