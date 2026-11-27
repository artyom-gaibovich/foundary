.PHONY: help init init-host init-env init-dirs init-gitignore init-ssh-key init-ssh-config \
	openspec-init db-up db-apply db-down db-reset db-psql backend-venv review resume-parse resume-md \
	adapt-plan adapt-plan-point adapt-save adapt-diff reject-analysis cover-letter hh-publish hh-login \
	rules-show vacancy-fetch

# Инфраструктура данных проекта описана в docker-compose.yaml (он подключает файл
# окружения агента через include). Все цели БД ходят через него явным -f, чтобы не
# зависеть от того, какой compose-файл выберет docker по умолчанию.
COMPOSE_DB = docker compose -f docker-compose.yaml

.DEFAULT_GOAL := help

# Список целей собирается из комментариев вида '## описание' в самом Makefile:
# описание живёт рядом с целью, поэтомуновая цель попадает в вывод без правки в двух местах.
help: ## Список команд с описаниями
	@printf 'Команды окружения SDD Developer Kit:\n\n'
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| sed 's/:.*## /|/' \
		| awk -F'|' '{printf "  make %-16s %s\n", $$1, $$2}'
	@printf '\nПорядок установки и переменные окружения — в README.md проекта kit'"'"'а.\n'

# Значение переменной из .env: файл заполняется пользователем и на момент первого
# запуска init может быть неполным, поэтому пустое значение заменяется умолчанием
# из .env.example. Разбор построчный, а не через include: .env — файл секретов,
# и его содержимое не должно попадать в пространство имён переменных make.
env_value = $$(sed -n 's/^$(1)=//p' .env 2>/dev/null | tail -n 1)

# Разбор SSH-переменных из .env с умолчаниями. Собран в одном месте и переиспользуется
# шагами подготовки: значения не расходятся между шагами, а добавление переменной не
# требует править каждый шаг. Каждый шаг подставляет присвоения в начало своей строки
# рецепта — переменные shell не переживают переход к следующей строке.
ssh_vars = ssh_key="$(call env_value,SSH_KEY)"; ssh_key="$${ssh_key:-.ssh/id_ed25519}"; \
	ssh_config="$(call env_value,SSH_CONFIG)"; ssh_config="$${ssh_config:-.ssh/config}"; \
	git_host="$(call env_value,GIT_HOST)"; \
	git_user="$(call env_value,GIT_USER)"; git_user="$${git_user:-git}"; \
	container_ssh="$(call env_value,CONTAINER_SSH_DIR)"; container_ssh="$${container_ssh:-/home/claude/.ssh}"

# Единая точка входа подготовки: хостовая часть и инструменты SDD. Под-цели вызываются
# рецептом, а не перечислены зависимостями: зависимости при make -j пошли бы параллельно,
# а обе под-цели пишут в общие файлы корня проекта.
init: ## Полная подготовка проекта: хостовая часть и инструменты SDD
	@$(MAKE) --no-print-directory init-host
	@$(MAKE) --no-print-directory openspec-init
	@echo "Готово. Дальше: заполнить .env (GIT_HOST, CLAUDE_PROFILE) и создать каталог профиля в .claude-accounts/"

# Хостовая часть подготовки — всё, что делается до контейнера: файл секретов, каталоги ключей
# и профилей, записи в .gitignore, SSH-ключ проекта и конфигурация SSH для git-хоста. Шаги
# вызываются рецептом, а не перечислены зависимостями: зависимости при make -j пошли бы
# параллельно, а шаги пишут в общие файлы корня проекта.
#
# Цель остаётся отдельной: хостовую подготовку повторяют после заполнения .env, не трогая
# развёртывание инструментов SDD.
init-host: ## Хостовая подготовка: .env, каталоги, SSH-ключ и конфигурация SSH, .gitignore
	@$(MAKE) --no-print-directory init-env
	@$(MAKE) --no-print-directory init-dirs
	@$(MAKE) --no-print-directory init-gitignore
	@$(MAKE) --no-print-directory init-ssh-key
	@$(MAKE) --no-print-directory init-ssh-config

# Файл секретов. Существующий .env не перезаписывается: в нём заполненные пользователем значения,
# а .env.example — только умолчания.
init-env: ## Создать .env из .env.example
	@if [ -f .env ]; then \
		echo "  .env уже существует — оставлен без изменений"; \
	else \
		cp .env.example .env; \
		echo "  создан .env из .env.example"; \
	fi

