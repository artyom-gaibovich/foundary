-- Миграция домена analysis (ClickHouse): аналитические артефакты сценариев cv-system
-- (Use Case) поверх доменов resume и hh — валидация резюме, план адаптации, разбор отказа,
-- сопроводительные письма, публикация. Источник структуры — файловые артефакты output/*
-- проекта cv-system (JSON/MD), ранее нигде в БД не отражённые.
--
-- Принципы:
--   * append-only: каждый прогон команды — отдельная датированная строка → MergeTree;
--   * связи логические (ClickHouse без FK) — в COMMENT: resume_version = resume.resume.version_label,
--     candidate_slug = resume.candidate.slug, vacancy_id = hh.vacancies.vacancy_id;
--   * суррогатные id — UInt64, присваиваются при вставке как max(id)+1 (нет автоинкремента);
--   * адаптированный документ резюме здесь НЕ хранится — он живёт новой версией в resume.resume,
--     adapt_plan.result_version лишь ссылается на порождённую версию.
-- Идемпотентно: CREATE ... IF NOT EXISTS. Держать в синхроне с docs/db/schema.sql.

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
COMMENT 'План адаптации резюме: покрытие и режим (output/adapt/Plan*.json). Адаптированный документ — новая версия в resume.resume (ссылка result_version)';

-- adapt_term: термины спроса по каналам (1 — навыки, 2 — требования/обязанности)
CREATE TABLE IF NOT EXISTS analysis.adapt_term
(
    plan_id  UInt64 COMMENT 'Ссылка на план адаптации (analysis.adapt_plan.id)',
    channel  UInt8 COMMENT 'Канал спроса: 1 — channel1_skills (навыки), 2 — channel2_terms (требования/обязанности)',
    term     String COMMENT 'Нормализованный термин спроса (term)',
    df_pct   Nullable(Float64) COMMENT 'Частотность термина в выборке, % (niche, df_pct); для point NULL — приоритет там задаёт поле вакансии',
    raw      Nullable(String) COMMENT 'Исходное написание термина (raw)',
    covered  Bool COMMENT 'Закрыт ли термин резюме (covered)',
    source   Nullable(String) COMMENT 'Происхождение термина: niche — requirements | responsibilities | nice_to_have (канал 2); point — поле вакансии (key_skills | requirements | responsibilities | nice_to_have)',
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
