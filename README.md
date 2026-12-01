# Foundary

[![Последний релиз](https://img.shields.io/github/v/release/artyom-gaibovich/foundary?style=flat-square&label=%D1%80%D0%B5%D0%BB%D0%B8%D0%B7&color=2563eb&logo=github)](https://github.com/artyom-gaibovich/foundary/releases/latest)
[![Python 3.11 и новее](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](#разработка)
[![Docker Compose v2](https://img.shields.io/badge/Docker%20Compose-v2-2496ED?style=flat-square&logo=docker&logoColor=white)](#запуск-с-нуля)

**Локальная админка для поиска работы на hh.ru.** Собирайте вакансии, изучайте требования работодателей, адаптируйте резюме и получайте уведомления о совпадениях.

---

## Навигация

- [Возможности](#возможности)
- [Запуск с нуля](#запуск-с-нуля)
- [Обновление и остановка](#обновление-и-остановка)
- [Подключения моделей](#подключения-моделей)
- [Работа с вакансиями](#работа-с-вакансиями)
- [Хранилища и порты](#хранилища-и-порты)
- [Разработка](#разработка)
- [Публикация релиза](#публикация-релиза)

## Возможности

| Задача | Что можно сделать |
|--------|-------------------|
| Резюме | Импортировать, проверить и адаптировать резюме под требования из сохранённого снимка спроса |
| Вакансии и спрос | Собирать вакансии hh.ru и анализировать требования по выбранным фильтрам |
| Совпадения | Настроить подписку по принятой версии резюме и получать уведомления через Web Push |
| Сопроводительные письма | Подготовить письмо по ссылке на вакансию или по её описанию |

## Запуск с нуля

Понадобятся Docker с Compose v2, Make и Python 3.11 или новее. При первой сборке Docker скачивает базовые образы, зависимости и Chromium для работы с hh.ru. Выполняйте команды из корня репозитория.

1. Создайте `.env` из [шаблона](./.env.example). Повторный запуск оставляет существующий файл без изменений.

   ```bash
   make init-env
   ```

   Для нового стенда задайте свои пароли `ADMIN_PG_PASSWORD` и `CLICKHOUSE_PASSWORD` до запуска контейнеров. Порты и каталог секретов можно изменить в том же файле.

1. Подготовьте ключ шифрования и токен исполнителя, затем запустите стек.

   ```bash
   python3 tools/admin/setup_runtime_secrets.py
   make admin-up
   ```

   При изменении `ADMIN_RUNTIME_SECRETS_DIR` передайте тот же путь в `setup_runtime_secrets.py --directory`. На Linux каталог и файлы секретов должны быть доступны пользователю контейнера с UID `1000`. Сохраните резервную копию `master.key` для расшифровки ключей провайдеров после восстановления базы.

1. Проверьте готовность и откройте админку по адресу [http://127.0.0.1:11180](http://127.0.0.1:11180). Если меняли `ADMIN_HTTP_PORT`, используйте свой порт.

   ```bash
   curl --fail http://127.0.0.1:11180/health/ready
   ```

   Ожидаемый ответ — `{"ready":true}`. При сбое проверьте состояние контейнеров и журнал миграций.

   ```bash
   docker compose -f docker-compose.yaml ps -a
   docker compose -f docker-compose.yaml logs foundary-postgres-init foundary-admin-api
   ```

1. Для **новой установки с пустыми томами** примените схему ClickHouse и активируйте запись в PostgreSQL через штатную сверку.

   ```bash
   make db-schema
   make admin-verify
   ```

   В ответе сверки должны быть `"verified":true` и `"rows":0`. Скопируйте значение `report_hash` и подставьте его в команду.

   ```bash
   make admin-cutover ADMIN_ARGS='--expected-report-hash ВСТАВЬТЕ_REPORT_HASH --confirm-source-quiesced'
   curl --fail http://127.0.0.1:11180/api/storage
   ```

   Поле `backend` должно стать `postgres`. Для установки с историческими данными выполните [перенос и сверку существующего хранилища](./docs/admin-ui-execution/02-operations.md#перенос-и-переключение).

## Обновление и остановка

На уже настроенном стенде `make admin-up` пересобирает приложение и применяет новые миграции PostgreSQL. `make admin-stop` останавливает админку, её исполнителей и PostgreSQL. Команда `make db-down` останавливает основной стек, включая ClickHouse. Эти команды сохраняют постоянные тома.

Порядок резервного копирования, обновления и восстановления описан в [инструкции эксплуатации](./docs/admin-ui-execution/02-operations.md). Для просмотра технических событий и поиска по идентификатору запроса см. [инструкцию по журналам](./docs/runtime-logging.md).

> **Важно:** `make db-apply` загружает исторические данные с очисткой соответствующих таблиц ClickHouse. `make db-reset` удаляет тома баз и файлов. Для первоначального запуска пустого стенда используйте `make db-schema`.

## Подключения моделей

Откройте раздел «Подключения» (`/connections`). Для OpenAI-compatible укажите URL до `/chat/completions`, идентификатор модели и ключ при необходимости. При запуске модели на хосте с Docker Desktop используйте `host.docker.internal` в адресе. Сохраните подключение и выполните «Проверить готовность».

Для подключения Codex runner установите Codex CLI на хосте, задайте `MODEL` идентификатором доступной модели и запустите исполнитель.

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

Оставьте процесс запущенным. В админке создайте подключение «Codex runner на хосте» с тем же идентификатором модели. При нестандартном порте или каталоге секретов подставьте свои значения.

## Работа с вакансиями

### Сбор hh.ru

Подготовьте браузер на хосте, войдите в hh.ru и включите сборщик.

```bash
make backend-venv
.venv/bin/playwright install chromium
make hh-login
make hh-collection-up
```

`make hh-login` сохраняет сессию в `secrets/hh_session.json` и копирует её в каталог `ADMIN_RUNTIME_SECRETS_DIR`. Откройте раздел «Сбор вакансий» и выполните разовый сбор или запустите сохранённое задание. При истечении сессии обновите её командой `make hh-login` и повторите запуск из истории.

### Спрос, совпадения и письма

- В разделе спроса сохраните фильтры, рассчитайте выборку и выберите источник требований. Для выделенных вакансий можно запустить ручное извлечение и пересчитать выборку по использованному промпту. Сохраните снимок для адаптации резюме.
- В разделе «Совпадения» создайте подписку, привязав принятую версию резюме, сохранённую настройку отбора и модель оценки. Сборщик оценит подходящие карточки после сбора. Для уведомлений на телефоне настройте [HTTPS и Web Push](./docs/vacancy-web-push.md).
- В разделе «Письмо по ссылке» можно загрузить карточку hh.ru или вставить описание и выбрать принятую версию резюме для письма.

## Хранилища и порты

| Компонент | Назначение | Порт на хосте |
|-----------|------------|---------------|
| Админка | Интерфейс React и API FastAPI | `11180` |
| PostgreSQL | Резюме и версии, настройки, очередь, подписки и история операций | `11132` |
| ClickHouse | Каталог вакансий `hh` и исторические домены `rules`, `resume`, `analysis` | `11123` (HTTP), `11190` (нативный протокол) |
| Тома файлов и резервных копий | Импорты, экспорты и резервные копии админки | — |

Порты по умолчанию публикуются на `127.0.0.1`. Состав сервисов и томов определён в [Docker Compose](./docker-compose.yaml), переменные — в [шаблоне окружения](./.env.example). Подробности схемы ClickHouse см. в [документации хранилища](./docs/db/README.md).

## Разработка

| Путь | Содержимое |
|------|------------|
| [`src/foundary/`](./src/foundary) | Прикладной код Python, API и фоновые исполнители |
| [`frontend/`](./frontend) | Веб-интерфейс |
| [`migrations/admin/`](./migrations/admin) и [`migrations/sql/`](./migrations/sql) | Миграции PostgreSQL и ClickHouse |
| [`tools/`](./tools) | Команды оператора и исторические сценарии ClickHouse |
| [`openspec/specs/`](./openspec/specs) | Действующие требования |

Команда `make help` показывает цели запуска, миграций и перенесённых сценариев. Для проверки интерфейса вне Docker понадобится Node.js с npm.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[test]'
make admin-test
npm --prefix frontend ci
npm --prefix frontend run build
```

Для тестов с PostgreSQL задайте `FOUNDARY_TEST_DATABASE_URL` для отдельного тестового экземпляра с правами на создание баз. Для интеграционных тестов сбора задайте `FOUNDARY_TEST_COLLECTION_CH_PORT` для отдельного ClickHouse с пустым каталогом. Для тестов экспорта PDF укажите в `FOUNDARY_EXPORT_FONT_DIR` каталог с `NotoSans-Regular.ttf` и `NotoSans-Bold.ttf`, если они установлены вне стандартного для приложения каталога `/usr/share/fonts/truetype/noto`. Правила работы с репозиторием описаны в [AGENTS.md](./AGENTS.md).

Файлы `.env`, `secrets/`, `.local/`, сборочный каталог Python `build/` и локальные выгрузки `out/resumes/` исключены из Git.

## Публикация релиза

1. Сверьте номер версии в [`pyproject.toml`](./pyproject.toml), [`frontend/package.json`](./frontend/package.json) и [`frontend/package-lock.json`](./frontend/package-lock.json). Запустите проверки из раздела [«Разработка»](#разработка) и убедитесь, что нужный коммит уже в `main` на GitHub.
1. Откройте [форму создания релиза](https://github.com/artyom-gaibovich/foundary/releases/new). В **Choose a tag** создайте тег `vX.Y.Z` с номером версии, например `v0.1.1`. В **Target** выберите `main`.
1. Укажите заголовок `Foundary vX.Y.Z`, добавьте описание изменений и нажмите **Publish release**. Бейдж в начале README обновится после обновления кэша Shields.io.