# Каталоги ключей и профилей аккаунтов. Права 700 на .ssh — требование ssh-клиента: с более
# широкими правами он отказывается работать с лежащим внутри ключом.
init-dirs: ## Создать каталоги .ssh и .claude-accounts
	@mkdir -p .ssh .claude-accounts
	@chmod 700 .ssh

# Записи в .gitignore. Каждая добавляется однократно: повторный прогон находит её точным
# совпадением строки и пропускает. Перевод строки дописывается перед записью, если файл им
# не заканчивается, — иначе запись склеилась бы с последней строкой.
init-gitignore: ## Добавить в .gitignore .env, .ssh/ и .claude-accounts/
	@touch .gitignore
	@for entry in .env .ssh/ .claude-accounts/; do \
		grep -qxF "$$entry" .gitignore >/dev/null 2>&1 && continue; \
		[ -s .gitignore ] && [ -n "$$(tail -c 1 .gitignore)" ] && printf '\n' >> .gitignore; \
		printf '%s\n' "$$entry" >> .gitignore; \
		echo "  в .gitignore добавлено: $$entry"; \
	done

# SSH-ключ проекта. Существующий ключ не перезаписывается: он может быть уже зарегистрирован
# в git-сервисе. Проверка ssh-keygen — часть этого шага: без утилиты бессмысленна именно
# генерация ключа, и при отдельном вызове цели проверка обязана выполниться.
init-ssh-key: ## Создать SSH-ключ проекта (ed25519)
	@if ! command -v ssh-keygen >/dev/null 2>&1; then \
		echo "Ошибка: не найдена утилита ssh-keygen — установите пакет openssh-client" >&2; \
		exit 1; \
	fi
	@$(ssh_vars); \
	mkdir -p "$$(dirname "$$ssh_key")"; \
	if [ -f "$$ssh_key" ]; then \
		echo "  SSH-ключ $$ssh_key уже существует — оставлен без изменений"; \
	else \
		ssh-keygen -q -t ed25519 -f "$$ssh_key" -N "" -C "sdd-developer-kit@$$(basename "$$(pwd)")"; \
		chmod 600 "$$ssh_key"; \
		chmod 644 "$$ssh_key.pub"; \
		echo "  создан SSH-ключ $$ssh_key (ed25519, без passphrase)"; \
		echo ""; \
		echo "  Добавьте публичный ключ в git-сервис — без этого push из контейнера не пройдёт:"; \
		echo ""; \
		cat "$$ssh_key.pub"; \
		echo ""; \
	fi

# Конфигурация SSH для git-хоста. Существующая конфигурация не перезаписывается: в ней могут быть
# правки пользователя. Путь ключа записывается от каталога SSH внутри контейнера — файл читает
# ssh из контейнера, а не с хоста.
init-ssh-config: ## Создать конфигурацию SSH для git-хоста из .env
	@$(ssh_vars); \
	mkdir -p "$$(dirname "$$ssh_config")"; \
	if [ -f "$$ssh_config" ]; then \
		echo "  $$ssh_config уже существует — оставлен без изменений"; \
	elif [ -z "$$git_host" ]; then \
		echo "  GIT_HOST не задан — $$ssh_config не создан;"; \
		echo "  заполните GIT_HOST в .env и выполните make init повторно"; \
	else \
		printf 'Host %s\n  HostName %s\n  User %s\n  IdentityFile %s/%s\n  IdentitiesOnly yes\n' \
			"$$git_host" "$$git_host" "$$git_user" "$$container_ssh" "$$(basename "$$ssh_key")" \
			> "$$ssh_config"; \
		chmod 644 "$$ssh_config"; \
		echo "  создан $$ssh_config: хост $$git_host, ключ $$container_ssh/$$(basename "$$ssh_key")"; \
	fi

