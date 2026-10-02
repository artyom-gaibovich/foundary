-- Миграция домена resume (ClickHouse): канонические резюме (кандидаты, версии, опыт,
-- проекты, навыки). Источник структуры — схема resume.* проекта cv-system (Postgres).
--
-- Перевод Postgres → ClickHouse:
--   * схема resume → отдельная database resume;
--   * BIGSERIAL → UInt64 (идентификаторы присвоены при переносе данных);
--   * TIMESTAMPTZ → DateTime64(6, 'UTC'); DATE → Date; INT → Int32;
--   * внешние ключи движком не навязываются — связи указаны в COMMENT, сортировка задана
--     ORDER BY по бывшему первичному ключу; NULL-колонки обёрнуты в Nullable.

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
