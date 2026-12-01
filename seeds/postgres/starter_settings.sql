-- Стартовые настройки Foundary. Применяются после миграций и переключения на PostgreSQL.
-- Контрольные суммы соответствуют foundary.common.checksum для каждой редакции.
BEGIN;

-- Барьер записи и блокировка редактора совпадают с блокировками приложения.
SELECT pg_advisory_xact_lock_shared(43600902);
SELECT pg_advisory_xact_lock(43600903);

DO $check$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM admin_runtime WHERE singleton AND backend = 'postgres') THEN
        RAISE EXCEPTION 'Сначала переключите хранилище на PostgreSQL через make admin-cutover.';
    END IF;
END;
$check$;

WITH starter(definition_id, revision_id, kind, setting_key, body, checksum) AS (
    VALUES (
        '60d39df7-f20e-4d88-bd70-f739f24b43aa'::uuid,
        'd0a8f7a9-f5f6-4643-bbb8-ef8567e84019'::uuid,
        'profession', 'it',
        $json$
        {
          "structure": {
            "format_version": "1.0",
            "definition_id": "60d39df7-f20e-4d88-bd70-f739f24b43aa",
            "revision_id": "d0a8f7a9-f5f6-4643-bbb8-ef8567e84019",
            "profession_key": "it",
            "label": "IT-разработчик",
            "types": {
              "person": {
                "fields": [
                  {"key": "name", "label": "Имя", "type": "text", "required": true},
                  {"key": "role", "label": "Должность", "type": "text", "required": true}
                ]
              },
              "job": {
                "fields": [
                  {"key": "company", "label": "Организация", "type": "text", "required": true},
                  {"key": "position", "label": "Должность", "type": "text", "required": true},
                  {"key": "start", "label": "Начало", "type": "month", "required": true},
                  {"key": "end", "label": "Окончание", "type": "month", "required": true},
                  {"key": "projects", "label": "Проекты", "type": "children", "required": true, "target_type": "project", "min_items": 1}
                ]
              },
              "project": {
                "fields": [
                  {"key": "name", "label": "Название", "type": "text", "required": true},
                  {"key": "description", "label": "Описание", "type": "text", "required": true},
                  {"key": "technologies", "label": "Технологии", "type": "text_list", "required": true},
                  {"key": "achievements", "label": "Достижения", "type": "children", "required": true, "target_type": "achievement", "min_items": 1}
                ]
              },
              "achievement": {
                "fields": [
                  {"key": "text", "label": "Формулировка", "type": "text", "required": true}
                ]
              },
              "skill": {
                "fields": [
                  {"key": "value", "label": "Навык", "type": "text", "required": true}
                ]
              },
              "about": {
                "fields": [
                  {"key": "summary", "label": "Краткое описание", "type": "text", "required": true},
                  {"key": "motivation", "label": "Мотивация", "type": "text", "required": false}
                ]
              },
              "education": {
                "fields": [
                  {"key": "institution", "label": "Учебное заведение", "type": "text", "required": true},
                  {"key": "specialty", "label": "Специальность", "type": "text", "required": false}
                ]
              },
              "language": {
                "fields": [
                  {"key": "name", "label": "Название", "type": "text", "required": true},
                  {"key": "level", "label": "Уровень", "type": "text", "required": true}
                ]
              }
            },
            "sections": [
              {"key": "personal", "label": "Основные сведения", "entity_type": "person", "required": true, "repeatable": false},
              {"key": "experience", "label": "Опыт работы", "entity_type": "job", "required": true, "repeatable": true},
              {"key": "skills", "label": "Профессиональные навыки", "entity_type": "skill", "required": true, "repeatable": true},
              {"key": "about", "label": "О себе", "entity_type": "about", "required": true, "repeatable": false},
              {"key": "education", "label": "Образование", "entity_type": "education", "required": false, "repeatable": true},
              {"key": "languages", "label": "Языки", "entity_type": "language", "required": false, "repeatable": true}
            ],
            "bindings": {
              "professional_skills": "skill.value",
              "experience": "job.projects",
              "achievements": "achievement.text",
              "summary": "about.summary"
            },
            "checks": [
              {"rule_id": "STRUCT-001", "method": "deterministic", "detector": "reference_integrity"},
              {"rule_id": "DATE-ORDER", "method": "deterministic", "detector": "date_order"},
              {"rule_id": "CR-006", "method": "llm"},
              {"rule_id": "LOG-001", "method": "human"}
            ],
            "presentations": ["markdown", "pdf", "docx", "hh"]
          },
          "examples": [
            {
              "label": "Синтетический пример достижения",
              "document": {
                "format_version": "1.0",
                "document_id": "26c23cf2-eaf9-4d67-9eb6-edb93ba8e116",
                "resume_id": "b502349f-2d40-4197-9852-4715c7fdd2ff",
                "version_id": "67846090-06ed-46e1-ab8b-6e9bbc9b75d8",
                "candidate_id": "3be2de6f-ac93-403a-8eb3-b541ad2b6178",
                "structure_revision_id": "d0a8f7a9-f5f6-4643-bbb8-ef8567e84019",
                "sections": {
                  "personal": ["67b778f8-8f16-4c3d-9a70-51eb1a3e5217"],
                  "experience": ["092ca41e-9bf5-46d5-9642-367301d6c9a8"],
                  "skills": ["147e67ea-ebfe-46fa-82e5-57cea4f62b77"],
                  "about": ["6b6c7e0c-d144-48d8-8281-4ba6f855ae2f"],
                  "education": [],
                  "languages": []
                },
                "entities": [
                  {
                    "id": "67b778f8-8f16-4c3d-9a70-51eb1a3e5217",
                    "type": "person",
                    "values": {
                      "name": "Учебный кандидат",
                      "role": "Разработчик"
                    },
                    "source_refs": ["ce4359af-2d10-495a-829d-da9866b96f7b"]
                  },
                  {
                    "id": "092ca41e-9bf5-46d5-9642-367301d6c9a8",
                    "type": "job",
                    "values": {
                      "company": "Учебная команда",
                      "position": "Разработчик",
                      "start": "2023-01",
                      "end": "2024-01",
                      "projects": ["29b60232-3d40-4ad7-88d2-38202e76c4ad"]
                    },
                    "source_refs": ["ce4359af-2d10-495a-829d-da9866b96f7b"]
                  },
                  {
                    "id": "29b60232-3d40-4ad7-88d2-38202e76c4ad",
                    "type": "project",
                    "values": {
                      "name": "Учебный каталог",
                      "description": "Сервис хранения карточек",
                      "technologies": ["Go", "PostgreSQL"],
                      "achievements": ["83eecace-8a23-4563-9697-34449ac281b7"]
                    },
                    "source_refs": ["ce4359af-2d10-495a-829d-da9866b96f7b"]
                  },
                  {
                    "id": "83eecace-8a23-4563-9697-34449ac281b7",
                    "type": "achievement",
                    "values": {
                      "text": "Ускорил поиск карточек, добавив составной индекс в PostgreSQL, и снизил время ответа в нагрузочном тесте со 180 до 65 мс."
                    },
                    "source_refs": ["ce4359af-2d10-495a-829d-da9866b96f7b"]
                  },
                  {
                    "id": "147e67ea-ebfe-46fa-82e5-57cea4f62b77",
                    "type": "skill",
                    "values": {
                      "value": "PostgreSQL"
                    },
                    "source_refs": ["ce4359af-2d10-495a-829d-da9866b96f7b"]
                  },
                  {
                    "id": "6b6c7e0c-d144-48d8-8281-4ba6f855ae2f",
                    "type": "about",
                    "values": {
                      "summary": "Разрабатываю сервисы на Go и оптимизирую запросы к PostgreSQL."
                    },
                    "source_refs": ["ce4359af-2d10-495a-829d-da9866b96f7b"]
                  }
                ],
                "sources": [
                  {
                    "id": "ce4359af-2d10-495a-829d-da9866b96f7b",
                    "kind": "synthetic",
                    "artifact_ref": "starter-it-example",
                    "locator": "Учебный пример в настройках направления"
                  }
                ]
              },
              "achievement_reviews": {
                "83eecace-8a23-4563-9697-34449ac281b7": {
                  "what": "Ускорил поиск карточек",
                  "how": "добавив составной индекс в PostgreSQL",
                  "result": "снизил время ответа в нагрузочном тесте со 180 до 65 мс"
                }
              }
            }
          ],
          "parent_id": null,
          "rules": [
            {
              "rule_id": "DATE-ORDER",
              "revision_id": "f79b5cb3-23e7-4706-9dd3-e7b4e5de2f07",
              "statement": "Проверять, что окончание каждого периода работы приходится на месяц начала или позже.",
              "purpose": "Выявлять ошибки в хронологии опыта.",
              "scope": {},
              "severity": "required",
              "check_method": "deterministic",
              "parameters": {},
              "override_policy": "editable",
              "provenance": "Стартовые настройки Foundary",
              "examples": ["Январь 2023 — январь 2024."],
              "active": true,
              "detector": "date_order"
            }
          ],
          "dictionary": [
            {"term": "Go", "aliases": ["Golang"]},
            {"term": "PostgreSQL", "aliases": ["Postgres"]}
          ]
        }
        $json$::jsonb, '632ef2848a024669a6b7438d7b19e4514c128bb75c848442a691b9d14865a064'
    ), (
        '186c0365-9709-4968-a49f-b4b63af57ac7'::uuid,
        'a7f1bc23-6f5e-47d2-a05b-5b2843bb7137'::uuid,
        'profile', 'techie',
        $json$
        {
          "key": "techie",
          "label": "Айтишник",
          "preset": "techie",
          "rules": [
            {
              "rule_id": "TECH-001",
              "revision_id": "7f81218b-d24c-4b00-bc86-f8ea123daa71",
              "statement": "Выдвигать на первый план личный технический вклад, указывая конкретный компонент и способ реализации.",
              "purpose": "Показать глубину работы кандидата по описанным проектам.",
              "scope": {
                "profession": ["it"]
              },
              "severity": "advisory",
              "check_method": "llm",
              "parameters": {},
              "override_policy": "editable",
              "provenance": "Стартовые настройки Foundary",
              "examples": ["В сервисе каталога добавил составной индекс для поиска по категории и статусу."],
              "active": true
            }
          ]
        }
        $json$::jsonb, 'e8edac9a179408e366b1357f1c8866e1189972defd6ed3807c8f21de7ce8ee06'
    )
), rule_checksums(revision_id, checksum) AS (
    VALUES
        ('f79b5cb3-23e7-4706-9dd3-e7b4e5de2f07'::uuid, '901e1a6c4809c4347e7e27ef108a9209d7028f2b524345f2745bd7361f6014a7'),
        ('7f81218b-d24c-4b00-bc86-f8ea123daa71'::uuid, '17820e6759b837874bcb7fe70b863c141bbcc1272bb8fd232234a16d197949e0')
), inserted AS (
    INSERT INTO settings_revisions(revision_id, definition_id, kind, body, checksum, actor, reason)
    SELECT s.revision_id, s.definition_id, s.kind, s.body, s.checksum, 'seed', 'Стартовые настройки Foundary'
    FROM starter AS s
    WHERE NOT EXISTS (
        SELECT 1 FROM settings_workspaces AS w WHERE (w.kind, w.setting_key) = (s.kind, s.setting_key)
    ) AND NOT EXISTS (
        SELECT 1 FROM settings_revisions AS r WHERE r.definition_id = s.definition_id
    )
    RETURNING revision_id, definition_id, kind, body
), entries AS (
    INSERT INTO settings_workspace_entries(revision_id, stage)
    SELECT revision_id, 'active' FROM inserted
), rules AS (
    INSERT INTO settings_rule_revisions(revision_id, checksum)
    SELECT (rule.body->>'revision_id')::uuid, h.checksum
    FROM inserted AS i
    CROSS JOIN LATERAL jsonb_array_elements(i.body->'rules') AS rule(body)
    LEFT JOIN rule_checksums AS h ON h.revision_id = (rule.body->>'revision_id')::uuid
)
INSERT INTO settings_workspaces(definition_id, kind, setting_key, active_revision_id, latest_revision_id)
SELECT i.definition_id, i.kind, s.setting_key, i.revision_id, i.revision_id
FROM inserted AS i JOIN starter AS s USING (revision_id);

COMMIT;