# Инициализация OpenSpec в проекте. Skills, команды агента и каталог openspec/ создаёт сама
# утилита из образа, а не поставка kit'а: иначе они остаются от той версии, что лежала
# в архиве, и расходятся с OPENSPEC_VERSION образа. Язык артефактов задаётся ключом --language,
# поэтому openspec/config.yaml тоже не входит в поставку.
#
# Цель вызывается из init и остаётся отдельной: после смены версии OpenSpec в образе
# инструменты обновляются повторным вызовом, без прохода по хостовой части подготовки.
openspec-init: ## Развернуть инструменты SDD: openspec init в контейнере агента
	@if [ ! -f .env ]; then \
		echo "Ошибка: нет файла .env — сначала выполните make init" >&2; \
		exit 1; \
	fi
	@profile="$${CLAUDE_PROFILE:-$(call env_value,CLAUDE_PROFILE)}"; \
	profile="$${profile:-__no_profile__}"; \
	accounts="$${CLAUDE_ACCOUNTS_DIR:-$(call env_value,CLAUDE_ACCOUNTS_DIR)}"; \
	accounts="$${accounts:-.claude-accounts}"; \
	mkdir -p "$$accounts/$$profile"
	docker compose --profile claude run --rm -T claude \
		openspec init --tools claude --language ru

# Поднять ClickHouse в фоне. Том состояния наполняет сервис инициализации (db-apply),
# а не эта цель: здесь только запускается сама СУБД.
db-up: ## Поднять ClickHouse (foundary-clickhouse)
	$(COMPOSE_DB) up -d foundary-clickhouse

# Накатить DDL-миграции и загрузить перенесённые данные через одноразовый init-сервис.
# Идемпотентно: CREATE ... IF NOT EXISTS, данные грузятся TRUNCATE + INSERT.
db-apply: ## Накатить миграции и загрузить данные (foundary-clickhouse-init)
	$(COMPOSE_DB) --profile legacy-bootstrap up foundary-clickhouse-init

# Остановить сервисы БД; том состояния сохраняется.
db-down: ## Остановить сервисы БД (данные в томе сохраняются)
	$(COMPOSE_DB) down

# Снести сервисы БД вместе с томом состояния — следующий db-up/db-apply поднимет всё с нуля.
db-reset: ## Снести сервисы БД вместе с томом состояния (ОСТОРОЖНО)
	$(COMPOSE_DB) down -v

# Открыть clickhouse-client внутри контейнера СУБД.
db-psql: ## Открыть clickhouse-client в контейнере foundary-clickhouse
	$(COMPOSE_DB) exec foundary-clickhouse \
		clickhouse-client --user $${CLICKHOUSE_USER} --password $${CLICKHOUSE_PASSWORD}

# Python-venv бэкенда перенесённых команд cv-system: создаётся один раз, зависимости
# из tools/requirements.txt. Идемпотентно: повторный запуск доустанавливает недостающее.
backend-venv: ## Создать/обновить venv бэкенда (tools/requirements.txt)
	@test -d .venv || python3 -m venv .venv
	@./.venv/bin/pip install --quiet --disable-pip-version-check -r tools/requirements.txt
	@echo "venv готов: .venv"

# rules-show: выгружает читаемый набор правил из rules.* как вход LLM-части адаптации/валидации.
# CATS — категории (по умолчанию KW CR EV PLAT); ROLE/SENIORITY — пак роли (иначе _general).
rules-show: ## Правила из rules.* для адаптации (CATS='KW CR EV PLAT' [ROLE=] [SENIORITY=])
	@set -a; . ./.env; set +a; \
		./.venv/bin/python tools/rules/show.py \
			$(if $(CATS),--categories $(CATS)) \
			$(if $(ROLE),--role "$(ROLE)") \
			$(if $(SENIORITY),--seniority "$(SENIORITY)")

# Валидация резюме из БД: читает каноническое резюме из resume.* по VERSION, пишет результат
# в analysis.resume_review (+дети). Учётные данные ClickHouse берутся из .env. Уточнители
# версии передаются через REVIEW_ARGS (напр. REVIEW_ARGS='--candidate slug').
review: ## Валидация резюме в analysis.resume_review (VERSION=<version_label>)
	@test -n "$(VERSION)" || { echo "нужен VERSION=<version_label>"; exit 2; }
	@set -a; . ./.env; set +a; \
		./.venv/bin/python tools/review/run_review.py "$(VERSION)" $(REVIEW_ARGS)

