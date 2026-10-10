-- =============================================================================
-- schema.sql — единственный источник истины о структуре БД foundary (ClickHouse)
-- =============================================================================
--
-- Назначение: аналитическое хранилище данных, собранных пайплайнами Airflow
-- (репозиторий career-system) и перенесённых из реляционных источников Postgres.
-- Три домена вынесены в отдельные базы ClickHouse:
--   * hh      — сырьё вакансий hh.ru и результаты LLM-шагов (бывш. схема public
--               прикладной БД career-system);
--   * rules   — реестр правил резюме (бывш. схема rules.* проекта cv-system);
--   * resume  — канонические резюме (бывш. схема resume.* проекта cv-system).
--
-- Принципы переноса Postgres → ClickHouse:
--   * «схема» Postgres → отдельная database ClickHouse;
--   * перечислимые типы PG → Enum8;
--   * SERIAL/BIGSERIAL → UInt32/UInt64 (идентификаторы сохранены при переносе данных);
--   * внешние ключи и уникальность движком не навязываются — связи и логические ключи
--     описаны в COMMENT, сортировка задана ORDER BY по бывшему первичному ключу;
--   * append-only таблицы — MergeTree; таблицы под upsert из пайплайнов —
--     ReplacingMergeTree(updated_at) (читать через FINAL);
--   * TIMESTAMPTZ → DateTime64(6, 'UTC'); DATE → Date; JSONB → String; NULL → Nullable.
--
-- Ведётся навыком db-schema-keeper: файл читается перед любым изменением структуры и
-- обновляется после него; каждое изменение фиксируется строкой в секции Changelog ниже.
-- Пошаговый аналог (идемпотентные CREATE ... IF NOT EXISTS) — в migrations/sql/, держать
-- в синхроне с этим файлом.
-- =============================================================================


-- #############################################################################
-- Домен hh
-- #############################################################################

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

-- #############################################################################
-- Домен rules
-- #############################################################################

CREATE DATABASE IF NOT EXISTS rules COMMENT 'Домен rules: реестр правил резюме (категории, правила, паки ролей, история версий)';

-- category: категория правил (STRUCT, KW, CR, FX, EV, IN, PLAT, CL, HHP, RJ)
CREATE TABLE IF NOT EXISTS rules.category
(
    id            String COMMENT 'Канонический код категории: CR, HHP, ...',
    name          String COMMENT 'Человекочитаемое имя категории',
    purpose       String COMMENT 'Назначение категории: что она регулирует',
    kind          Enum8('validation' = 1, 'generation' = 2, 'selection' = 3, 'collection' = 4, 'analysis' = 5, 'adaptation' = 6, 'action' = 7) COMMENT 'Тип назначения категории',
    role_agnostic Bool COMMENT 'Ролеагностична ли категория (специфика ролей вынесена в паки)',
    provenance    Nullable(String) COMMENT 'Происхождение категории: откуда обобщены правила'
)
ENGINE = MergeTree ORDER BY id
COMMENT 'Категория правил резюме (STRUCT, KW, CR, FX, EV, IN, PLAT, CL, HHP, RJ)';

-- category_severity: шкала критичности, объявленная категорией
CREATE TABLE IF NOT EXISTS rules.category_severity
(
    category_id String COMMENT 'Ссылка на категорию (rules.category.id)',
    level       Enum8('blocker' = 1, 'weak' = 2, 'soft' = 3) COMMENT 'Уровень критичности из шкалы',
    position    Int32 COMMENT 'Порядок уровня в шкале'
)
ENGINE = MergeTree ORDER BY (category_id, position)
COMMENT 'Шкала критичности, объявленная категорией (severity_scale)';

-- rule: правило категории (CR-006, HHP-013, ...)
CREATE TABLE IF NOT EXISTS rules.rule
(
    id           String COMMENT 'Код правила в формате {CODE}-NNN',
    category_id  String COMMENT 'Ссылка на категорию правила (rules.category.id)',
    severity     Enum8('blocker' = 1, 'weak' = 2, 'soft' = 3) COMMENT 'Критичность правила',
    check_method Enum8('deterministic' = 1, 'llm' = 2, 'mixed' = 3, 'human' = 4) COMMENT 'Как правило проверяется',
    statement    String COMMENT 'Краткая суть правила (одна фраза)',
    rationale    Nullable(String) COMMENT 'Почему правило существует',
    detector     Nullable(String) COMMENT 'Имя детектора в движке (для deterministic/mixed)',
    example_bad  Nullable(String) COMMENT 'Пример нарушения правила',
    example_good Nullable(String) COMMENT 'Пример корректного варианта',
    ord          Int32 COMMENT 'Порядок правила внутри категории'
)
ENGINE = MergeTree ORDER BY id
COMMENT 'Правило категории (CR-006, HHP-013, ...)';

-- rule_applies_role: к каким ролям применимо правило
CREATE TABLE IF NOT EXISTS rules.rule_applies_role
(
    rule_id  String COMMENT 'Ссылка на правило (rules.rule.id)',
    role     String COMMENT 'Код роли или ''*'' — все роли',
    position Int32  COMMENT 'Порядок в списке ролей'
)
ENGINE = MergeTree ORDER BY (rule_id, position)
COMMENT 'applies_to.roles: к каким ролям применимо правило';

-- rule_applies_seniority: к каким грейдам применимо правило
CREATE TABLE IF NOT EXISTS rules.rule_applies_seniority
(
    rule_id   String COMMENT 'Ссылка на правило (rules.rule.id)',
    seniority String COMMENT 'Грейд или ''*'' — все грейды',
    position  Int32  COMMENT 'Порядок в списке грейдов'
)
ENGINE = MergeTree ORDER BY (rule_id, position)
COMMENT 'applies_to.seniority: к каким грейдам применимо правило';

