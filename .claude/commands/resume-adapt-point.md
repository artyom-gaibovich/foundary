---
description: Точечная адаптация резюме под одну вакансию hh (спрос из hh.*) — новая версия в resume и план в analysis.adapt_plan (mode=point)
argument-hint: <version_label> <vacancy_id> [профиль] [политика-достоверности]
---

# Команда: точечная адаптация резюме под вакансию

Точка входа для адаптации базового резюме под требования одной конкретной вакансии. Реализует
UC-002. Перенесена из cv-system и переведена на хранилище foundary: базовое резюме — из `resume.*`,
спрос вакансии — из `hh.*` (вместо CSV Prospector), выходы — новая версия в `resume.*` и план в
`analysis.adapt_plan` (mode=point).

---

## Навигация

- [Что делает](#что-делает)
- [Аргументы](#аргументы)
- [Действия](#действия)
- [Результат в БД](#результат-в-бд)
- [Версионирование](#версионирование)

---

## Что делает

Берёт базовую версию резюме и спрос одной вакансии hh (`key_skills` + разбор на `requirements`/
`responsibilities`/`nice_to_have` из `hh.vacancy_extractions`), прицельно затачивает резюме под её
требования и сохраняет новую версию. Приоритет ключей задаёт поле вакансии, а не частотка ниши.
Судьба неподтверждённых опытом ключей (gap) зависит от политики достоверности: показ (`honest`),
кандидаты на добор (`augment`) или инжект сверх опыта (`overreach`). Детерминированный отбор — ядро
`tools/adapt`; насыщение формулировок под `vacancy_demand` — LLM-шаг агента.

---

## Аргументы

Вход: `$ARGUMENTS` —

1. `version_label` базового резюме (`resume.resume.version_label`);
2. `vacancy_id` — строковый hh-id вакансии (`hh.vacancies.vacancy_id`);
3. опционально профиль плотности: `monster` | `techie` | `balance` (по умолчанию `balance`);
4. опционально политика достоверности: `honest` | `augment` | `overreach` (по умолчанию `honest`).

Если чего-то не хватает — запросить у пользователя. Целевая роль берётся из `title` вакансии,
резюме или уточняется.

---

## Действия

1. Убедиться, что есть venv: `make backend-venv`.
2. **Гейт валидации:** `make review VERSION=<base>`. При `fail` — остановиться. Иначе продолжать.
3. Построить план (рабочий вход): `make adapt-plan-point VERSION=<base> VACANCY=<vacancy_id>
   OUT=/tmp/adapt_point.json ADAPT_ARGS='--profile <профиль> --fidelity <режим>'`.
4. Применить план к копии резюме (LLM-шаг): канал 1 — covered `key_skills` → `skills.professional`
   под кэп; канал 2 — covered-термины → `technologies` проектов и переформулировка `achievements`/
   `summary` под `vacancy_demand.*_phrases`. В `honest`/`augment` факты не менять; в `overreach` —
   инжект по `inject`. Прогнать через правила правдоподобия (`rules.rule` категории CR + пак роли).
5. Сохранить новую версию: `make resume-parse JSON=/tmp/adapted.json PARSE_ARGS='--variant <v>'` —
   запомнить `version_label` (это `result_version`).
6. Записать план в БД: `make adapt-save PLAN=/tmp/adapt_point.json BASE=<base> CANDIDATE=<slug>
   RESULT=<version_label из шага 5> SAVE_ARGS='--mode point --source-ref <vacancy_id>'`.
7. Показать покрытие требований вакансии, gap-ключи (и кандидатов на добор / инжектированное) и
   новую версию; провести ревью с пользователем.

Файлы `output/` не используются: выходы — версия в `resume.*` и строки в `analysis.*`.

---

## Результат в БД

- `resume.*` — новая версия резюме, её `version_label` = `result_version`;
- `analysis.adapt_plan` (mode=point) с `fidelity`, `overall_pct` и `source_ref`=`vacancy_id`
  (+ `adapt_term` каналов 1/2 с полем вакансии в `source`, `adapt_gap` с `channel`). `result_version`
  связывает план с порождённой версией резюме.

---

## Версионирование

| Версия | Дата | Задача | Агент | Модель | Описание изменений |
|--------|------|--------|-------|--------|--------------------|
| 1.0.0 | 2026-10-03 | Задача 001: перенос команд cv-system под ClickHouse | Claude Code | Claude Opus 4.8 | Начальное создание в foundary: спрос вакансии переведён с CSV Prospector на чтение из `hh.*` (`hh.vacancies` + `hh.vacancy_extractions`) по `vacancy_id`; выходы — новая версия в `resume.*` и план в `analysis.adapt_plan` (mode=point) вместо `output/adapt/PlanPoint*`; ядро `tools/adapt/plan_point.py`, слой `store/vacancy_repo.py`, шаги `make adapt-plan-point` и `make adapt-save --mode point`; таблицы `adapt_*` расширены под оба режима (fidelity, overall_pct, channel, df_pct Nullable) |