# Разбор резюме: валидирует агент-извлечённый canonical JSON (JSON=<файл>) и пишет новую
# версию в resume.*. Учётные данные ClickHouse — из .env. Вариант/метка — через PARSE_ARGS.
resume-parse: ## Разбор резюме в resume.* (JSON=<canonical.json>)
	@test -n "$(JSON)" || { echo "нужен JSON=<canonical.json>"; exit 2; }
	@set -a; . ./.env; set +a; \
		./.venv/bin/python tools/resume/run_parse.py "$(JSON)" $(PARSE_ARGS)

# Выгрузка резюме из resume.* в Markdown-файл: ID= — числовой resume.resume.id либо
# version_label. Имя файла начинается с UTC-таймстемпа, поэтому выгрузки сортируются по времени.
# Каталог — OUT_DIR (по умолчанию out/resumes); уточнители неоднозначной версии — в MD_ARGS.
resume-md: ## Выгрузка резюме в Markdown (ID=<id|version_label> [OUT_DIR=] [MD_ARGS=])
	@test -n "$(ID)" || { echo "нужен ID=<resume.resume.id или version_label>"; exit 2; }
	@set -a; . ./.env; set +a; \
		./.venv/bin/python tools/resume/render_md.py "$(ID)" \
			$(if $(OUT_DIR),--out-dir "$(OUT_DIR)") $(MD_ARGS)

# Куда adapt-plan кладёт рабочий план-файл (переопределяется OUT=... при вызове).
OUT ?= /tmp/adapt_plan.json

# Шаг adapt-plan: строит план нишевой адаптации из resume.* (VERSION) и частотки ниши прямым
# SQL по hh.* (фильтр SEARCH_QUERY, источники SOURCES) в рабочий файл OUT. В БД не пишет.
# Прочие фильтры частотки (--experience, --min-df, --min-token-len, --extract-prompt-id) — в ADAPT_ARGS.
adapt-plan: ## План адаптации из hh.* (VERSION= [SEARCH_QUERY=] [SOURCES=] [OUT=] [ADAPT_ARGS=])
	@test -n "$(VERSION)" || { echo "нужен VERSION=<version_label>"; exit 2; }
	@set -a; . ./.env; set +a; \
		./.venv/bin/python tools/adapt/run_plan.py "$(VERSION)" \
			$(if $(SEARCH_QUERY),--search-query "$(SEARCH_QUERY)") \
			$(if $(SOURCES),--sources $(SOURCES)) \
			--out "$(OUT)" $(ADAPT_ARGS)

# Шаг adapt-plan-point: план точечной адаптации из resume.* (VERSION) и вакансии (VACANCY hh-id,
# VACANCY_URL ссылка hh или VACANCY_TEXT текст) в рабочий файл OUT. В БД не пишет — сохраняет adapt-save.
adapt-plan-point: ## План точечной адаптации в файл (VERSION= {VACANCY=|VACANCY_URL=|VACANCY_TEXT=} [OUT=] [ADAPT_ARGS=])
	@test -n "$(VERSION)" || { echo "нужен VERSION=<version_label>"; exit 2; }
	@test -n "$(VACANCY)$(VACANCY_URL)$(VACANCY_TEXT)" || { echo "нужен источник вакансии: VACANCY= | VACANCY_URL= | VACANCY_TEXT="; exit 2; }
	@set -a; . ./.env; set +a; \
		./.venv/bin/python tools/adapt/run_plan_point.py "$(VERSION)" $(if $(VACANCY),"$(VACANCY)") \
			$(if $(VACANCY_URL),--vacancy-url "$(VACANCY_URL)") \
			$(if $(VACANCY_TEXT),--vacancy-text "$(VACANCY_TEXT)") \
			--out "$(OUT)" $(ADAPT_ARGS)

# Шаг adapt-save: пишет план (PLAN из adapt-plan) в analysis.adapt_plan (+дети) с привязкой
# к исходной версии BASE, кандидату CANDIDATE и порождённой версии RESULT.
adapt-save: ## Запись плана в analysis.adapt_plan (PLAN= BASE= CANDIDATE= [RESULT=] [SAVE_ARGS=])
	@test -n "$(PLAN)" && test -n "$(BASE)" && test -n "$(CANDIDATE)" || { echo "нужны PLAN= BASE= CANDIDATE="; exit 2; }
	@set -a; . ./.env; set +a; \
		./.venv/bin/python tools/adapt/run_save.py "$(PLAN)" \
			--resume-version "$(BASE)" --candidate "$(CANDIDATE)" \
			$(if $(RESULT),--result-version "$(RESULT)") $(SAVE_ARGS)

