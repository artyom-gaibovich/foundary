# Локальная диагностика Foundary

Запуск хранилища журналов, просмотр оператором и поиск из Codex.

---

## Навигация

- [Запуск](#запуск)
- [Чтение из Codex](#чтение-из-codex)
- [Просмотр в Grafana](#просмотр-в-grafana)
- [Хранение](#хранение)
- [Версионирование](#версионирование)

---

## Запуск

Установи локальный пароль Grafana в `.env` перед первым запуском. Loki получает события по внутреннему адресу. Добавь в `.env` параметры, используя собственный пароль.

```dotenv
ADMIN_GRAFANA_PASSWORD=change_this_local_grafana_password
FOUNDARY_LOKI_PUSH_URL=http://foundary-loki:3100/loki/api/v1/push
```

Запусти хранилище, шлюз, Grafana и обновлённые службы админки. Инициализатор PostgreSQL применит миграцию.

```bash
docker compose -f docker-compose.yaml --profile runtime-logs up -d --build \
  foundary-clickhouse foundary-admin-api foundary-admin-worker \
  foundary-loki foundary-log-query foundary-grafana
```

Для локального вывода без доставки оставь `FOUNDARY_LOKI_PUSH_URL` пустым. Стандартный поток служб доступен через Compose.

```bash
docker compose -f docker-compose.yaml logs --no-log-prefix foundary-admin-api foundary-admin-worker
```

## Чтение из Codex

Скрипт использует Python 3.11 или новее и обращается к локальному шлюзу на порту `11184`. Шлюз принимает только GET с запросом по интервалу. Основа вывода — один объект JSON на строку. По умолчанию команда возвращает до 100 свежих событий за последний час в порядке времени.

```bash
python3 tools/runtime-logs/query.py --correlation-id 10000000-0000-4000-8000-000000000001
python3 tools/runtime-logs/query.py --service worker \
  --start 2026-11-24T09:00:00Z --end 2026-11-24T09:15:00Z --limit 300
```

Для ручного действия используй `--request-correlation-id` с UUID из заголовка `X-Correlation-ID`. Возьми из события значение `correlation_id`, чтобы увидеть всю операцию. Для точного поиска доступны `--run-id`, `--operation-id`, `--stage-id` и `--attempt-id`. При переопределении порта в Compose передай такое же значение через `--port`.

## Просмотр в Grafana

Открой локальную Grafana на `127.0.0.1:11183`, войди под пользователем `admin` с настроенным паролем и выбери **Explore → Foundary Loki**. Укажи интервал и введи запрос в режиме **Code**.

```logql
{app="foundary"} | json | correlation_id="10000000-0000-4000-8000-000000000001"
```

Для поиска по приблизительному времени выбери интервал в Grafana и при необходимости добавь `service="worker"` в селектор. При ограничении запросов найди запись `provider.request.completed` со статусом 429, затем `operation.retry.scheduled` и `operation.completed`. Поля `stage` и `attempt_number` показывают этап и номер попытки.

## Хранение

Loki хранит принятые события в постоянном томе. Срок хранения составляет 14 дней. Удаление истёкших записей выполняется фоновым циклом Loki. При недоступности Loki локальный поток продолжает принимать события. Ограниченный буфер доставки может пропустить записи при длительной недоступности.

Локальный процесс Codex runner пишет собственные события в стандартный поток. Переходы его попыток фиксируются через API и доступны в Loki. Правила формата и поля описаны в [правилах логирования](../rules/logging.md).

## Версионирование

| Версия | Дата | Задача | Агент | Модель | Описание изменений |
|--------|------|--------|-------|--------|--------------------|
| 1.0.0 | 2026-11-24 | OpenSpec change `add-structured-runtime-logging` | Codex | GPT-6 | Описаны запуск, чтение из Codex и поиск через Grafana |
