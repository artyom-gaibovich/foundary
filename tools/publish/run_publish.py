#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Оркестратор команды hh-publish под ClickHouse.

Читает каноническое резюме из resume.* (version_label) и собирает план публикации
(экраны мастера создания или блоки точечной правки) из маппинга mapping.py. По умолчанию —
dry-run: детерминированная офлайн-сборка плана через plan.py, без сети и Playwright. С флагом
`--apply` — живой прогон через браузер под сессией hh (live.py + hh_client.py): резолв
справочников hh и отправка запросов. Результат прогона пишется в analysis.publication (+шаги).

Безопасность: `--apply` — необратимое внешнее действие; `--publish` (видимость «всем
работодателям») выставляется только при полном покрытии резюме. Сессия hh заводится отдельно
(`make hh-login`).

Примеры:
    python3 tools/publish/run_publish.py Version20260912121500                       # dry-run
    python3 tools/publish/run_publish.py Version20260912121500 --photo-id 198671182 --apply --publish
"""

import argparse
import logging
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)
sys.path.insert(0, HERE)

from store import resume_repo, publication_repo   # noqa: E402
from store.client import get_client               # noqa: E402
import plan as plan_core                           # noqa: E402

logger = logging.getLogger("publish")


def _env_int(name):
    v = os.environ.get(name)
    try:
        return int(v) if v else None
    except ValueError:
        return None


def _build_dry_run(resume, args, create_mode):
    """Офлайн-план без сети: справочники не разрешаются, запросы не шлются."""
    if create_mode:
        return plan_core.build_create_plan(resume, photo_id=args.photo_id, want_publish=args.publish)
    return plan_core.build_edit_plan(resume, args.resume_hash, photo_id=args.photo_id,
                                     want_publish=args.publish)


def _run_live(resume, args, create_mode, report):
    """Живой прогон через браузер под сессией hh: резолв справочников + отправка."""
    import live
    from hh_client import HhClient, SESSION_FILE

    session = args.session or SESSION_FILE
    with HhClient(session_file=session, headless=not args.no_headless) as client:
        if create_mode:
            plan = live.build_create_plan(resume, client, photo_id=args.photo_id,
                                          want_publish=args.publish)
            report["plan"] = plan
            want_pub = args.publish
            if want_pub and not plan_core.publish_ready(plan["coverage"]):
                want_pub = False
                logger.error("Гейт покрытия: резюме неполное (нет %s) — создаю, но видимость "
                             "НЕ выставляю. Дополни резюме и повтори.",
                             ", ".join(plan_core.missing_coverage(plan["coverage"])))
            results = live.execute_create(client, plan, want_publish=want_pub)
            created = (results.get("create") or {}).get("resume_hash")
            if created:
                plan["resume_hash"] = created
        else:
            plan = live.build_plan(resume, client, resume_hash=args.resume_hash,
                                   photo_id=args.photo_id, want_publish=args.publish)
            report["plan"] = plan
            if args.publish and not args.photo_id:
                logger.warning("Фото не задано (--photo-id), а оно обязательно для видимого резюме.")
            results = live.apply_plan(client, plan, want_publish=args.publish)
        report["apply_results"] = results
        report["resume_state"] = live.resume_state(results)


def _report_summary(report, resume_version, candidate, create_mode):
    plan = report.get("plan") or {}
    if create_mode:
        cov = plan.get("coverage") or {}
        ready = plan_core.publish_ready(cov)
        print("Покрытие: " + ", ".join(
            f"{k}={'✓' if cov.get(k) else '—'}" for k in plan_core.REQUIRED_COVERAGE))
        print(f"Шагов в плане: {len(plan.get('steps') or [])} | готово к публикации: "
              + ("да" if ready else f"нет (нет: {', '.join(plan_core.missing_coverage(cov))})"))
    else:
        print(f"Блоков правки: {len(plan.get('blocks') or {})} | записей опыта (preview): "
              f"{len(plan.get('experience_preview') or [])}")
    state = report.get("resume_state")
    if state:
        print("Состояние резюме на hh: "
              f"status={state.get('status')} publishState={state.get('publishState')} "
              f"percent={state.get('percent')} видимо={state.get('hasPublicVisibility')} "
              f"можно_публиковать={state.get('canPublishOrUpdate')}")


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Публикация резюме на hh: dry-run (план в analysis.publication) или живой прогон (--apply).")
    ap.add_argument("resume_version", help="Метка версии резюме (resume.resume.version_label).")
    ap.add_argument("--candidate", help="Слаг кандидата — уточнитель версии.")
    ap.add_argument("--variant", help="Вариант версии — уточнитель.")
    ap.add_argument("--resume-hash", help="Hash существующего резюме hh (режим правки); без него — создание с нуля.")
    ap.add_argument("--title", help="Переопределить заголовок резюме для публикации (сохранённую версию не меняет; "
                                    "нужно, когда резюме с исходным заголовком на hh уже есть — DUPLICATE title).")
    ap.add_argument("--photo-id", type=int, default=_env_int("HH_PHOTO_ID"),
                    help="Id уже загруженного фото (нужно для полной публикации); env HH_PHOTO_ID.")
    ap.add_argument("--publish", action="store_true",
                    help="Выставить видимость «всем работодателям» (аналог публикации).")
    ap.add_argument("--apply", action="store_true",
                    help="Живая отправка в hh через браузер (без него — dry-run).")
    ap.add_argument("--session", help="Файл сессии hh (storage_state); по умолчанию secrets/hh_session.json или HH_SESSION_FILE.")
    ap.add_argument("--no-headless", action="store_true", help="Показать окно браузера при живом прогоне.")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)

    client = get_client()
    resume = resume_repo.read_resume_canonical(client, args.resume_version, args.candidate, args.variant)

    if args.title:
        resume.setdefault("desired_position", {})["title"] = args.title

    create_mode = not args.resume_hash
    report = {
        "mode": "live" if args.apply else "dry-run",
        "kind": "create" if create_mode else "edit",
        "publish_visibility": bool(args.publish),
    }

    if args.apply:
        try:
            _run_live(resume, args, create_mode, report)
        except RuntimeError as e:
            logger.error("Живой прогон прерван: %s", e)
            return 1
    else:
        report["plan"] = _build_dry_run(resume, args, create_mode)

    candidate = args.candidate or (resume.get("meta") or {}).get("candidate_slug")
    publication_id = publication_repo.save_publication(
        client, report, args.resume_version, candidate, photo_id=args.photo_id)

    print(f"Публикация записана: analysis.publication id={publication_id} "
          f"(mode={report['mode']}, kind={report['kind']})")
    print(f"Резюме: {args.resume_version} (кандидат {candidate})")
    _report_summary(report, args.resume_version, candidate, create_mode)
    if not args.apply:
        print("Живая публикация (отправка в браузере) — отдельный шаг: повтори с --apply.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