# resume-adapt-diff: производный отчёт «было → стало» по двум версиям резюме (BASE → ADAPTED);
# при PLAN_ID (id в analysis.adapt_plan) размечает covered/manual и ловит gap-утечку. В БД не пишет.
adapt-diff: ## Diff двух версий резюме (BASE= ADAPTED= [PLAN_ID=] [DIFF_ARGS=])
	@test -n "$(BASE)" && test -n "$(ADAPTED)" || { echo "нужны BASE=<version_label> и ADAPTED=<version_label>"; exit 2; }
	@set -a; . ./.env; set +a; \
		./.venv/bin/python tools/diff/run_diff.py "$(BASE)" "$(ADAPTED)" \
			$(if $(PLAN_ID),--plan-id "$(PLAN_ID)") $(DIFF_ARGS)

# vacancy-fetch: загрузка одной вакансии hh по ссылке (URL) в JSON (stdout, опц. файл VAC_OUT) по
# сессии secrets/hh_session.json (вход — make hh-login). Доп. флаги (--no-headless/--session) — FETCH_ARGS.
vacancy-fetch: ## Загрузить вакансию hh по ссылке в JSON (URL= [VAC_OUT=] [FETCH_ARGS=])
	@test -n "$(URL)" || { echo "нужен URL=<ссылка на вакансию hh>"; exit 2; }
	@set -a; . ./.env; set +a; \
		./.venv/bin/python tools/vacancy/fetch.py "$(URL)" $(if $(VAC_OUT),-o "$(VAC_OUT)") $(FETCH_ARGS)

# Разбор отказа: по версии резюме (VERSION) и вакансии (VACANCY hh-id, VACANCY_URL ссылка hh или
# VACANCY_TEXT текст) с текстом отказа (REJECTION) строит гипотезы в analysis.reject_analysis (+дети).
reject-analysis: ## Разбор отказа в analysis.reject_analysis (VERSION= {VACANCY=|VACANCY_URL=|VACANCY_TEXT=} [REJECTION=] [REJECT_ARGS=])
	@test -n "$(VERSION)" || { echo "нужен VERSION=<version_label>"; exit 2; }
	@test -n "$(VACANCY)$(VACANCY_URL)$(VACANCY_TEXT)" || { echo "нужен источник вакансии: VACANCY=<id> | VACANCY_URL=<url> | VACANCY_TEXT=<текст>"; exit 2; }
	@set -a; . ./.env; set +a; \
		./.venv/bin/python tools/reject/run_reject.py "$(VERSION)" $(if $(VACANCY),"$(VACANCY)") \
			$(if $(VACANCY_URL),--vacancy-url "$(VACANCY_URL)") \
			$(if $(VACANCY_TEXT),--vacancy-text "$(VACANCY_TEXT)") \
			$(if $(REJECTION),--rejection-text "$(REJECTION)") $(REJECT_ARGS)

# Сопроводительное письмо: сохраняет агент-сгенерированное письмо (MD, опц. TXT) под вакансию
# (VACANCY hh-id или VACANCY_URL ссылка hh) в analysis.cover_letter. Доп. флаги — COVER_ARGS.
cover-letter: ## Сохранить письмо в analysis.cover_letter (VERSION= MD= [TXT=] [VACANCY=|VACANCY_URL=] [COVER_ARGS=])
	@test -n "$(VERSION)" && test -n "$(MD)" || { echo "нужны VERSION=<version_label> и MD=<письмо.md>"; exit 2; }
	@set -a; . ./.env; set +a; \
		./.venv/bin/python tools/cover/run_cover.py "$(VERSION)" --md "$(MD)" \
			$(if $(TXT),--txt "$(TXT)") $(if $(VACANCY),--vacancy "$(VACANCY)") \
			$(if $(VACANCY_URL),--vacancy-url "$(VACANCY_URL)") $(COVER_ARGS)

