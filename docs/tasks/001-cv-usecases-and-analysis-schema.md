# Задача 001: домен analysis + перенос команд cv-system под ClickHouse

Добавить в хранилище foundary таблицы под артефакты сценариев cv-system (валидация,
адаптация, разбор отказа, сопроводительные письма, публикация) и перенести Claude-команды
cv-system так, чтобы они читали каноническое резюме и писали результаты в ClickHouse, а не
в файлы `output/`.

> Документ-постановка под запуск в отдельной сессии. Решения, помеченные **[РЕШИТЬ]**,
> нужно подтвердить с пользователем до реализации.

---

## Навигация

- [Контекст](#контекст)
- [Проблема](#проблема)
- [Часть A: домен analysis (новые таблицы)](#часть-a-домен-analysis-новые-таблицы)
- [Часть B: перенос и адаптация команд](#часть-b-перенос-и-адаптация-команд)
- [Открытые решения](#открытые-решения)
- [Критерии приёмки](#критерии-приёмки)
- [Соглашения и ограничения](#соглашения-и-ограничения)
- [Ссылки](#ссылки)
- [Версионирование](#версионирование)

---

## Контекст

Репозитории после разделения:

- **career-system** — пайплайны Airflow (сбор/фильтр/извлечение вакансий hh), поставляют данные
  в ClickHouse через Connection `hh_clickhouse`.
- **foundary** (этот репозиторий) — аналитическое хранилище ClickHouse. Сейчас три базы:
  `hh` (вакансии), `rules` (реестр правил резюме), `resume` (канонические резюме с версиями).
- **cv-system** (`/Users/artyomguybov/GolandProjects/cv-system`) — резюме-система: Claude-команды
  (сценарии), детерминированные ядра `tools/*`, правила `rules/categories/*.json`. Её данные
  (`rules`, `resume`) уже перенесены в ClickHouse foundary; файловые артефакты сценариев — нет.

Структура БД ведётся навыком **db-schema-keeper**: источник истины — `docs/db/schema.sql`,
пошаговые миграции — `migrations/sql/VersionYYYYMMDDHHmmss_*.sql`, накат — сервисом
`foundary-clickhouse-init` (`make db-apply`).

---

## Проблема

Команды cv-system — это сценарии (Use Case). Их результаты сейчас лежат файлами в `output/` и
**нигде не отражены в БД**. Проверено: `cv-system/docs/db/schema.sql` содержит только домены
`rules` и `resume`, домена под артефакты сценариев нет вовсе — это не потеря при переносе, а
непроработанная часть модели.

Непокрытые артефакты (каталог в cv-system → сценарий → категория правил):

| Артефакт | Каталог | Команда / UC | Правила |
|----------|---------|--------------|---------|
| Валидация резюме (вердикт по пунктам, гейт адаптации) | `output/review/` | `resume-review` / UC-001 | FX |
| План адаптации (нишевой/точечный) | `output/adapt/` (`Plan*`, `PlanPoint*`) | `resume-adapt`, `resume-adapt-point` / UC-001, UC-002 | KW, CR, EV, PLAT |
| Разбор отказа (гипотезы причины) | `output/reject/` | `reject-analysis` / UC-003 | RJ |
| Сопроводительное письмо | `output/cover-letters/` | `cover-letter` | CL |
| Публикация на hh (план/лог шагов) | `output/publish/` | `hh-publish` / UC-004 | HHP |
| Diff адаптации «было → стало» | `output/diff/` | `resume-adapt-diff` | — (производное) |

`resume-parse` отдельной таблицы не требует — его результат это и есть каноническое резюме
(уже домен `resume`).

---

## Часть A: домен analysis (новые таблицы)

Завести новую базу ClickHouse **`analysis`** — артефакты сценариев поверх `resume` и `hh`.
Таблицы append-only (каждый прогон — отдельный датированный артефакт, историю храним) →
движок `MergeTree`. Связи логические (ClickHouse без FK) — описывать в `COMMENT`:

- на резюме — по натуральному ключу **`resume_version`** (`resume.resume.version_label`,
  напр. `Version20260912121500`) + при необходимости `candidate_slug`;
- на вакансию — по **`vacancy_id`** (строковый hh-id, `hh.vacancies.vacancy_id`), когда есть.

Суррогатные `id` — `UInt64` (в ClickHouse нет автоинкремента; при переносе/вставке присваивать
`max(id)+1`, как в пайплайнах career-system — см. `career-system/dags/career_hh/db.py`).

Предлагаемый состав (финализировать через db-schema-keeper, сверяя с реальными JSON в `output/`):

### analysis.resume_review  (+ дети)
Из `output/review/*.json` (ключи `meta/summary/gate/sections/fx_rules_used`).
- `resume_review(id, resume_version, target_role, generated_at DateTime64(6,'UTC'), rules,
  overall_prelim, achievements_total Int32, hollow_achievements Int32, thin_achievements Int32,
  hollow_ratio Float64, low_depth_ratio Float64, cross_job_similarity_avg Float64,
  gate_proceed Bool, gate_reason)`
- `review_experience(review_id, position Int32, experience_ref, verdict Enum8('concrete','thin','hollow'), note)`
- `review_finding(review_id, kind, text, position Int32)` — universal-следствия, клише, декоративные метрики
- `review_cross_job_pair(review_id, job_a, job_b, similarity Float64)`
- `review_duplicate_skill_group(review_id, position Int32, skill)`

### analysis.adapt_plan  (+ дети)
Из `output/adapt/Plan*.json` и `PlanPoint*.json` (ключи `meta/coverage/channel1_skills/channel2_terms/gap`).
- `adapt_plan(id, resume_version, result_version, mode Enum8('niche','point'), profile, cap Int32,
  target_role, generated_at, source_ref, skills_pct_weighted Float64, skills_covered Int32,
  skills_gap Int32, channel2_covered Int32, gap_total Int32)` — `source_ref`: каталог частотки
  (niche) или csv/`vacancy_id` вакансии (point); `result_version` — версия, созданная адаптацией.
- `adapt_term(plan_id, channel UInt8 /*1=skills,2=terms*/, term, df_pct Float64, raw, covered Bool, source, position Int32)`
- `adapt_gap(plan_id, term, df_pct Float64, source, position Int32)`

### analysis.reject_analysis  (+ дети)
Из `output/reject/*.json` (ключи `meta/rejection/coverage/vacancy_demand/gap/hypotheses/gate`).
- `reject_analysis(id, resume_version, vacancy_id Nullable, generated_at, mode, rejection_source,
  target_role, rejection_class, carries_cause Bool, skills_pct Float64, overall_pct Float64,
  skills_covered Int32, skills_gap Int32, channel2_covered Int32, gap_total Int32,
  gate_reconstructed Bool, gate_note)`
- `reject_hypothesis(reject_id, hyp_id, source, class, statement, signal, terms_json, prelim_score Int32,
  confidence_prelim, recommended_fix, llm_confidence Nullable, llm_rank Nullable(Int32), llm_note Nullable, prelim_rank Int32)`
- `reject_gap(reject_id, term, df_pct Float64, source, position Int32)`
- `reject_signal(reject_id, kind Enum8('external','content','boilerplate'), text, position Int32)`

### analysis.cover_letter
Из `output/cover-letters/Cover*.md|.txt` (метаданные в шапке md).
- `cover_letter(id, resume_version, vacancy_id Nullable, vacancy_title, employer, platform,
  credibility_policy Enum8('honest','augment','overreach'), generated_at, body_md, body_txt)`

### analysis.publication  (+ дети)
Из `output/publish/Publish*.json` (ключи `generated_at/mode/publish_visibility/plan{resolved,steps,coverage}`).
- `publication(id, resume_version, candidate_slug, generated_at, mode Enum8('create','update'),
  visibility Bool, hh_resume_hash Nullable, photo_id Nullable, coverage_json)`
- `publication_step(publication_id, position Int32, step, status, detail)`

### analysis.adapt_diff — **[РЕШИТЬ]**
`output/diff/` — производный отчёт «было → стало». Возможно, в БД не нужен (пересобирается из
двух версий резюме). Либо хранить сводку (added/removed по каналам). По умолчанию — **не заводить**.

### Порядок работ A
1. Навыком db-schema-keeper дополнить `docs/db/schema.sql` базой `analysis` и таблицами (с COMMENT).
2. Добавить миграцию `migrations/sql/Version<ts>_create_database_analysis.sql` (идемпотентно).
3. **[РЕШИТЬ]** Бэкофилл: перенести существующие артефакты `cv-system/output/{review,adapt,reject,
   cover-letters,publish}` в TSV и грузить (как делали для `rules`/`resume`), либо оставить таблицы
   пустыми (наполнятся новыми прогонами). Если бэкофилл — написать конвертеры JSON→TSV и дополнить
   `tools/db/apply.sh` и `docs/db/data/analysis/`.
4. Дописать changelog в `schema.sql`; обновить `docs/db/README.md` (таблица доменов).
5. Проверить: `make db-reset && make db-up && make db-apply`, затем счётчики/осиротелость как в FNDR-001.

---

## Часть B: перенос и адаптация команд

Перенести 8 команд cv-system и адаптировать под ClickHouse: вход — каноническое резюме из БД
(`resume.*`), выход — артефакты в `analysis.*`, вместо файлов `output/`.

Команды и их зависимости (cv-system):

| Команда | Навык | Дет. ядро | Входы сейчас | Выход сейчас |
|---------|-------|-----------|--------------|--------------|
| `resume-parse` | resume-structure | `tools/resume` | файл резюме | `output/resumes/*.json` → **resume.\*** |
| `resume-review` | resume-review | `tools/resume` (`make review`) | resume.json | `output/review/*` → **analysis.resume_review** |
| `resume-adapt` | resume-adapt-niche | `tools/adapt` | resume.json + частотка Prospector | `output/adapt/Plan*` + новая версия |
| `resume-adapt-point` | resume-adapt-point | `tools/adapt` | resume.json + csv вакансии | `output/adapt/PlanPoint*` + новая версия |
| `resume-adapt-diff` | — | `tools/adapt` | 2 резюме | `output/diff/*` |
| `reject-analysis` | reject-analysis | `tools/reject` | resume.json + вакансия + отказ | `output/reject/*` → **analysis.reject_analysis** |
| `cover-letter` | cover-letter | — | resume.json + вакансия | `output/cover-letters/*` → **analysis.cover_letter** |
| `hh-publish` | hh-publish | `tools/publish` (Playwright) | resume.json | `output/publish/*` → **analysis.publication** |

Адаптация (общий паттерн):
- **Чтение резюме** из БД: собрать каноническую JSON-структуру резюме из `resume.*` по
  `version_version`/`candidate_slug` (обратная сборка нормализованной модели в JSON, который ждут
  `tools/*`). Вероятно, нужен хелпер `resume_version → canonical JSON`.
- **Чтение вакансии** (reject/cover-letter/adapt-point): из `hh.*` по `vacancy_id` вместо CSV/URL —
  переиспользовать то, что собирает Airflow (vacancies + vacancy_extractions).
- **Запись результата** в `analysis.*` (клиент clickhouse-connect, вставка + `max(id)+1`),
  вместо файлов `output/`.
- Правила (`rules/categories/*.json`) уже в БД (`rules.*`) — **[РЕШИТЬ]** читать их из БД или
  оставить файловыми в cv-system.

**[РЕШИТЬ] Где живут команды и ядра `tools/*`:**
- Вариант 1 (рекоменд.): команды + навыки + `tools/*` переезжают в foundary (единый backend поверх
  своей БД). Плюс: всё в одном месте; минус: тащить Playwright/Make-инфраструктуру.
- Вариант 2: команды остаются в cv-system, но репойнтятся на ClickHouse foundary (чтение/запись в БД).
  Плюс: меньше переноса; минус: cv-system остаётся зависимым от внешней БД.

### Порядок работ B
1. Зафиксировать решение по размещению команд и по чтению правил (см. открытые решения).
2. Ввести слой доступа к БД (по образцу `career-system/dags/career_hh/db.py`): клиент
   clickhouse-connect, хелперы чтения резюме/вакансии и записи артефактов.
3. По одной команде: переключить вход на БД, выход — на `analysis.*`; сохранить контракты
   `tools/*` (детерминированные ядра не переписывать без необходимости).
4. Проверить на одном резюме сквозной прогон каждой команды (запись артефакта в БД).

---

## Открытые решения

Все решения приняты пользователем 2026-10-03:

1. **[РЕШЕНО]** Размещение команд/`tools/*` — **вариант 1** (переносить в foundary).
2. **[РЕШЕНО]** Правила — **читать из ClickHouse `rules.*`** (файлы `rules/categories/*.json` командам не нужны).
3. **[РЕШЕНО]** Бэкофилл — **нет, только вперёд** (таблицы `analysis.*` создаются пустыми).
4. **[РЕШЕНО]** `analysis.adapt_diff` — **не заводить** (diff пересобирается из двух версий резюме).
5. **[РЕШЕНО]** Имя базы — **`analysis`**.

---

## Критерии приёмки

- `analysis` и её таблицы описаны в `docs/db/schema.sql` (с COMMENT), покрыты миграцией, накатываются
  `make db-apply` без ошибок; `docs/db/README.md` обновлён.
- Если выбран бэкофилл — счётчики строк совпадают с числом артефактов в `output/*`, нет осиротелых
  ссылок (`resume_version` есть в `resume.resume`, `vacancy_id` — в `hh.vacancies`).
- Каждая из 8 команд в сквозном прогоне на одном резюме читает вход из БД и пишет результат в
  `analysis.*` (кроме `resume-parse` → `resume.*`).

---

## Соглашения и ограничения

- БД: только через db-schema-keeper (schema.sql — источник истины, миграции в `migrations/sql/`).
- ClickHouse: нет FK/ON CONFLICT/SERIAL; append-only артефакты — `MergeTree`; при необходимости
  «последней версии» — `ReplacingMergeTree(updated_at)` + `FINAL`; id = `max(id)+1`.
- Docker/Make/доки — по правилам foundary (`rules/docker.md`, `rules/makefile-rules.md`,
  `rules/documentation-rules.md`); коммиты — `{CODE}-NNN:` (GIT-009), без служебных подписей (GIT-012).

---

## Ссылки

- Команды cv-system: `/Users/artyomguybov/GolandProjects/cv-system/.claude/commands/*.md`
- Навыки/ядра: `cv-system/.claude/skills/*`, `cv-system/tools/*`
- Сценарии: `cv-system/docs/use-cases/uc-00{1..4}/`
- Правила-категории: `cv-system/rules/categories/{fx,kw,cr,ev,plat,rj,cl,hhp}.json`
- Текущая схема foundary: `docs/db/schema.sql`; миграции: `migrations/sql/`
- Образец доступа к ClickHouse из кода: `career-system/dags/career_hh/db.py`

---

## Версионирование

| Версия | Дата | Задача | Агент | Модель | Описание изменений |
|--------|------|--------|-------|--------|--------------------|
| 1.0.0 | 2026-10-03 | Постановка: домен analysis + перенос команд cv-system под ClickHouse | Claude Code | Claude Opus 4.8 | Начальное создание: инвентаризация артефактов сценариев cv-system, предложение домена `analysis` (resume_review, adapt_plan, reject_analysis, cover_letter, publication + дети), план переноса/адаптации 8 команд, открытые решения и критерии приёмки |
| 1.1.0 | 2026-10-03 | Задача 001: реализация Части A и начала Части B | Claude Code | Claude Opus 4.8 | Зафиксированы принятые решения (вариант 1, правила из ClickHouse, только вперёд, имя `analysis`, без `adapt_diff`). Выполнена Часть A: домен `analysis` (15 таблиц) в `schema.sql`, миграция `Version20261003120004`, обновлён `docs/db/README.md`, накат проверен. Начата Часть B: слой доступа `tools/store/` и перенос первой команды `resume-review` (ядро `tools/review`, оркестратор `run_review.py`, команда и цели `make backend-venv`/`make review`), сквозной прогон подтверждён. Состав таблиц уточнён по реальным JSON: `review_achievement` вложен по проектам, `verdict_prelim`=`specific/thin/low_depth`, `overall_prelim`=`pass/weak/fail` |
| 1.2.0 | 2026-10-03 | Задача 001: перенос команд resume-parse и resume-adapt | Claude Code | Claude Opus 4.8 | В слой доступа добавлены запись резюме (`resume_repo.save_resume_canonical`) и запись плана (`adapt_repo.save_adapt_plan`). Перенесены и проверены сквозняком: `resume-parse` (ядро `tools/resume/validate.py` + `run_parse.py` → новая версия `resume.*`, round-trip идентичен; `make resume-parse`) и `resume-adapt` niche (ядро `tools/adapt/plan.py` + `run_plan.py`/`run_save.py`, два шва `make adapt-plan`/`make adapt-save`; покрытие совпало с эталонным Plan — 70.6%/32/8/111; `adapt_plan.result_version → resume.resume` резолвится). Перенесено 3 из 8 команд; остаются resume-adapt-point, resume-adapt-diff, reject-analysis, cover-letter, hh-publish |
| 1.3.0 | 2026-10-03 | Задача 001: перенос resume-adapt-point | Claude Code | Claude Opus 4.8 | Добавлен общий слой `store/vacancy_repo.py` (спрос вакансии из `hh.vacancies` + `hh.vacancy_extractions`). Перенесён и проверен сквозняком `resume-adapt-point` (ядро `tools/adapt/plan_point.py` + `run_plan_point.py`, `make adapt-plan-point`): спрос — из `hh.*` по `vacancy_id`, запись в `analysis.adapt_plan` mode=point. Таблицы `analysis.adapt_plan/adapt_term/adapt_gap` эволюционированы под оба режима (миграция 120004 + schema.sql): `adapt_plan` +`fidelity` +`overall_pct`, `adapt_gap` +`channel`, `df_pct` в `adapt_term`/`adapt_gap` → `Nullable`. Перенесено 4 из 8 команд; остаются resume-adapt-diff, reject-analysis, cover-letter, hh-publish |
| 1.4.0 | 2026-10-03 | Задача 001: перенос reject-analysis | Claude Code | Claude Opus 4.8 | Перенесён и проверен сквозняком `reject-analysis` (ядро `tools/reject/analyze.py` переиспользует точечный матчинг `plan_point`; `store/reject_repo.py`; `make reject-analysis VERSION= VACANCY= REJECTION=`): резюме — из `resume.*`, вакансия — из `hh.*`, сигнал глубины RJ-007 — из `analysis.resume_review` (через `review_repo.fetch_latest_review`), запись в `analysis.reject_analysis` + `reject_hypothesis`/`reject_gap`/`reject_signal` (классы отказа, ранжированные гипотезы, сигналы по типам). `analysis.reject_gap.df_pct` ослаблен до `Nullable` (точечный матчинг без df_pct). Перенесено 5 из 8 команд; остаются resume-adapt-diff, cover-letter, hh-publish |
| 1.5.0 | 2026-10-03 | Задача 001: перенос cover-letter, resume-adapt-diff, hh-publish (Часть B завершена) | Claude Code | Claude Opus 4.8 | Перенесены и проверены сквозняком последние 3 команды: `cover-letter` (`store/cover_repo.py`, `make cover-letter` → `analysis.cover_letter`, метаданные вакансии из `hh.*`; текст — LLM-шаг агента), `resume-adapt-diff` (`tools/diff/diff.py` + `run_diff.py`, `make adapt-diff` — производный отчёт по двум версиям `resume.*`, термины плана из `adapt_repo.fetch_plan_terms`, в БД не пишется) и `hh-publish` (офлайн-сборка плана `tools/publish/mapping.py` + `plan.py`, `store/publication_repo.py`, `make hh-publish` → `analysis.publication` + `publication_step`, dry-run; живая отправка через Playwright в перенос не входит — отдельный шаг с сессией hh). Все 8 команд читают вход из БД и пишут результат в `analysis.*`/`resume.*` — критерий приёмки Части B выполнен |