-- rule_applies_section: к каким секциям резюме применимо правило
CREATE TABLE IF NOT EXISTS rules.rule_applies_section
(
    rule_id  String COMMENT 'Ссылка на правило (rules.rule.id)',
    section  String COMMENT 'Код секции резюме (achievements, about, ...)',
    position Int32  COMMENT 'Порядок в списке секций'
)
ENGINE = MergeTree ORDER BY (rule_id, position)
COMMENT 'applies_to.sections: к каким секциям резюме применимо правило';

-- rule_applies_platform: к каким площадкам применимо правило
CREATE TABLE IF NOT EXISTS rules.rule_applies_platform
(
    rule_id  String COMMENT 'Ссылка на правило (rules.rule.id)',
    platform String COMMENT 'Код площадки (hh, ...)',
    position Int32  COMMENT 'Порядок в списке площадок'
)
ENGINE = MergeTree ORDER BY (rule_id, position)
COMMENT 'applies_to.platforms: к каким площадкам применимо правило';

-- role: каноническая роль
CREATE TABLE IF NOT EXISTS rules.role
(
    id   String COMMENT 'Код роли; ''_general'' — ролеагностичный дефолт',
    name String COMMENT 'Человекочитаемое имя роли'
)
ENGINE = MergeTree ORDER BY id
COMMENT 'Каноническая роль (go_developer, data_engineer, system_analyst, _general)';

-- role_pack: пак роли по грейду
CREATE TABLE IF NOT EXISTS rules.role_pack
(
    id          UInt64 COMMENT 'Суррогатный идентификатор пака (присвоен при переносе)',
    role_id     String COMMENT 'Ссылка на роль (rules.role.id)',
    pack_key    String COMMENT 'Ключ пака = stem файла: middle | senior | profile',
    name        String COMMENT 'Имя роли внутри пака (role.name)',
    seniority   String COMMENT 'Грейд пака: middle | senior | ''*''',
    experience  Nullable(String) COMMENT 'Ориентир по опыту, напр. ''3–4 года''',
    description Nullable(String) COMMENT 'Короткое описание позиционирования пака',
    positioning Nullable(String) COMMENT 'Развёрнутое позиционирование роли/грейда'
)
ENGINE = MergeTree ORDER BY id
COMMENT 'Пак роли по грейду (go_developer/middle, <role>/profile)';

-- role_pack_stack: правдоподобный стек пака по группам
CREATE TABLE IF NOT EXISTS rules.role_pack_stack
(
    pack_id     UInt64 COMMENT 'Ссылка на пак роли (rules.role_pack.id)',
    stack_group String COMMENT 'Группа стека (язык, хранилища, очереди, ...)',
    item        String COMMENT 'Элемент стека внутри группы',
    position    Int32  COMMENT 'Порядок элемента внутри группы'
)
ENGINE = MergeTree ORDER BY (pack_id, stack_group, position)
COMMENT 'plausible_stack: правдоподобный стек пака по группам';

-- role_pack_archetype: типовые формулировки достижений
CREATE TABLE IF NOT EXISTS rules.role_pack_archetype
(
    pack_id  UInt64 COMMENT 'Ссылка на пак роли (rules.role_pack.id)',
    text     String COMMENT 'Текст архетипа достижения',
    position Int32  COMMENT 'Порядок архетипа'
)
ENGINE = MergeTree ORDER BY (pack_id, position)
COMMENT 'achievement_archetypes: типовые формулировки достижений';

-- role_pack_specific: специфика роли
CREATE TABLE IF NOT EXISTS rules.role_pack_specific
(
    pack_id  UInt64 COMMENT 'Ссылка на пак роли (rules.role_pack.id)',
    text     String COMMENT 'Текст пункта специфики роли',
    position Int32  COMMENT 'Порядок пункта'
)
ENGINE = MergeTree ORDER BY (pack_id, position)
COMMENT 'role_specifics: специфика роли';

-- role_pack_red_flag: красные флаги роли
CREATE TABLE IF NOT EXISTS rules.role_pack_red_flag
(
    pack_id  UInt64 COMMENT 'Ссылка на пак роли (rules.role_pack.id)',
    text     String COMMENT 'Текст красного флага',
    position Int32  COMMENT 'Порядок флага'
)
ENGINE = MergeTree ORDER BY (pack_id, position)
COMMENT 'red_flags: красные флаги роли';

-- role_pack_about_example: примеры блока «о себе» (пара bad/good)
CREATE TABLE IF NOT EXISTS rules.role_pack_about_example
(
    pack_id  UInt64 COMMENT 'Ссылка на пак роли (rules.role_pack.id)',
    bad      Nullable(String) COMMENT 'Плохой пример формулировки «о себе»',
    good     Nullable(String) COMMENT 'Хороший пример формулировки «о себе»',
    position Int32  COMMENT 'Порядок примера'
)
ENGINE = MergeTree ORDER BY (pack_id, position)
COMMENT 'about_examples: примеры блока «о себе» (пара bad/good)';

-- changelog: история версий домена правил
CREATE TABLE IF NOT EXISTS rules.changelog
(
    id          UInt64 COMMENT 'Суррогатный идентификатор записи истории (присвоен при переносе)',
    entity_type Enum8('category' = 1, 'rule' = 2, 'role_pack' = 3) COMMENT 'Тип версионируемой сущности',
    entity_key  String COMMENT 'Ключ сущности: CR | go_developer/middle | CR-006',
    version     String COMMENT 'Версия (SemVer-подобная строка)',
    released_on Nullable(Date) COMMENT 'Дата изменения',
    task        Nullable(String) COMMENT 'Источник изменения: задача/тикет/запрос',
    agent       Nullable(String) COMMENT 'LLM-агент или инструмент, внёсший изменение',
    model       Nullable(String) COMMENT 'Модель LLM, использованная при изменении',
    changes     Nullable(String) COMMENT 'Описание изменения',
    seq         Int32 COMMENT 'Порядок записи в истории сущности'
)
ENGINE = MergeTree ORDER BY (entity_type, entity_key, seq)
COMMENT 'История версий домена правил (version[] файлов + версии правил)';