# hh-publish: публикация резюме (VERSION) на hh в analysis.publication. Без флагов — dry-run (сборка
# плана). Живой прогон в браузере — PUBLISH_ARGS='--apply --publish --photo-id <id>' (нужна сессия hh).
hh-publish: ## Публикация резюме в analysis.publication (VERSION= [PUBLISH_ARGS=])
	@test -n "$(VERSION)" || { echo "нужен VERSION=<version_label>"; exit 2; }
	@set -a; . ./.env; set +a; \
		./.venv/bin/python tools/publish/run_publish.py "$(VERSION)" $(PUBLISH_ARGS)

# hh-login: интерактивный вход на hh.ru в окне браузера → сессия secrets/hh_session.json.
# Нужен для живого прогона hh-publish --apply: запросы к hh идут под cookie-сессией.
hh-login: ## Интерактивный вход на hh.ru для сбора вакансий и публикации резюме
	@set -a; . ./.env 2>/dev/null; set +a; \
		./.venv/bin/python tools/publish/login.py

.PHONY: hh-collection-up

hh-collection-up: ## Запустить сборщик вакансий или применить его настройки из .env
	@set -e; \
	image=$$(docker inspect --format '{{.Image}}' foundary-admin-api); \
	ADMIN_APP_IMAGE="$$image" $(COMPOSE_DB) up -d --no-deps --no-build --pull never foundary-vacancy-collection

.PHONY: admin-up admin-stop admin-migrate admin-analyze admin-copy admin-verify admin-cutover admin-backup admin-restore admin-test

admin-up: ## Безопасный старт админки и ClickHouse без старого TRUNCATE-init
	@set -e; \
	collection=$$($(COMPOSE_DB) --profile vacancy-collection ps --status running --status restarting --services foundary-vacancy-collection); \
	if [ -z "$$collection" ]; then \
		services=$$($(COMPOSE_DB) config --services); \
		collection=$$(printf '%s\n' "$$services" | grep -x foundary-vacancy-collection || true); \
	fi; \
	$(COMPOSE_DB) up -d --build foundary-clickhouse foundary-admin-api foundary-admin-worker $$collection

admin-stop: ## Остановить админку, сбор вакансий и PostgreSQL, сохранив постоянные тома
	$(COMPOSE_DB) --profile vacancy-collection stop foundary-vacancy-collection foundary-admin-worker foundary-admin-api foundary-postgres

admin-migrate: ## Применить неразрушающие миграции PostgreSQL
	$(COMPOSE_DB) run --rm --no-deps foundary-postgres-init

admin-analyze: ## Анализ исходных прикладных таблиц без записи в ClickHouse
	$(COMPOSE_DB) exec foundary-admin-api foundary-admin analyze $(ADMIN_ARGS)

admin-copy: ## Идемпотентно скопировать прикладные данные, не переключая запись
	$(COMPOSE_DB) exec foundary-admin-api foundary-admin copy $(ADMIN_ARGS)

admin-verify: ## Сверить полное содержание и связи с исходным ClickHouse
	$(COMPOSE_DB) exec foundary-admin-api foundary-admin verify $(ADMIN_ARGS)

admin-cutover: ## Явно переключить хранение после сверки (ADMIN_ARGS с hash и подтверждением)
	$(COMPOSE_DB) exec foundary-admin-api foundary-admin cutover $(ADMIN_ARGS)

admin-backup: ## Согласованная копия базы и файлов (ADMIN_ARGS='--directory /var/lib/foundary/backups/name')
	$(COMPOSE_DB) exec foundary-admin-api foundary-admin backup $(ADMIN_ARGS)

admin-restore: ## Восстановление в отдельную пустую базу и каталог (через окружение целевого контейнера)
	@test -n "$(RESTORE_DB)" && test -n "$(RESTORE_FILES_DIR)" || { echo "нужны RESTORE_DB и RESTORE_FILES_DIR для отдельной пустой цели"; exit 2; }
	$(COMPOSE_DB) run --rm --no-deps -e PGDATABASE="$(RESTORE_DB)" -e FOUNDARY_FILES_DIR="$(RESTORE_FILES_DIR)" foundary-admin-api foundary-admin restore $(ADMIN_ARGS)

admin-test: ## Доменная и архитектурная проверка; PG-тесты требуют FOUNDARY_TEST_DATABASE_URL
	PYTHONPATH=src .venv/bin/python -m pytest tests/admin
