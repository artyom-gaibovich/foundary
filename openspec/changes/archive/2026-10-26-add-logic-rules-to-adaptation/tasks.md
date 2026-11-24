## 1. Категория LOG в данных rules.*

- [x] 1.1 Добавить строку категории `LOG` в `docs/db/data/rules/category.tsv` (kind `validation`,
  role_agnostic `1`, provenance со ссылкой на `validacia.md` и коды PRF/LAW); проверить, что строка
  содержит ровно 6 колонок, разделённых табами
- [x] 1.2 Добавить три строки шкалы серьёзности `LOG	blocker	0` / `LOG	weak	1` / `LOG	soft	2`
  в `docs/db/data/rules/category_severity.tsv`
- [x] 1.3 Добавить правила `LOG-001..006` в `docs/db/data/rules/rule.tsv` (`check_method=llm`,
  `detector=\N`, `severity` weak кроме `LOG-004` soft, `ord` 0..5), каждое с обоснованием-ссылкой на
  исходный код `PRF`/`LAW`; проверить число колонок (10) в каждой строке

## 2. Правила чистоты в категории CR

- [x] 2.1 Добавить `CR-017..020` в `docs/db/data/rules/rule.tsv` (`category_id=CR`,
  `check_method=llm`, `severity=soft`, `ord` 16..19) с примерами bad/good из `resume-diff.md`
- [x] 2.2 Уточнить существующую строку `CR-004` (глаголы переделки только при реальном прежнем
  состоянии), сохранив `ord=3`; проверить, что строка не задвоилась

## 3. Историчность

- [x] 3.1 Добавить в `docs/db/data/rules/changelog.tsv` запись id 18 (category `LOG`, версия
  `1.0.0`) и id 19 (category `CR`, версия `1.1.0`) с подтверждённым кодом задачи, агентом и моделью

## 4. Перезаливка и проверка данных

- [x] 4.1 Выполнить `make db-apply` и убедиться, что init-сервис завершился без ошибок загрузки
- [x] 4.2 Проверить `make rules-show CATS='LOG'` — рендерятся `LOG-001..006` со ссылками PRF/LAW;
  `make rules-show CATS='KW CR EV PLAT LOG' ROLE=go_developer SENIORITY=senior` — вывод содержит LOG
  и `CR-017..020`, пак роли на месте
- [x] 4.3 Через `make db-psql` проверить `SELECT id FROM rules.rule WHERE category_id='LOG'` (6 строк)
  и наличие новых записей в `rules.changelog` для `LOG` и `CR`

## 5. Встраивание в адаптацию

- [x] 5.1 В `.claude/commands/resume-adapt.md` заменить `CATS='KW CR EV PLAT'` на
  `CATS='KW CR EV PLAT LOG'` во всех местах, добавить в шаг 6 проход логической формы по `LOG`
  и упоминание `CR-017..020`, дополнить таблицу «категория → шаг» строкой `LOG` и запись версии
- [x] 5.2 В `.claude/commands/resume-adapt-point.md` внести те же правки (CATS, шаг 6, таблица,
  версия); проверить, что карта «категория → шаг» согласована с нишевым режимом

## 6. Встраивание в гейт валидации

- [x] 6.1 Добавить `fetch_log_rule_ids(client)` в `tools/store/review_repo.py` (аналог
  `fetch_fx_rule_ids`, `category_id='LOG'`)
- [x] 6.2 В `tools/review/report.py` расширить `build_report` параметром `log_rule_ids`: метка
  `meta.rules` → `"FX (rules.rule) + CR-002 + LOG"`, добавить поле `log_rules_used`
- [x] 6.3 В `tools/review/run_review.py` загрузить `log_ids` и передать в `build_report`
- [x] 6.4 В `.claude/commands/resume-review.md` (подтвердить путь) зафиксировать оценку достижений
  по `LOG-001..006` как LLM/человеческий слой поверх детерминированного FX/CR-002

## 7. Финальная проверка

- [x] 7.1 Прогнать `make review VERSION=<версия>` — отрабатывает, метка в
  `analysis.resume_review.rules` содержит `LOG`
- [x] 7.2 Прогнать нишевую адаптацию на тестовой версии с `--rules`, включающим коды `LOG`/`CR-017..020`,
  и убедиться, что они записаны в `analysis.adapt_plan_rule` (категория выводится из префикса)
- [x] 7.3 Сверить тексты правок с `docs/validation/resume-diff.md`: кейсы 2.5/3.4 → `LOG-002`,
  «вынес витрину» → `CR-004`, число эндпоинтов → `CR-019`

## Версионирование

| Версия | Дата | Задача | Агент | Модель | Описание изменений |
|--------|------|--------|-------|--------|--------------------|
| 1.0.0 | 2026-10-26 | Запрос пользователя об архивации | Codex | GPT-6 | Пункт 7.2 отмечен выполненным по указанию пользователя. При архивации прогон не выполнялся. |
