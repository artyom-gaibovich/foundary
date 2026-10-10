-- Version20261010140308_create_analysis_adapt_plan_rule
-- Дочерняя таблица плана адаптации: какие правила rules.rule реально применены в прогоне.
-- Заполняется шагом adapt-save — агент передаёт список сработавших кодов правил.
-- Append-only MergeTree, как у соседних детей analysis.adapt_term / analysis.adapt_gap.

CREATE TABLE IF NOT EXISTS analysis.adapt_plan_rule
(
    plan_id     UInt64 COMMENT 'Ссылка на план адаптации (analysis.adapt_plan.id)',
    rule_id     String COMMENT 'Код применённого правила (rules.rule.id, напр. CR-006)',
    category_id String COMMENT 'Категория правила (rules.category.id / rules.rule.category_id, напр. CR)',
    position    Int32  COMMENT 'Порядок правила в списке применённых'
)
ENGINE = MergeTree ORDER BY (plan_id, position)
COMMENT 'Применённые при адаптации правила: какие коды rules.rule сработали в прогоне (заполняется шагом adapt-save)';