-- #############################################################################
-- Домен resume
-- #############################################################################

CREATE DATABASE IF NOT EXISTS resume COMMENT 'Домен resume: канонические резюме (кандидаты, версии, опыт, проекты, навыки)';

-- candidate: кандидат — устойчивая идентичность
CREATE TABLE IF NOT EXISTS resume.candidate
(
    slug      String COMMENT 'Слаг кандидата (meta.candidate_slug)',
    full_name String COMMENT 'Каноническое ФИО кандидата'
)
ENGINE = MergeTree ORDER BY slug
COMMENT 'Кандидат — устойчивая идентичность; снимок персональных данных живёт в версии';

-- resume: версия резюме (каждая строка — отдельная версия кандидата)
CREATE TABLE IF NOT EXISTS resume.resume
(
    id                   UInt64 COMMENT 'Суррогатный идентификатор версии резюме (присвоен при переносе)',
    candidate_slug       String COMMENT 'Ссылка на кандидата (resume.candidate.slug)',
    version_label        String COMMENT 'Метка версии: Version<timestamp>',
    variant              Nullable(String) COMMENT 'Суффикс варианта файла: base | sysanal | nodejs | ...',
    schema_version       Nullable(String) COMMENT 'Версия канонической схемы резюме',
    source_format        Nullable(String) COMMENT 'Исходный формат резюме (txt, pdf, ...)',
    parsed_at            Nullable(DateTime64(6, 'UTC')) COMMENT 'Момент разбора резюме',
    target_role          Nullable(String) COMMENT 'Целевая роль версии',
    full_name            String COMMENT 'ФИО на момент версии (снимок personal.full_name)',
    gender               Nullable(String) COMMENT 'Пол',
    age                  Nullable(Int32) COMMENT 'Возраст',
    birth_date           Nullable(Date) COMMENT 'Дата рождения',
    phone                Nullable(String) COMMENT 'Телефон',
    email                Nullable(String) COMMENT 'E-mail',
    telegram             Nullable(String) COMMENT 'Telegram',
    city                 Nullable(String) COMMENT 'Город проживания',
    metro                Nullable(String) COMMENT 'Станция метро',
    citizenship          Nullable(String) COMMENT 'Гражданство',
    work_permit          Nullable(String) COMMENT 'Разрешение на работу',
    relocation           Nullable(String) COMMENT 'Готовность к переезду',
    business_trips       Nullable(String) COMMENT 'Готовность к командировкам',
    desired_title        Nullable(String) COMMENT 'Желаемая должность',
    desired_work_format  Nullable(String) COMMENT 'Желаемый формат работы',
    desired_commute_time Nullable(String) COMMENT 'Приемлемое время в пути',
    about_summary        Nullable(String) COMMENT 'Блок «о себе»: краткое саммари',
    about_motivation     Nullable(String) COMMENT 'Блок «о себе»: мотивация',
    about_extra_contacts Nullable(String) COMMENT 'Дополнительные контакты'
)
ENGINE = MergeTree ORDER BY id
COMMENT 'Версия резюме: каждая строка — отдельная версия кандидата';

-- contact_other: дополнительные контакты
CREATE TABLE IF NOT EXISTS resume.contact_other
(
    resume_id UInt64 COMMENT 'Ссылка на версию резюме (resume.resume.id)',
    value     String COMMENT 'Значение контакта',
    position  Int32  COMMENT 'Порядок контакта'
)
ENGINE = MergeTree ORDER BY (resume_id, position)
COMMENT 'personal.contacts.other: дополнительные контакты';

-- resume_specialization: специализации
CREATE TABLE IF NOT EXISTS resume.resume_specialization
(
    resume_id UInt64 COMMENT 'Ссылка на версию резюме (resume.resume.id)',
    value     String COMMENT 'Специализация',
    position  Int32  COMMENT 'Порядок специализации'
)
ENGINE = MergeTree ORDER BY (resume_id, position)
COMMENT 'desired_position.specializations: специализации';

-- resume_employment_type: типы занятости
CREATE TABLE IF NOT EXISTS resume.resume_employment_type
(
    resume_id UInt64 COMMENT 'Ссылка на версию резюме (resume.resume.id)',
    value     String COMMENT 'Тип занятости',
    position  Int32  COMMENT 'Порядок типа занятости'
)
ENGINE = MergeTree ORDER BY (resume_id, position)
COMMENT 'desired_position.employment_type: типы занятости';

-- experience: место работы
CREATE TABLE IF NOT EXISTS resume.experience
(
    id              UInt64 COMMENT 'Суррогатный идентификатор места работы (присвоен при переносе)',
    resume_id       UInt64 COMMENT 'Ссылка на версию резюме (resume.resume.id)',
    company         String COMMENT 'Название компании',
    industry        Nullable(String) COMMENT 'Сфера компании',
    period_start    Nullable(String) COMMENT 'Начало периода, YYYY-MM',
    period_end      Nullable(String) COMMENT 'Конец периода: YYYY-MM или ''present''',
    duration_months Nullable(Int32) COMMENT 'Длительность в месяцах',
    position        Nullable(String) COMMENT 'Должность на месте работы',
    ord             Int32 COMMENT 'Порядок мест работы'
)
ENGINE = MergeTree ORDER BY id
COMMENT 'experience[]: место работы';

