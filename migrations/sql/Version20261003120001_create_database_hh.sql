-- Миграция домена hh (ClickHouse): сырьё вакансий hh.ru и результаты LLM-шагов,
-- собранные пайплайнами Airflow (репозиторий career-system). Источник структуры —
-- прикладная БД Postgres career-system (схема public), перенесённая в ClickHouse.
--
-- Перевод Postgres → ClickHouse:
--   * схема public → отдельная database hh;
--   * SERIAL/PK → UInt32; prompts (append-only) — MergeTree ORDER BY id; таблицы,
--     которые пайплайн обновляет (upsert), — ReplacingMergeTree(updated_at) с ORDER BY
--     по логическому ключу (vacancies: id с переиспользованием по vacancy_id;
--     vacancy_filters/vacancy_extractions: (prompt_id, vacancy_id)); читать через FINAL;
--   * внешние ключи не поддерживаются движком, связи описаны в COMMENT;
--   * TIMESTAMPTZ → DateTime64(6, 'UTC'); JSONB → String (хранит JSON-текст как есть);
--   * NULL-колонки обёрнуты в Nullable.
--
-- Идемпотентно: CREATE ... IF NOT EXISTS — повторный прогон не ломает состояние.

CREATE DATABASE IF NOT EXISTS hh COMMENT 'Домен hh: сырьё вакансий hh.ru и результаты LLM-шагов (сбор пайплайнами Airflow career-system)';

-- -----------------------------------------------------------------------------
-- hh.prompts — реестр LLM-промптов (общий для filter и extract, различаются type)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hh.prompts
(
    id          UInt32           COMMENT 'PK промпта; на него логически ссылаются vacancy_filters.prompt_id и vacancy_extractions.prompt_id',
    type        String           DEFAULT 'filter' COMMENT 'Назначение промпта: filter — критерий keep/reject; extract — инструкция разбора на обязанности/требования/будет-плюсом',
    name        Nullable(String) COMMENT 'Человекочитаемая метка промпта (для выпадающего списка). Необязательна',
    prompt_text String           COMMENT 'Текст промпта. Для filter — сам критерий отбора; для extract — доп. инструкция поверх системного промпта',
    model       Nullable(String) COMMENT 'Модель LLM, зафиксированная при создании промпта. Для трассируемости прогонов',
    created_at  DateTime64(6, 'UTC') DEFAULT now64(6) COMMENT 'Когда промпт создан'
)
ENGINE = MergeTree
ORDER BY id
COMMENT 'Реестр LLM-промптов. Общая таблица для всех LLM-шагов; конкретный шаг выбирается по type';

-- -----------------------------------------------------------------------------
-- hh.vacancies — сырьё: карточки вакансий hh (источник истины — проект n8n-hh.ru)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hh.vacancies
(
    id           UInt32           COMMENT 'Внутренний PK (на него логически ссылаются vacancy_filters/vacancy_extractions)',
    vacancy_id   String           COMMENT 'Числовой id вакансии hh (из URL /vacancy/<id>). Логический ключ идемпотентности upsert-а (уникальность обеспечивает пайплайн)',
    title        Nullable(String) COMMENT 'Заголовок вакансии',
    url          Nullable(String) COMMENT 'Ссылка на вакансию hh',
    employer     Nullable(String) COMMENT 'Работодатель (как показан в выдаче)',
    description  Nullable(String) COMMENT 'Полный текст описания вакансии (сырой, с условиями/льготами)',
    key_skills   Nullable(String) COMMENT 'Теги «ключевые навыки» через запятую',
    salary       Nullable(String) COMMENT 'Зарплата строкой, как на hh (может быть пустой)',
    search_query Nullable(String) COMMENT 'Поисковый запрос, по которому вакансия собрана',
    experience   Nullable(String) COMMENT 'Опыт hh: between3And6 / moreThan6 / ...',
    area         Nullable(String) COMMENT 'Код региона hh (1 = Москва)',
    created_at   DateTime64(6, 'UTC') DEFAULT now64(6) COMMENT 'Когда карточка впервые добавлена',
    updated_at   DateTime64(6, 'UTC') DEFAULT now64(6) COMMENT 'Когда карточка последний раз обновлена upsert-ом'
)
ENGINE = ReplacingMergeTree(updated_at)
ORDER BY id
COMMENT 'Сырые карточки вакансий hh (скрап, upsert по vacancy_id). Пишется DAG hh_vacancies_collect. ReplacingMergeTree(updated_at): повторный скрап той же карточки (тот же суррогатный id) схлопывается в последнюю версию — читать через FINAL';

