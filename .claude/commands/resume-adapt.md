---
description: Нишевая адаптация резюме под спрос ниши (частотка из hh.*) — новая версия в resume и план в analysis.adapt_plan
argument-hint: <version_label> [--search-query ниша] [--sources ...] [профиль]
---

# Команда: нишевая адаптация резюме

Точка входа для адаптации базового резюме под агрегированный спрос ниши. Реализует UC-001.
Перенесена из cv-system и переведена с файлов `output/` на хранилище foundary: вход — версия
резюме из `resume.*`, выходы — новая версия в `resume.*` и план в `analysis.adapt_plan`.
Спрос ниши больше не читается из внешних CSV Prospector: БД общая, поэтому частотный анализ
собирается прямым SQL по `hh.*` на лету.

---

## Навигация

- [Что делает](#что-делает)
- [Аргументы](#аргументы)
- [Действия](#действия)
- [Результат в БД](#результат-в-бд)
- [Версионирование](#версионирование)

---

## Что делает

Берёт базовую версию резюме и частотный спрос ниши, собранный прямым SQL по `hh.*` (`skills` —
теги `key_skills`; `requirements`, `responsibilities`, `nice_to_have` — леммы LLM-разбора с
df/df_pct), насыщает резюме частотными навыками и требованиями **строго в пределах подтверждённого
опыта** и сохраняет новую версию. Ключи, востребованные нишей, но не подтверждённые резюме (gap),
в резюме не добавляются — только показываются. Детерминированный отбор (covered/gap, список
навыков под кэп) — ядро `tools/adapt`; частотный анализ (лемматизация, df/tf) — `tools/adapt/frequency.py`
поверх выборки `tools/store/frequency_repo.py`; насыщение формулировок (канал 2) — LLM-шаг агента
поверх плана.

---

## Аргументы

Вход: `$ARGUMENTS` —

1. `version_label` базового резюме (`resume.resume.version_label`) — обязателен;
2. фильтры ниши частотки `hh.*` (все опциональны, повторяют формы DAG `word_frequency`):
   - `--search-query` — значение `hh.vacancies.search_query` (пусто — вся база);
   - `--experience` — коды опыта `noExperience` | `between1And3` | `between3And6` | `moreThan6`
     (можно повторить; пусто — любой опыт);
   - `--min-df` — минимальная документная частота (по умолчанию `2`);
   - `--min-token-len` — минимальная длина слова (по умолчанию `3`);
   - `--sources` — источники `skills requirements responsibilities nice_to_have`
     (по умолчанию все четыре — нужны для полного плана);
   - `--extract-prompt-id` — какой разбор брать (`0` — последний);
3. опционально профиль сборки: `monster` | `techie` | `balance` (по умолчанию `balance`).

Если `version_label` не задан — запросить у пользователя. Целевая роль берётся из резюме или уточняется.

---

## Действия

1. Убедиться, что есть venv: `make backend-venv`.
2. **Гейт валидации:** `make review VERSION=<base>`. Если гейт `fail` — остановиться, показать
   отчёт и вопросы кандидату, адаптацию не запускать. Продолжать при `pass`/`weak`.
3. Построить план (рабочий вход) прямым SQL по `hh.*`: `make adapt-plan VERSION=<base>
   SEARCH_QUERY='<ниша>' OUT=/tmp/adapt_plan.json ADAPT_ARGS='--profile <профиль>'`. Фильтры
   `--experience`, `--min-df`, `--min-token-len`, `--extract-prompt-id` и нестандартный набор
   `--sources` передаются через `ADAPT_ARGS` (набор по умолчанию — все четыре источника).
4. Применить план к копии резюме (LLM-шаг): канал 1 — covered skills → `skills.professional` под
   кэп; канал 2 — covered-термины → `technologies` проектов и переформулировка `achievements`/
   `summary`, **не меняя фактов**; gap не вписывать. Собрать канонический JSON новой версии.
5. Сохранить новую версию: `make resume-parse JSON=/tmp/adapted.json PARSE_ARGS='--variant <v>'` —
   запомнить напечатанный `version_label` (это `result_version`).
6. Записать план в БД: `make adapt-save PLAN=/tmp/adapt_plan.json BASE=<base> CANDIDATE=<slug>
   RESULT=<version_label из шага 5> SAVE_ARGS='--mode niche --source-ref <prefix>'`.
7. Показать покрытие ниши, gap-ключи и новую версию; провести ревью с пользователем.

Файлы `output/` не используются: выходы — версия в `resume.*` и строки в `analysis.*`.

---

## Результат в БД

- `resume.*` — новая версия резюме (адаптированный документ), её `version_label` = `result_version`;
- `analysis.adapt_plan` (+ `adapt_term` каналов 1/2, `adapt_gap`) — план адаптации; `result_version`
  связывает план с порождённой версией резюме. Сам адаптированный документ в `analysis` не дублируется.

---

## Версионирование

| Версия | Дата | Задача | Агент | Модель | Описание изменений |
|--------|------|--------|-------|--------|--------------------|
| 1.0.0 | 2026-10-03 | Задача 001: перенос команд cv-system под ClickHouse | Claude Code | Claude Opus 4.8 | Начальное создание в foundary: вход — версия из `resume.*`, выходы — новая версия в `resume.*` (через `resume-parse`/`save_resume_canonical`) и план в `analysis.adapt_plan` (+дети) вместо файлов `output/adapt/`; детерминированное ядро `tools/adapt/plan.py`, шаги `make adapt-plan` (рабочий план-файл) и `make adapt-save` (запись артефакта с `result_version`); порт сверен с эталонным Plan (покрытие совпадает) |
| 1.1.0 | 2026-10-06 | Запрос пользователя: убрать зависимость от CSV Prospector, собирать частотку SQL по общей БД | Claude Code | Claude Opus 4.8 | Вход частотки переведён с внешних CSV Prospector (`--artifacts-dir`/`--prefix`) на прямой SQL по `hh.*`: добавлены `tools/store/frequency_repo.py` (выборка текстов разбора и тегов `key_skills` под фильтром `search_query`/`experience`, SQL повторяет DAG `word_frequency`) и `tools/adapt/frequency.py` (лемматизация pymorphy3 + df/df_pct/tf, строки в форме `words.csv`/`skills.csv`). `plan.build_plan` принимает готовые строки спроса вместо путей к CSV; удалены `resolve_artifacts`/`read_csv_rows`; `meta.artifacts` заменён на `meta.niche` (фильтры запроса). Аргументы команды переведены на формы DAG (`--search-query`, `--experience`, `--min-df`, `--min-token-len`, `--sources`, `--extract-prompt-id`); цель `make adapt-plan` пересобрана (`SEARCH_QUERY`/`SOURCES`, прочие фильтры через `ADAPT_ARGS`); в `tools/requirements.txt` добавлен `pymorphy3` |