-- project: проект в рамках места работы
CREATE TABLE IF NOT EXISTS resume.project
(
    id            UInt64 COMMENT 'Суррогатный идентификатор проекта (присвоен при переносе)',
    experience_id UInt64 COMMENT 'Ссылка на место работы (resume.experience.id)',
    name          Nullable(String) COMMENT 'Название проекта (может быть NULL при NDA)',
    description   Nullable(String) COMMENT 'Описание проекта и роли',
    contractor    Nullable(String) COMMENT 'Подрядчик (необязательно)',
    ord           Int32 COMMENT 'Порядок проектов внутри места работы'
)
ENGINE = MergeTree ORDER BY id
COMMENT 'experience[].projects[]: проект в рамках места работы';

-- project_achievement: ключевые достижения
CREATE TABLE IF NOT EXISTS resume.project_achievement
(
    project_id UInt64 COMMENT 'Ссылка на проект (resume.project.id)',
    text       String COMMENT 'Текст достижения',
    position   Int32  COMMENT 'Порядок достижения'
)
ENGINE = MergeTree ORDER BY (project_id, position)
COMMENT 'projects[].achievements[]: ключевые достижения';

-- project_technology: технологии проекта
CREATE TABLE IF NOT EXISTS resume.project_technology
(
    project_id UInt64 COMMENT 'Ссылка на проект (resume.project.id)',
    technology String COMMENT 'Технология/инструмент',
    position   Int32  COMMENT 'Порядок технологии'
)
ENGINE = MergeTree ORDER BY (project_id, position)
COMMENT 'projects[].technologies[]: технологии проекта';

-- education: образование
CREATE TABLE IF NOT EXISTS resume.education
(
    id              UInt64 COMMENT 'Суррогатный идентификатор записи образования (присвоен при переносе)',
    resume_id       UInt64 COMMENT 'Ссылка на версию резюме (resume.resume.id)',
    level           Nullable(String) COMMENT 'Уровень образования',
    institution     String COMMENT 'Учебное заведение',
    graduation_year Nullable(Int32) COMMENT 'Год окончания',
    specialty       Nullable(String) COMMENT 'Специальность',
    ord             Int32 COMMENT 'Порядок записей образования'
)
ENGINE = MergeTree ORDER BY id
COMMENT 'education[]: образование';

-- language: знание языков
CREATE TABLE IF NOT EXISTS resume.language
(
    resume_id UInt64 COMMENT 'Ссылка на версию резюме (resume.resume.id)',
    language  String COMMENT 'Язык',
    level     Nullable(String) COMMENT 'Уровень владения языком',
    position  Int32  COMMENT 'Порядок языка'
)
ENGINE = MergeTree ORDER BY (resume_id, position)
COMMENT 'skills.languages[]: знание языков';

-- skill: профессиональные навыки
CREATE TABLE IF NOT EXISTS resume.skill
(
    resume_id UInt64 COMMENT 'Ссылка на версию резюме (resume.resume.id)',
    skill     String COMMENT 'Профессиональный навык',
    position  Int32  COMMENT 'Порядок навыка'
)
ENGINE = MergeTree ORDER BY (resume_id, position)
COMMENT 'skills.professional[]: профессиональные навыки';

-- #############################################################################
-- Домен analysis
-- #############################################################################
--
-- Аналитические артефакты сценариев cv-system (Use Case) поверх доменов resume и hh:
-- валидация резюме, план адаптации, разбор отказа, сопроводительные письма, публикация.
-- Append-only: каждый прогон команды — отдельная датированная строка, история сохраняется,
-- поэтому движок MergeTree (не Replacing). Связи логические (ClickHouse без FK) — в COMMENT:
--   * на резюме — по натуральному ключу resume_version (= resume.resume.version_label) и
--     candidate_slug (= resume.candidate.slug);
--   * на вакансию — по vacancy_id (= hh.vacancies.vacancy_id), когда есть.
-- Важно: сам адаптированный документ резюме здесь НЕ хранится — он живёт новой версией в
-- resume.resume; adapt_plan.result_version лишь ссылается на порождённую версию.
-- Суррогатные id — UInt64, присваиваются при вставке как max(id)+1 (в ClickHouse нет автоинкремента).

CREATE DATABASE IF NOT EXISTS analysis COMMENT 'Домен analysis: аналитические артефакты сценариев cv-system поверх resume и hh (валидация, план адаптации, разбор отказа, сопроводительные письма, публикация). Append-only';

-- -----------------------------------------------------------------------------
-- analysis.resume_review — валидация резюме (UC-001, команда resume-review)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS analysis.resume_review
(
    id                       UInt64 COMMENT 'Суррогатный PK прогона валидации (max(id)+1 при вставке)',
    resume_version           String COMMENT 'Валидированная версия резюме (логич. ключ resume.resume.version_label, напр. Version20260907155649)',
    candidate_slug           String COMMENT 'Кандидат (логич. ключ resume.candidate.slug) — для выборки всей аналитики кандидата в UI',
    target_role              Nullable(String) COMMENT 'Целевая роль, под которую шла валидация (meta.target_role)',
    rules                    Nullable(String) COMMENT 'Какие правила применялись (meta.rules, напр. fx.json + CR-002)',
    generated_at             DateTime64(6, 'UTC') COMMENT 'Момент прогона (meta.generated_at)',
    overall_prelim           Nullable(String) COMMENT 'Предварительный общий вердикт движка (summary.overall_prelim): pass | weak | fail',
    achievements_total       Int32 COMMENT 'Всего достижений в резюме (summary.achievements_total)',
    hollow_achievements      Int32 COMMENT 'Число пустых достижений (summary.hollow_achievements)',
    thin_achievements        Int32 COMMENT 'Число неглубоких достижений (summary.thin_achievements)',
    hollow_ratio             Float64 COMMENT 'Доля пустых достижений (summary.hollow_ratio)',
    low_depth_ratio          Float64 COMMENT 'Доля неглубоких достижений (summary.low_depth_ratio)',
    cross_job_similarity_avg Float64 COMMENT 'Средняя межпроектная похожесть формулировок (summary.cross_job_similarity_avg)',
    gate_proceed             Bool COMMENT 'Гейт адаптации: можно ли переходить к адаптации (gate.proceed_to_adapt)',
    gate_reason              Nullable(String) COMMENT 'Обоснование вердикта гейта (gate.reason)'
)
ENGINE = MergeTree ORDER BY id
COMMENT 'Валидация резюме: сводка и гейт адаптации (output/review/*.json). Append-only, один прогон — одна строка';

