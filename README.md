# foundary

Аналитическое хранилище проекта (ClickHouse) и backend перенесённых команд резюме-системы:
одна СУБД под домены `hh`/`rules`/`resume`/`analysis` и детерминированные Python-ядра сценариев
над ней. Запускается в контейнере агента на базе SDD Developer Kit.

---

## Навигация

- [Для агента или LLM: прочитай это первым](#для-агента-или-llm-прочитай-это-первым)
- [Что это за репозиторий и его границы](#что-это-за-репозиторий-и-его-границы)
- [Карта репозитория](#карта-репозитория)
- [Данные: четыре базы](#данные-четыре-базы)
- [Backend: команды и ядра](#backend-команды-и-ядра)
- [Быстрый старт](#быстрый-старт)
- [Подключения моделей и Codex runner](#подключения-моделей-и-codex-runner)
- [Инварианты (не ломать)](#инварианты-не-ломать)
- [Точки расширения](#точки-расширения)
- [Правила и процесс](#правила-и-процесс)

---

## Для агента или LLM: прочитай это первым

Этот блок существует, чтобы внешняя модель поняла репозиторий без веерного чтения файлов
и не потратила токены на угадывание.

- **Что это.** Backend + аналитическое хранилище. СУБД — **ClickHouse**, 4 базы данных.
  Прикладной код — **Python** в `tools/`. Оркестрация — **Makefile** и **Docker Compose**.
- **Локальная админка.** Интерфейс на React, API на FastAPI и прикладное хранилище PostgreSQL.
  Сбор вакансий (Airflow) ведёт соседний репозиторий `career-system`.
- **Источник истины о схеме БД** — [`docs/db/schema.sql`](./docs/db/schema.sql), и только он.
  Его ведёт навык `db-schema-keeper`. Структуру таблиц узнавай оттуда, а не из кода `tools/`.
- **Правила для агента** — [`CLAUDE.md`](./CLAUDE.md) (для Claude Code) и
  [`AGENTS.md`](./AGENTS.md) (для прочих агентов); оба подключают каталог
  [`rules/`](./rules). Перед `Read`/`Grep`/`Glob` действует **гейт чтения**
  ([`rules/reading-rules.md`](./rules/reading-rules.md)): читается только то, что названо явно;
  каталог `openspec/changes/archive/` не читается никогда.
- **Куда смотреть под задачу:**

| Задача | Файлы — и больше ничего |
|--------|-------------------------|
| Структура/миграция БД | [`docs/db/schema.sql`](./docs/db/schema.sql), [`migrations/sql/`](./migrations/sql), навык `db-schema-keeper` |
| Как устроены данные и домены | [`docs/db/README.md`](./docs/db/README.md) |
| Запуск, команды, окружение | [`Makefile`](./Makefile) (`make help`), [`docker-compose.yaml`](./docker-compose.yaml), [`.env.example`](./.env.example) |
| Подключения моделей и Codex runner | [Запуск и настройка подключений](#подключения-моделей-и-codex-runner) |
| Логика сценария (review/adapt/reject/…) | соответствующий каталог `tools/<домен>/` + слой `tools/store/` |
| Контракт команды агента | `.claude/commands/<команда>.md` |
| Контекст текущей работы | [`docs/tasks/`](./docs/tasks) |

---

## Что это за репозиторий и его границы

Проект — результат разделения большой системы на три репозитория. `foundary` владеет хранилищем
и backend-логикой; соседи поставляют в него данные и исторически владели сценариями.

| Репозиторий | Роль | Отношение к foundary |
|-------------|------|----------------------|
| `career-system` | Пайплайны Airflow: сбор, фильтрация, извлечение вакансий hh.ru | Пишет сырьё и результаты LLM-шагов в базу `hh` |
| `cv-system` | Исходная резюме-система (команды, ядра, правила) | Её данные и команды перенесены сюда; сам репозиторий становится legacy |
| **`foundary`** | **Аналитическое хранилище ClickHouse + backend перенесённых команд** | **Этот репозиторий** |

README соседа-поставщика: [`../career-system/README.md`](../career-system/README.md).

Поток данных и границы ответственности — `foundary` владеет **хранением и схемой**, соседи
владеют **движением данных** в него:

```
┌──────────────────────┐        ┌──────────────────┐
│ career-system        │        │ cv-system        │
│ (Airflow, hh.ru ETL) │        │ (legacy, резюме) │
└───────────┬──────────┘        └─────────┬────────┘
            │ запись в базу hh            │ перенос данных + команд
            │ (Connection hh_clickhouse)  │ (TSV → init-сервис)
            ▼                             ▼
   ┌─────────────────────────────────────────────────┐
   │ foundary  (ClickHouse, ЭТОТ репозиторий)          │
   │                                                   │
   │   базы:  hh  │ rules │ resume │ analysis           │
   │          ▲          backend-команды (tools/)       │
   │          └───────── read/write через tools/store/ ─┘
   └─────────────────────────────────────────────────┘
```

Направление развития: команды агента — временный слой, целевой backend — программный LLM-пайплайн
(RAG поверх домена `rules.*`). Детерминированные ядра в `tools/` переживут смену обёртки.

---

## Карта репозитория

| Путь | Что лежит | Когда читать |
|------|-----------|--------------|
| [`docs/db/schema.sql`](./docs/db/schema.sql) | Источник истины о структуре всех 4 баз (DDL + `COMMENT` + `Changelog`) | Любой вопрос «какие таблицы/поля есть» |
| [`docs/db/README.md`](./docs/db/README.md) | Назначение доменов, перенос Postgres → ClickHouse, порты | Понять модель данных целиком |
| [`docs/db/data/`](./docs/db/data) | Перенесённые данные в TSV (`hh`/`rules`/`resume`), по файлу на таблицу | Разобраться, чем наполняются таблицы |
| [`migrations/sql/`](./migrations/sql) | Идемпотентные DDL-миграции (`CREATE … IF NOT EXISTS`) | Накат схемы, добавление таблиц |
| [`tools/store/`](./tools/store) | Слой доступа к ClickHouse: клиент + репозитории чтения/записи | Любая работа команд с БД |
| `tools/{review,resume,adapt,reject,cover,publish,diff}/` | Детерминированные ядра сценариев + оркестраторы `run_*.py` | Логика конкретной команды |
| [`tools/db/apply.sh`](./tools/db/apply.sh) | Скрипт init-сервиса: накат миграций + загрузка данных | Как наполняется том ClickHouse |
| [`tools/make-lint/check.sh`](./tools/make-lint/check.sh) | Линтер объёма целей Makefile (норма 30 строк) | Правки `Makefile` |
| [`tools/host-runner/`](./tools/host-runner) | Раннер, вызываемый агентом из контейнера на хосте | Интеграция агент ↔ хост |
| [`.claude/commands/`](./.claude/commands) | Контракты команд агента (resume-parse, resume-review, …) | Что делает команда и чем управляется |
| [`.claude/skills/`](./.claude/skills) | Навыки (db-schema-keeper, openspec-*) | Протоколы работы агента |
| [`rules/`](./rules) | Правила кода, документации, git, Docker, архитектуры | Перед любой задачей |
| [`openspec/`](./openspec) | Управление изменениями (OpenSpec); `changes/archive/` — читать запрещено | Предложение/проработка изменений |
| [`docs/tasks/`](./docs/tasks) | Документы-постановки задач с принятыми решениями | Контекст и история решений |
| [`Makefile`](./Makefile) | Единая точка входа: `init`, `db-*`, `backend-venv`, 8 команд | Как что-либо запустить |
| [`docker-compose.yaml`](./docker-compose.yaml) | ClickHouse + одноразовый init-сервис наполнения тома | Инфраструктура данных |

---

## Данные: четыре базы

Каждый домен — отдельная база ClickHouse. Подробности и правила переноса —
в [`docs/db/README.md`](./docs/db/README.md).

| База | Назначение | Источник |
|------|------------|----------|
| `hh` | Сырьё вакансий hh.ru и результаты LLM-шагов | `career-system` (Airflow) |
| `rules` | Реестр правил резюме (категории, правила, роли, паки) | `cv-system` |
| `resume` | Канонические резюме с версиями | `cv-system` |
| `analysis` | Аналитические артефакты сценариев поверх `resume`/`hh` | Прогоны команд (append-only) |

ClickHouse-особенности, которые отличают схему от Postgres: нет внешних ключей (связи — в `COMMENT`),
нет автоинкремента (`id = max(id)+1`), нет `ON CONFLICT`/`SERIAL`. Артефакты append-only — движок
`MergeTree`.

---

## Backend: команды и ядра

Восемь перенесённых команд cv-system. Вход — каноническое резюме из `resume.*` (и при необходимости
вакансия из `hh.*`), выход — артефакты в `analysis.*`. Файлового слоя `output/` больше нет.

| Команда / `make`-цель | Ядро | Выход |
|-----------------------|------|-------|
| `resume-parse` | `tools/resume/` | `resume.*` (новая версия) |
| `review` (resume-review) | `tools/review/` | `analysis.resume_review` |
| `adapt-plan` / `adapt-save` (resume-adapt) | `tools/adapt/` | `analysis.adapt_plan` |
| `adapt-plan-point` (resume-adapt-point) | `tools/adapt/` | `analysis.adapt_plan` (mode=point) |
| `adapt-diff` (resume-adapt-diff) | `tools/diff/` | производный отчёт, в БД не пишется |
| `reject-analysis` | `tools/reject/` | `analysis.reject_analysis` |
| `cover-letter` | `tools/cover/` | `analysis.cover_letter` |
| `hh-publish` | `tools/publish/` | `analysis.publication` (dry-run) |

Весь доступ к БД идёт через [`tools/store/`](./tools/store) — клиент и репозитории на домен.
Детерминированные ядра не ходят в БД напрямую. Точные аргументы целей — в комментариях `Makefile`.

---

## Быстрый старт

Требуется Docker и Python 3. Переменные окружения — в `.env` (шаблон
[`.env.example`](./.env.example)).

```bash
make init          # подготовка проекта: .env, каталоги, SSH-ключ, инструменты SDD
make db-up         # поднять ClickHouse (foundary-clickhouse)
make db-apply      # накатить миграции и загрузить данные (одноразовый init-сервис)
make backend-venv  # создать venv бэкенда из tools/requirements.txt
make help          # список всех целей с описаниями
```

Работа с данными:

```bash
make db-psql       # clickhouse-client внутри контейнера
make db-down       # остановить (том состояния сохраняется)
make db-reset      # снести вместе с томом (ОСТОРОЖНО: данные теряются)
```

Хостовые порты — из диапазона проекта **11100–11199**: HTTP ClickHouse `11123`, нативный `11190`.

---

## Подключения моделей и Codex runner

На хосте создайте файлы локальных секретов и запустите админку:

```bash
python3 tools/admin/setup_runtime_secrets.py
make admin-up
```

Скрипт сохраняет существующие файлы с правами `0600`. По умолчанию они лежат в
`secrets/admin-runtime`, куда указывает `ADMIN_RUNTIME_SECRETS_DIR` из [`.env.example`](./.env.example).
Если каталог задан в `.env`, передайте тот же путь через `--directory`. `master.key` нужен для
расшифровки ключей провайдеров после обновления и восстановления базы. Храните его копию отдельно
от резервной копии админки. При потере файла потребуется повторно ввести ключи провайдеров.

Откройте `/connections` по локальному адресу админки (`http://127.0.0.1:11180` при стандартном
`ADMIN_HTTP_PORT`). Для провайдера OpenAI-compatible укажите полную ссылку HTTPS на
`/chat/completions`, идентификатор модели и, при необходимости, ключ. Для модели на хосте
с Docker Desktop используйте имя `host.docker.internal` в адресе, доступном из контейнера.
Пустое поле «Новый ключ» сохраняет прежний ключ. Очистка выполняется отдельным флажком.
Сохраните подключение и нажмите «Проверить готовность». Этот запрос отправляет провайдеру
короткое синтетическое сообщение.

Для Codex runner установите Codex CLI на хосте и войдите в аккаунт. В переменной `MODEL`
укажите идентификатор модели, доступной аккаунту:

```bash
python3 -m venv .local/admin-venv
.local/admin-venv/bin/python -m pip install .
codex login
.local/admin-venv/bin/foundary-codex-runner check
.local/admin-venv/bin/foundary-codex-runner run \
  --url http://127.0.0.1:11180 \
  --token-file secrets/admin-runtime/runner.token \
  --model "$MODEL"
```

Команда `check` проверяет наличие CLI, авторизацию и изоляцию. Для нескольких моделей повторите
`--model`. Оставьте процесс запущенным и сохраните подключение типа «Codex runner на хосте» с одним
из этих идентификаторов. Кнопка «Обновить статусы» показывает потерю связи после истечения heartbeat.
При смене модели существующие операции сохраняют выбор из снимка. Для запуска с другим исполнителем
создайте новую операцию.

---

## Инварианты (не ломать)

- **Схема БД меняется только через `db-schema-keeper`.** `docs/db/schema.sql` — единственный
  источник истины; каждая правка структуры сопровождается миграцией в `migrations/sql/` и строкой
  в `Changelog` внутри `schema.sql`. Иначе схема и миграции расходятся, а том наполняется неверно.
- **Том ClickHouse наполняет только init-сервис** `foundary-clickhouse-init` (`make db-apply`).
  Ручное применение миграций в работающем контейнере запрещено ([DOCK-014](./rules/docker.md)):
  ручное наполнение не воспроизводится и теряется при пересоздании тома.
- **Миграции идемпотентны и append-only.** Существующие файлы миграций не редактируются —
  добавляется новый `Version<ts>_*.sql`.
- **Домен `analysis` — только вперёд.** Таблицы создаются пустыми и наполняются новыми прогонами;
  бэкофилла исторических `output/*` нет (решение задачи 001).
- **Коммиты — формат `{CODE}-NNN: описание`** ([GIT-009](./rules/git-rules.md)), без служебных
  подписей LLM-агентов ([GIT-012](./rules/git-rules.md)). Коммит и push — только по явному запросу.
- **Секреты в `.env`, он не коммитится.** Версионируется только `.env.example`
  ([DOCK-010](./rules/docker.md)).

---

## Точки расширения

- **Новая таблица или поле:** навык `db-schema-keeper` → правка `docs/db/schema.sql` → новая
  миграция в `migrations/sql/` → строка `Changelog` → обновить `docs/db/README.md` → проверить
  `make db-reset && make db-up && make db-apply`.
- **Новая команда backend:** ядро в `tools/<домен>/` + оркестратор `run_*.py` + репозиторий в
  `tools/store/` + цель в `Makefile` (≤ 30 строк на цель — [MAKE-001](./rules/makefile-rules.md))
  + контракт в `.claude/commands/`.
- **Изменение `Makefile`:** перед отправкой обязателен прогон `sh tools/make-lint/check.sh`
  ([MAKE-004](./rules/makefile-rules.md)).

---

## Правила и процесс

Перед любой задачей агент читает каталог [`rules/`](./rules) — он подключён в контекст через
[`CLAUDE.md`](./CLAUDE.md) и [`AGENTS.md`](./AGENTS.md):

- [Документация](./rules/documentation-rules.md), [Терминология](./rules/terminology.md),
  [Чтение документов](./rules/reading-rules.md), [Makefile](./rules/makefile-rules.md);
- Архитектура: [Clean Architecture](./rules/clean-architecture.md), [CQRS](./rules/cqrs.md),
  [DDD](./rules/ddd.md), [Docker](./rules/docker.md);
- Процесс: [Git](./rules/git-rules.md).

Изменения ведутся через OpenSpec (каталог [`openspec/`](./openspec), навыки `opsx:*`).
Документация, комментарии и ответы — на русском языке ([DOC-001](./rules/documentation-rules.md)).