-- -----------------------------------------------------------------------------
-- hh.vacancy_filters — результат LLM-фильтрации (keep/reject) + ревью человека
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hh.vacancy_filters
(
    id            UInt32           COMMENT 'PK вердикта',
    prompt_id     UInt32           COMMENT 'Промпт-критерий (prompts.type=filter), которым получен вердикт',
    vacancy_id    UInt32           COMMENT 'Вакансия (vacancies.id), к которой относится вердикт',
    decision      String           COMMENT 'Решение LLM: keep — подходит, reject — мусор, error — сбой LLM',
    reason        Nullable(String) COMMENT 'Краткое объяснение LLM (RU, 1-2 предложения)',
    human_verdict Nullable(String) COMMENT 'Оценка человеком: correct | incorrect | NULL (не ревьюилось)',
    human_note    Nullable(String) COMMENT 'Комментарий человека при ревью (опционально)',
    created_at    DateTime64(6, 'UTC') DEFAULT now64(6) COMMENT 'Когда вердикт впервые записан',
    updated_at    DateTime64(6, 'UTC') DEFAULT now64(6) COMMENT 'Когда вердикт последний раз перезаписан'
)
ENGINE = ReplacingMergeTree(updated_at)
ORDER BY (prompt_id, vacancy_id)
COMMENT 'Вердикты LLM-фильтра по паре (промпт, вакансия). ReplacingMergeTree(updated_at) + ORDER BY (prompt_id, vacancy_id): перезапуск того же промпта по той же вакансии схлопывается в последнюю версию — читать через FINAL';

-- -----------------------------------------------------------------------------
-- hh.vacancy_extractions — результат LLM-разбора описания на структурные блоки
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hh.vacancy_extractions
(
    id               UInt32           COMMENT 'PK разбора',
    prompt_id        UInt32           COMMENT 'Промпт-инструкция разбора (prompts.type=extract)',
    vacancy_id       UInt32           COMMENT 'Вакансия (vacancies.id), которую разобрали',
    responsibilities Nullable(String) COMMENT 'Обязанности/задачи. Пункты через перенос строки; пусто — блока нет',
    requirements     Nullable(String) COMMENT 'Требования к кандидату. Пункты через перенос строки; пусто — блока нет',
    nice_to_have     Nullable(String) COMMENT 'Что «будет плюсом»/желательно. Пункты через перенос строки; пусто — блока нет',
    raw              Nullable(String) COMMENT 'Полный JSON-ответ LLM как текст (бывш. JSONB) — на дебаг',
    human_verdict    Nullable(String) COMMENT 'Оценка человеком: correct | incorrect | NULL (не ревьюилось)',
    human_note       Nullable(String) COMMENT 'Комментарий человека при ревью (опционально)',
    created_at       DateTime64(6, 'UTC') DEFAULT now64(6) COMMENT 'Когда разбор впервые записан',
    updated_at       DateTime64(6, 'UTC') DEFAULT now64(6) COMMENT 'Когда разбор последний раз перезаписан'
)
ENGINE = ReplacingMergeTree(updated_at)
ORDER BY (prompt_id, vacancy_id)
COMMENT 'Структурный разбор вакансии LLM по паре (промпт, вакансия). ReplacingMergeTree(updated_at) + ORDER BY (prompt_id, vacancy_id): перезапуск того же промпта по той же вакансии схлопывается в последнюю версию — читать через FINAL';