-- review_achievement: пер-достижение — сигналы качества и предварительный вердикт
CREATE TABLE IF NOT EXISTS analysis.review_achievement
(
    review_id             UInt64 COMMENT 'Ссылка на прогон валидации (analysis.resume_review.id)',
    experience_position   Int32 COMMENT 'Порядок места работы в резюме (sections.experience[])',
    company               Nullable(String) COMMENT 'Компания места работы (sections.experience[].company)',
    project_position      Int32 COMMENT 'Порядок проекта внутри места работы (projects[])',
    project_name          Nullable(String) COMMENT 'Название проекта (projects[].name); NULL — единственный безымянный',
    position              Int32 COMMENT 'Порядок достижения внутри проекта (achievements[])',
    quote                 String COMMENT 'Текст достижения (achievements[].quote)',
    specificity           Int32 COMMENT 'Оценка предметной конкретности 0..N (signals.specificity)',
    has_metric            Bool COMMENT 'Есть ли метрика (signals.has_metric)',
    has_methodology       Bool COMMENT 'Есть ли методология измерения (signals.has_methodology)',
    universal_consequence Bool COMMENT 'Универсальное следствие-клише (signals.universal_consequence)',
    generic_cliche        Bool COMMENT 'Общая клишированная формулировка (signals.generic_cliche)',
    verdict_prelim        Enum8('specific' = 1, 'thin' = 2, 'low_depth' = 3) COMMENT 'Предварительный вердикт движка (achievements[].verdict_prelim): specific — предметно; thin — слабая конкретика; low_depth — полый (универсальное следствие/клише без конкретики, в сводке считается hollow)',
    llm_verdict           Nullable(String) COMMENT 'Вердикт LLM, если был (achievements[].llm_verdict); NULL — LLM-оценка не выполнялась'
)
ENGINE = MergeTree ORDER BY (review_id, experience_position, project_position, position)
COMMENT 'Пер-достижение валидации: сигналы качества и вердикт (sections.experience[].projects[].achievements[])';

-- review_finding: находки по секциям (клише, дубли-ключевики, декоративные метрики)
CREATE TABLE IF NOT EXISTS analysis.review_finding
(
    review_id UInt64 COMMENT 'Ссылка на прогон валидации (analysis.resume_review.id)',
    section   String COMMENT 'Секция-источник находки (ключ sections.*, напр. skills_and_stack_findings)',
    rule      Nullable(String) COMMENT 'Код правила находки (напр. CR-002)',
    severity  Nullable(String) COMMENT 'Критичность находки: blocker | weak | soft',
    text      String COMMENT 'Текст находки (note)',
    position  Int32 COMMENT 'Порядок находки внутри секции'
)
ENGINE = MergeTree ORDER BY (review_id, position)
COMMENT 'Находки валидации по секциям: следствия-клише, дубли-ключевики, декоративные метрики';

-- review_cross_job_pair: межпроектная похожесть формулировок (значения пар)
CREATE TABLE IF NOT EXISTS analysis.review_cross_job_pair
(
    review_id  UInt64 COMMENT 'Ссылка на прогон валидации (analysis.resume_review.id)',
    position   Int32 COMMENT 'Порядок пары (summary.cross_job_similarity_pairs[])',
    similarity Float64 COMMENT 'Значение похожести пары формулировок'
)
ENGINE = MergeTree ORDER BY (review_id, position)
COMMENT 'Межпроектная похожесть формулировок: значения пар (summary.cross_job_similarity_pairs)';

-- review_duplicate_skill_group: группы дублей-ключевиков в навыках
CREATE TABLE IF NOT EXISTS analysis.review_duplicate_skill_group
(
    review_id UInt64 COMMENT 'Ссылка на прогон валидации (analysis.resume_review.id)',
    group_no  Int32 COMMENT 'Порядковый номер группы дублей (summary.duplicate_skill_groups[])',
    skill     String COMMENT 'Навык внутри группы дублей',
    position  Int32 COMMENT 'Порядок навыка внутри группы'
)
ENGINE = MergeTree ORDER BY (review_id, group_no, position)
COMMENT 'Группы дублей-ключевиков в навыках (summary.duplicate_skill_groups)';

