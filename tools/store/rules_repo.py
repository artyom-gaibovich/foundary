"""Чтение правил и паков ролей из домена rules.

Домен rules — единый источник правил составления резюме (миграция из файлов cv-system
rules/categories/*.json и rules/roles/* в ClickHouse). Здесь только чтение: категории правил
(CR, PLAT, EV, KW, FX, CL, …) и пак роли (стек, архетипы, красные флаги, специфика, примеры «О себе»)
с разрешением по seniority и падением на роль `_general`.

Потребители — шаги адаптации и валидации, которым правила нужны как вход LLM-части
(tools/rules/show.py рендерит набор для агента; детерминированные движки берут id правил отсюда же).
"""

from __future__ import annotations

GENERAL_ROLE = "_general"


def fetch_categories(client, categories=None):
    """Карточки категорий из rules.category (id → name/purpose/kind/role_agnostic).

    categories — перечень id (пусто — все). Возвращает dict по id в порядке запроса.
    """
    if categories:
        res = client.query(
            "SELECT id, name, purpose, kind, role_agnostic FROM rules.category "
            "WHERE id IN {ids:Array(String)} ORDER BY id",
            parameters={"ids": list(categories)},
        )
    else:
        res = client.query(
            "SELECT id, name, purpose, kind, role_agnostic FROM rules.category ORDER BY id")
    return {row["id"]: dict(row) for row in res.named_results()}


def fetch_rules(client, categories):
    """Правила перечисленных категорий из rules.rule, по возрастанию (category_id, ord).

    Возвращает список dict с полями id, category_id, severity, check_method, statement,
    rationale, detector, example_bad, example_good, ord.
    """
    if not categories:
        return []
    res = client.query(
        "SELECT id, category_id, severity, check_method, statement, rationale, detector, "
        "example_bad, example_good, ord FROM rules.rule "
        "WHERE category_id IN {ids:Array(String)} ORDER BY category_id, ord, id",
        parameters={"ids": list(categories)},
    )
    return [dict(row) for row in res.named_results()]


def fetch_rule_ids(client, category):
    """Коды правил одной категории (для детерминированных движков и метаданных артефактов)."""
    res = client.query(
        "SELECT id FROM rules.rule WHERE category_id = {c:String} ORDER BY ord, id",
        parameters={"c": category},
    )
    return [row[0] for row in res.result_rows]


def _select_pack(client, role_id, seniority):
    """Строка rules.role_pack для роли с разрешением по seniority (иначе пак `*`)."""
    rows = list(client.query(
        "SELECT id, role_id, pack_key, name, seniority, experience, description, positioning "
        "FROM rules.role_pack WHERE role_id = {r:String}",
        parameters={"r": role_id},
    ).named_results())
    if not rows:
        return None
    if seniority:
        for row in rows:
            if row["seniority"] == seniority:
                return dict(row)
    for row in rows:
        if row["seniority"] == "*":
            return dict(row)
    return dict(rows[0])


def _child_texts(client, table, pack_id):
    res = client.query(
        f"SELECT text FROM rules.{table} WHERE pack_id = {{p:UInt64}} ORDER BY position",
        parameters={"p": pack_id},
    )
    return [row[0] for row in res.result_rows]


def _grouped_stack(client, pack_id):
    """Стек пака, сгруппированный по stack_group с сохранением порядка позиций."""
    res = client.query(
        "SELECT stack_group, item FROM rules.role_pack_stack WHERE pack_id = {p:UInt64} "
        "ORDER BY position",
        parameters={"p": pack_id},
    )
    groups = {}
    for group, item in res.result_rows:
        groups.setdefault(group, []).append(item)
    return groups


def _about_examples(client, pack_id):
    res = client.query(
        "SELECT bad, good FROM rules.role_pack_about_example WHERE pack_id = {p:UInt64} "
        "ORDER BY position",
        parameters={"p": pack_id},
    )
    return [{"bad": bad, "good": good} for bad, good in res.result_rows]


def fetch_role_pack(client, role_id, seniority=None):
    """Пак роли из rules.role_pack (+дети) с падением на `_general`.

    role_id — id роли (meta.target_role); seniority — уточнитель (middle/senior/…). Если пака роли
    нет — берётся пак `_general`. Возвращает dict с полями пака и списками stack/archetypes/
    red_flags/specifics/about_examples либо None, если нет даже `_general`.
    """
    pack = _select_pack(client, role_id, seniority) if role_id else None
    resolved_from = role_id
    if pack is None and role_id != GENERAL_ROLE:
        pack = _select_pack(client, GENERAL_ROLE, seniority)
        resolved_from = GENERAL_ROLE
    if pack is None:
        return None
    pack_id = pack["id"]
    pack["resolved_from"] = resolved_from
    pack["fallback"] = resolved_from == GENERAL_ROLE and role_id not in (None, GENERAL_ROLE)
    pack["stack"] = _grouped_stack(client, pack_id)
    pack["archetypes"] = _child_texts(client, "role_pack_archetype", pack_id)
    pack["red_flags"] = _child_texts(client, "role_pack_red_flag", pack_id)
    pack["specifics"] = _child_texts(client, "role_pack_specific", pack_id)
    pack["about_examples"] = _about_examples(client, pack_id)
    return pack
