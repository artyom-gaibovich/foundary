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

-- =============================================================================
-- ## Changelog
-- =============================================================================

-- 2026-10-03 | Artyom Gaibovich | initial ClickHouse model: databases hh (prompts, vacancies, vacancy_filters, vacancy_extractions), rules (category, rule, applies_to, role, role_pack with children, changelog) and resume (candidate, resume version snapshot, experience, project, achievement, technology, education, language, skill); migrated from career-system (public) and cv-system (rules/resume) Postgres schemas; upsert-таблицы hh на ReplacingMergeTree(updated_at)