-- -----------------------------------------------------------------------------
-- analysis.adapt_plan — план адаптации (UC-001/UC-002, resume-adapt[-point])
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS analysis.adapt_plan
(
    id                  UInt64 COMMENT 'Суррогатный PK плана адаптации (max(id)+1 при вставке)',
    resume_version      String COMMENT 'Исходная версия резюме (resume.resume.version_label), к которой применялась адаптация',
    result_version      Nullable(String) COMMENT 'Версия резюме, ПОРОЖДЁННАЯ адаптацией (resume.resume.version_label). Сам адаптированный документ живёт в домене resume, здесь — только ссылка',
    candidate_slug      String COMMENT 'Кандидат (resume.candidate.slug)',
    mode                Enum8('niche' = 1, 'point' = 2) COMMENT 'Режим: niche — под нишу по частотке Prospector; point — точечно под одну вакансию',
    fidelity            Nullable(String) COMMENT 'Политика достоверности точечного режима (meta.fidelity): honest | augment | overreach; для niche NULL',
    profile             Nullable(String) COMMENT 'Профиль адаптации (meta.profile, напр. monster)',
    cap                 Nullable(Int32) COMMENT 'Ограничение на число терминов (meta.cap)',
    target_role         Nullable(String) COMMENT 'Целевая роль (meta.target_role)',
    generated_at        DateTime64(6, 'UTC') COMMENT 'Момент прогона (meta.generated_at)',
    source_ref          Nullable(String) COMMENT 'Источник спроса: каталог частотки Prospector (niche) либо vacancy_id вакансии (point, ссылка на hh.vacancies.vacancy_id)',
    skills_pct_weighted Float64 COMMENT 'Покрытие навыков, %: взвешенное по df_pct (niche, coverage.skills_pct_weighted) либо доля covered key_skills (point, coverage.skills_pct)',
    overall_pct         Nullable(Float64) COMMENT 'Общее покрытие требований вакансии, % (point, coverage.overall_pct); для niche NULL',
    skills_covered      Int32 COMMENT 'Сколько навыков закрыто (coverage.skills_covered)',
    skills_gap          Int32 COMMENT 'Сколько навыков в разрыве (coverage.skills_gap)',
    channel2_covered    Int32 COMMENT 'Закрыто терминов канала 2 (coverage.channel2_covered)',
    gap_total           Int32 COMMENT 'Всего терминов в разрыве (coverage.gap_total)'
)
ENGINE = MergeTree ORDER BY id
COMMENT 'План адаптации резюме (niche и point): покрытие и режим (output/adapt/Plan*.json|PlanPoint*.json). Адаптированный документ — новая версия в resume.resume (ссылка result_version)';

-- adapt_term: термины спроса по каналам (1 — навыки, 2 — требования/обязанности)
CREATE TABLE IF NOT EXISTS analysis.adapt_term
(
    plan_id  UInt64 COMMENT 'Ссылка на план адаптации (analysis.adapt_plan.id)',
    channel  UInt8 COMMENT 'Канал спроса: 1 — channel1_skills (навыки), 2 — channel2_terms (требования/обязанности)',
    term     String COMMENT 'Нормализованный термин спроса (term)',
    df_pct   Nullable(Float64) COMMENT 'Частотность термина в выборке, % (niche, df_pct); для point NULL — приоритет там задаёт поле вакансии',
    raw      Nullable(String) COMMENT 'Исходное написание термина (raw)',
    covered  Bool COMMENT 'Закрыт ли термин резюме (covered)',
    source   Nullable(String) COMMENT 'Происхождение термина: niche — requirements | responsibilities | nice_to_have (канал 2); point — поле вакансии (meta field: key_skills | requirements | responsibilities | nice_to_have)',
    position Int32 COMMENT 'Порядок термина в канале'
)
ENGINE = MergeTree ORDER BY (plan_id, channel, position)
COMMENT 'Термины спроса плана адаптации по каналам (channel1_skills + channel2_terms)';

-- adapt_gap: незакрытые термины спроса (разрыв)
CREATE TABLE IF NOT EXISTS analysis.adapt_gap
(
    plan_id  UInt64 COMMENT 'Ссылка на план адаптации (analysis.adapt_plan.id)',
    term     String COMMENT 'Термин спроса, не закрытый резюме (gap[].term)',
    df_pct   Nullable(Float64) COMMENT 'Частотность термина, % (niche, gap[].df_pct); для point NULL',
    source   Nullable(String) COMMENT 'Происхождение термина: niche — skills | requirements | responsibilities | nice_to_have (gap[].source); point — поле вакансии (gap[].field)',
    channel  Nullable(UInt8) COMMENT 'Канал разрыва для point: 1 — key_skills, 2 — термин требований (gap[].channel); для niche NULL',
    position Int32 COMMENT 'Порядок термина в разрыве'
)
ENGINE = MergeTree ORDER BY (plan_id, position)
COMMENT 'Разрыв плана адаптации: незакрытые термины спроса (gap[])';

-- adapt_plan_rule: применённые при адаптации правила (какие коды rules.rule сработали)
CREATE TABLE IF NOT EXISTS analysis.adapt_plan_rule
(
    plan_id     UInt64 COMMENT 'Ссылка на план адаптации (analysis.adapt_plan.id)',
    rule_id     String COMMENT 'Код применённого правила (rules.rule.id, напр. CR-006)',
    category_id String COMMENT 'Категория правила (rules.category.id / rules.rule.category_id, напр. CR)',
    position    Int32  COMMENT 'Порядок правила в списке применённых'
)
ENGINE = MergeTree ORDER BY (plan_id, position)
COMMENT 'Применённые при адаптации правила: какие коды rules.rule сработали в прогоне (заполняется шагом adapt-save)';

