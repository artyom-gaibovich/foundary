-- Миграция домена rules (ClickHouse): реестр правил резюме (категории, правила, паки
-- ролей, история версий). Источник структуры — схема rules.* проекта cv-system (Postgres).
--
-- Перевод Postgres → ClickHouse:
--   * схема rules → отдельная database rules;
--   * перечислимые типы PG (severity/check_method/category_kind/changelog_entity) → Enum8;
--   * BIGSERIAL → UInt64 (идентификаторы присвоены при переносе данных);
--   * внешние ключи и уникальность движком не навязываются — связи указаны в COMMENT,
--     сортировка таблиц задана ORDER BY по бывшему первичному ключу;
--   * NULL-колонки обёрнуты в Nullable; BOOLEAN → Bool.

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
