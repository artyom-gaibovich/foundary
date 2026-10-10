#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Шаг rules-show: выгружает читаемый набор правил из rules.* как вход LLM-части адаптации.

Делает «загрузку правил из БД» воспроизводимой: один вызов печатает ровно тот набор категорий
(CR/PLAT/EV/KW/…) и пак роли (стек, архетипы, красные флаги, специфика, примеры «О себе»), которые
агент обязан применить при адаптации/валидации. Источник — домен rules (store.rules_repo); текст
идёт в stdout Markdown-ом, персональных данных не содержит. Чистый Python 3.

Пример:
    python3 tools/rules/show.py --categories KW CR EV PLAT --role go_developer --seniority senior
"""

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)

from store import rules_repo              # noqa: E402
from store.client import get_client       # noqa: E402

DEFAULT_CATEGORIES = ["KW", "CR", "EV", "PLAT"]


def _emit(lines, text):
    lines.append(text)


def render_rules(order, categories_meta, rules):
    """Markdown по правилам, сгруппированным по категориям в порядке order."""
    lines = []
    by_cat = {}
    for rule in rules:
        by_cat.setdefault(rule["category_id"], []).append(rule)
    for cat_id in order:
        meta = categories_meta[cat_id]
        items = by_cat.get(cat_id, [])
        _emit(lines, f"## {cat_id} — {meta['name']}")
        _emit(lines, "")
        _emit(lines, meta["purpose"])
        _emit(lines, "")
        for rule in items:
            _emit(lines, f"### {rule['id']} [{rule['severity']}, {rule['check_method']}]")
            _emit(lines, "")
            _emit(lines, rule["statement"])
            if rule.get("rationale"):
                _emit(lines, "")
                _emit(lines, f"> **Зачем:** {rule['rationale']}")
            if rule.get("detector"):
                _emit(lines, "")
                _emit(lines, f"> **Детектор:** {rule['detector']}")
            if rule.get("example_bad"):
                _emit(lines, "")
                _emit(lines, f"- Плохо: {rule['example_bad']}")
            if rule.get("example_good"):
                _emit(lines, f"- Хорошо: {rule['example_good']}")
            _emit(lines, "")
    return lines


def render_pack(pack):
    """Markdown по паку роли (стек/архетипы/красные флаги/специфика/примеры «О себе»)."""
    lines = []
    title = f"## Пак роли — {pack['name']}"
    if pack.get("seniority") and pack["seniority"] != "*":
        title += f" ({pack['seniority']})"
    _emit(lines, title)
    _emit(lines, "")
    if pack.get("fallback"):
        _emit(lines, "> **Внимание:** пак запрошенной роли не найден — применён `_general`.")
        _emit(lines, "")
    for key, label in (("experience", "Опыт"), ("description", "Описание"),
                       ("positioning", "Позиционирование")):
        if pack.get(key):
            _emit(lines, f"- **{label}:** {pack[key]}")
    _emit(lines, "")
    if pack.get("stack"):
        _emit(lines, "### Стек")
        _emit(lines, "")
        for group, items in pack["stack"].items():
            _emit(lines, f"- **{group}:** {', '.join(items)}")
        _emit(lines, "")
    for key, label in (("archetypes", "Архетипы достижений"), ("red_flags", "Красные флаги"),
                       ("specifics", "Специфика роли")):
        values = pack.get(key) or []
        if values:
            _emit(lines, f"### {label}")
            _emit(lines, "")
            for value in values:
                _emit(lines, f"- {value}")
            _emit(lines, "")
    examples = pack.get("about_examples") or []
    if examples:
        _emit(lines, "### Примеры «О себе»")
        _emit(lines, "")
        for ex in examples:
            if ex.get("bad"):
                _emit(lines, f"- Плохо: {ex['bad']}")
            if ex.get("good"):
                _emit(lines, f"- Хорошо: {ex['good']}")
        _emit(lines, "")
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(description="Выгрузка правил из rules.* для шага адаптации/валидации.")
    ap.add_argument("--categories", nargs="+", default=list(DEFAULT_CATEGORIES),
                    help="Категории правил (по умолчанию KW CR EV PLAT).")
    ap.add_argument("--role", help="Роль пака (meta.target_role); иначе пак роли не выводится.")
    ap.add_argument("--seniority", help="Уточнитель пака роли (middle/senior/…).")
    ap.add_argument("--no-pack", action="store_true", help="Не выводить пак роли даже при --role.")
    args = ap.parse_args(argv)

    client = get_client()
    categories_meta = rules_repo.fetch_categories(client, args.categories)
    missing = [c for c in args.categories if c not in categories_meta]
    if missing:
        print(f"Ошибка: нет категорий в rules.category: {', '.join(missing)}", file=sys.stderr)
        return 1
    rules = rules_repo.fetch_rules(client, args.categories)

    out = [f"# Правила адаптации из rules.* ({', '.join(args.categories)})", ""]
    out += render_rules(args.categories, categories_meta, rules)

    if args.role and not args.no_pack:
        pack = rules_repo.fetch_role_pack(client, args.role, args.seniority)
        if pack is None:
            print(f"Ошибка: нет пака роли {args.role!r} и нет `_general`", file=sys.stderr)
            return 1
        out += render_pack(pack)

    print("\n".join(out).rstrip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