-- -----------------------------------------------------------------------------
-- analysis.reject_analysis — разбор отказа (UC-003, команда reject-analysis)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS analysis.reject_analysis
(
    id                 UInt64 COMMENT 'Суррогатный PK разбора отказа (max(id)+1 при вставке)',
    resume_version     String COMMENT 'Разбираемая версия резюме (resume.resume.version_label)',
    candidate_slug     String COMMENT 'Кандидат (resume.candidate.slug)',
    vacancy_id         Nullable(String) COMMENT 'Вакансия отказа (hh.vacancies.vacancy_id); NULL — вне hh',
    vacancy_title      Nullable(String) COMMENT 'Заголовок вакансии на момент разбора (meta.vacancy.title)',
    employer           Nullable(String) COMMENT 'Работодатель (meta.vacancy.employer)',
    target_role        Nullable(String) COMMENT 'Целевая роль (meta.target_role)',
    generated_at       DateTime64(6, 'UTC') COMMENT 'Момент прогона (meta.generated_at)',
    mode               Nullable(String) COMMENT 'Режим разбора (meta.mode, напр. rejection)',
    rejection_source   Nullable(String) COMMENT 'Источник текста отказа (meta.rejection_source)',
    rejection_class    Nullable(String) COMMENT 'Класс отказа (rejection.class, напр. template)',
    carries_cause      Bool COMMENT 'Несёт ли текст отказа реальную причину (rejection.carries_cause)',
    skills_pct         Float64 COMMENT 'Покрытие навыков вакансии, % (coverage.skills_pct)',
    overall_pct        Float64 COMMENT 'Общее покрытие, % (coverage.overall_pct)',
    skills_covered     Int32 COMMENT 'Закрыто навыков (coverage.skills_covered)',
    skills_gap         Int32 COMMENT 'Навыков в разрыве (coverage.skills_gap)',
    channel2_covered   Int32 COMMENT 'Закрыто терминов канала 2 (coverage.channel2_covered)',
    gap_total          Int32 COMMENT 'Всего в разрыве (coverage.gap_total)',
    gate_reconstructed Bool COMMENT 'Причина реконструирована по разрывам/правилам, а не из текста (gate.reconstructed)',
    gate_note          Nullable(String) COMMENT 'Пояснение гейта (gate.note)'
)
ENGINE = MergeTree ORDER BY id
COMMENT 'Разбор отказа по вакансии: покрытие, класс отказа, гейт (output/reject/*.json)';

-- reject_hypothesis: гипотезы причины отказа (детерминированный разбор + оценка LLM)
CREATE TABLE IF NOT EXISTS analysis.reject_hypothesis
(
    reject_id         UInt64 COMMENT 'Ссылка на разбор отказа (analysis.reject_analysis.id)',
    hyp_id            String COMMENT 'Идентификатор гипотезы внутри разбора (hypotheses[].id, напр. H01)',
    source            Nullable(String) COMMENT 'Источник гипотезы (hypotheses[].source, напр. experience_gap)',
    class             Nullable(String) COMMENT 'Класс гипотезы (hypotheses[].class, напр. candidate)',
    statement         String COMMENT 'Формулировка гипотезы (hypotheses[].statement)',
    signal            Nullable(String) COMMENT 'Сигнал-обоснование (hypotheses[].signal)',
    terms_json        Nullable(String) COMMENT 'Связанные термины как JSON-массив строкой (hypotheses[].terms)',
    prelim_score      Int32 COMMENT 'Предварительный балл гипотезы (hypotheses[].prelim_score)',
    confidence_prelim Nullable(String) COMMENT 'Предварительная уверенность: low | medium | high (hypotheses[].confidence_prelim)',
    recommended_fix   Nullable(String) COMMENT 'Рекомендация по устранению (hypotheses[].recommended_fix)',
    llm_confidence    Nullable(String) COMMENT 'Уверенность LLM, если оценивалась (hypotheses[].llm_confidence)',
    llm_rank          Nullable(Int32) COMMENT 'Ранг по оценке LLM (hypotheses[].llm_rank)',
    llm_note          Nullable(String) COMMENT 'Комментарий LLM (hypotheses[].llm_note)',
    prelim_rank       Int32 COMMENT 'Предварительный ранг гипотезы (hypotheses[].prelim_rank)'
)
ENGINE = MergeTree ORDER BY (reject_id, prelim_rank)
COMMENT 'Гипотезы причины отказа: детерминированный разбор + при наличии оценка LLM (hypotheses[])';

-- reject_gap: незакрытые термины спроса вакансии
CREATE TABLE IF NOT EXISTS analysis.reject_gap
(
    reject_id UInt64 COMMENT 'Ссылка на разбор отказа (analysis.reject_analysis.id)',
    term      String COMMENT 'Незакрытый термин спроса вакансии (gap[].term)',
    df_pct    Nullable(Float64) COMMENT 'Частотность термина, %; для разбора отказа NULL (матчинг точечный, по полю вакансии)',
    source    Nullable(String) COMMENT 'Поле вакансии-источник термина: key_skills | requirements | nice_to_have (gap[].field)',
    position  Int32 COMMENT 'Порядок термина в разрыве'
)
ENGINE = MergeTree ORDER BY (reject_id, position)
COMMENT 'Разрыв разбора отказа: незакрытые термины спроса вакансии (gap[])';

-- reject_signal: сигналы из текста отказа (причина/внешние/контентные/шаблонные)
CREATE TABLE IF NOT EXISTS analysis.reject_signal
(
    reject_id UInt64 COMMENT 'Ссылка на разбор отказа (analysis.reject_analysis.id)',
    kind      Enum8('reason' = 1, 'external' = 2, 'content' = 3, 'boilerplate' = 4) COMMENT 'Тип сигнала: reason — предложение-причина; external — внешний; content — содержательный; boilerplate — шаблонный маркер',
    text      String COMMENT 'Текст сигнала',
    position  Int32 COMMENT 'Порядок сигнала внутри типа'
)
ENGINE = MergeTree ORDER BY (reject_id, kind, position)
COMMENT 'Сигналы из текста отказа: reason_sentences/external_signals/content_markers/boilerplate_markers';

