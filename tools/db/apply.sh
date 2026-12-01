#!/bin/sh
# Наполнение состояния ClickHouse: применение схемы и, при необходимости, загрузка данных.
# Запускается одноразовым сервисом foundary-clickhouse-init (DOCK-014) после готовности
# foundary-clickhouse. Идемпотентно: DDL — CREATE IF NOT EXISTS, данные — TRUNCATE + INSERT.
set -eu

CH="clickhouse-client --host ${CLICKHOUSE_HOST} --port 9000 --user ${CLICKHOUSE_USER} --password ${CLICKHOUSE_PASSWORD} --date_time_input_format=best_effort"

echo "== DDL-миграции =="
for f in $(ls /migrations/sql/*.sql | sort); do
    echo "  apply: $f"
    $CH --multiquery < "$f"
done

if [ "${1:-}" = "--schema-only" ]; then
    exit 0
fi

# Загрузка TSV: TRUNCATE целевой таблицы, затем вставка в порядке колонок определения.
load_tsv() {
    table="$1"; file="$2"
    [ -s "$file" ] || { echo "  skip (пусто): $file"; return 0; }
    echo "  load: $table <- $file"
    $CH --query "TRUNCATE TABLE ${table}"
    $CH --query "INSERT INTO ${table} FORMAT TabSeparated" < "$file"
}

echo "== Данные: hh =="
load_tsv hh.prompts             /data/hh/prompts.tsv
load_tsv hh.vacancies           /data/hh/vacancies.tsv
load_tsv hh.vacancy_extractions /data/hh/vacancy_extractions.tsv
load_tsv hh.vacancy_filters     /data/hh/vacancy_filters.tsv

echo "== Данные: rules =="
for t in category category_severity rule rule_applies_role rule_applies_seniority \
         rule_applies_section rule_applies_platform role role_pack role_pack_stack \
         role_pack_archetype role_pack_specific role_pack_red_flag role_pack_about_example \
         changelog; do
    load_tsv "rules.${t}" "/data/rules/${t}.tsv"
done

echo "== Данные: resume =="
for t in candidate resume contact_other resume_specialization resume_employment_type \
         experience project project_achievement project_technology education language skill; do
    load_tsv "resume.${t}" "/data/resume/${t}.tsv"
done

echo "== Готово =="