-- -----------------------------------------------------------------------------
-- analysis.cover_letter — сопроводительное письмо (команда cover-letter)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS analysis.cover_letter
(
    id                 UInt64 COMMENT 'Суррогатный PK письма (max(id)+1 при вставке)',
    resume_version     String COMMENT 'Версия резюме, под которую написано письмо (resume.resume.version_label)',
    candidate_slug     String COMMENT 'Кандидат (resume.candidate.slug)',
    vacancy_id         Nullable(String) COMMENT 'Вакансия (hh.vacancies.vacancy_id); NULL — вне hh',
    vacancy_title      Nullable(String) COMMENT 'Заголовок вакансии (из шапки md)',
    employer           Nullable(String) COMMENT 'Работодатель (из шапки md)',
    platform           Nullable(String) COMMENT 'Площадка отклика (напр. hh)',
    credibility_policy Enum8('honest' = 1, 'augment' = 2, 'overreach' = 3) COMMENT 'Политика достоверности: honest — только из резюме; augment — усиление; overreach — выход за факты',
    language           Nullable(String) COMMENT 'Язык письма (по языку вакансии)',
    generated_at       DateTime64(6, 'UTC') COMMENT 'Момент генерации (из шапки md)',
    body_md            String COMMENT 'Полный артефакт в Markdown (шапка + письмо + покрытие + правила)',
    body_txt           Nullable(String) COMMENT 'Текст письма в plain text под поле hh (.txt)'
)
ENGINE = MergeTree ORDER BY id
COMMENT 'Сопроводительное письмо под вакансию (output/cover-letters/Cover*.md|.txt)';

-- -----------------------------------------------------------------------------
-- analysis.publication — публикация резюме на hh (UC-004, команда hh-publish)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS analysis.publication
(
    id             UInt64 COMMENT 'Суррогатный PK прогона публикации (max(id)+1 при вставке)',
    resume_version Nullable(String) COMMENT 'Публикуемая версия резюме (resume.resume.version_label); NULL — прогон не привязан к версии',
    candidate_slug String COMMENT 'Кандидат (resume.candidate.slug)',
    generated_at   DateTime64(6, 'UTC') COMMENT 'Момент прогона (generated_at)',
    run_mode       Nullable(String) COMMENT 'Режим прогона: dry-run | live (mode)',
    kind           Enum8('create' = 1, 'update' = 2) COMMENT 'Действие: create — создать резюме, update — обновить существующее (kind / plan.mode)',
    visibility     Bool COMMENT 'Публиковать ли резюме видимым (publish_visibility)',
    hh_resume_hash Nullable(String) COMMENT 'Хэш резюме hh, полученный при create (resumeHash)',
    photo_id       Nullable(String) COMMENT 'Идентификатор фото hh (шаг photo)',
    coverage_json  Nullable(String) COMMENT 'Покрытие экранов публикации как JSON строкой (plan.coverage)'
)
ENGINE = MergeTree ORDER BY id
COMMENT 'Публикация резюме на hh: план и покрытие экранов (output/publish/Publish*.json)';

-- publication_step: шаги плана публикации (экраны hh)
CREATE TABLE IF NOT EXISTS analysis.publication_step
(
    publication_id UInt64 COMMENT 'Ссылка на прогон публикации (analysis.publication.id)',
    position       Int32 COMMENT 'Порядок шага в плане (plan.steps[])',
    step           String COMMENT 'Имя экрана/шага (steps[].name, напр. create, common, keyskills)',
    host           Nullable(String) COMMENT 'Хост запроса шага (steps[].host)',
    path           Nullable(String) COMMENT 'Путь запроса шага (steps[].path)',
    body_json      Nullable(String) COMMENT 'Тело запроса шага как JSON строкой (steps[].body)',
    status         Nullable(String) COMMENT 'Статус шага при live-прогоне (NULL для dry-run)',
    detail         Nullable(String) COMMENT 'Детали/ответ шага при live-прогоне'
)
ENGINE = MergeTree ORDER BY (publication_id, position)
COMMENT 'Шаги плана публикации на hh по экранам (plan.steps[])';

-- =============================================================================
-- ## Changelog
-- =============================================================================

-- 2026-10-03 | Artyom Gaibovich | initial ClickHouse model: databases hh (prompts, vacancies, vacancy_filters, vacancy_extractions), rules (category, rule, applies_to, role, role_pack with children, changelog) and resume (candidate, resume version snapshot, experience, project, achievement, technology, education, language, skill); migrated from career-system (public) and cv-system (rules/resume) Postgres schemas; upsert-таблицы hh на ReplacingMergeTree(updated_at)
-- 2026-10-03 | Artyom Gaibovich | created database analysis for cv-system use-case artifacts over resume/hh: resume_review (+review_achievement, review_finding, review_cross_job_pair, review_duplicate_skill_group), adapt_plan (+adapt_term, adapt_gap), reject_analysis (+reject_hypothesis, reject_gap, reject_signal), cover_letter, publication (+publication_step); append-only MergeTree, UInt64 ids via max(id)+1, logical links to resume.resume.version_label / resume.candidate.slug / hh.vacancies.vacancy_id in COMMENT; adapt_plan.result_version points back to the resume version produced by adaptation (adapted resume lives in resume domain, not here)
-- 2026-10-03 | Artyom Gaibovich | analysis.adapt_plan/adapt_term/adapt_gap extended to carry both adaptation modes: added adapt_plan.fidelity and adapt_plan.overall_pct (point mode), adapt_gap.channel (point); adapt_term.df_pct and adapt_gap.df_pct relaxed to Nullable (point has no df_pct — priority comes from vacancy field, stored in source)
-- 2026-10-03 | Artyom Gaibovich | analysis.reject_gap.df_pct relaxed to Nullable: rejection analysis matches resume vs a single vacancy (point), so gap terms carry a vacancy field in source, not df_pct
-- 2026-10-10 | Artyom Gaibovich | created table analysis.adapt_plan_rule (plan_id, rule_id, category_id, position) to record which rules.rule codes were actually applied during adaptation; filled by adapt-save step
