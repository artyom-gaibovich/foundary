INSERT INTO hh.vacancies (id, vacancy_id, title, employer, description, area, key_skills) VALUES
(900001, '990000001', 'Пилот A — Backend-разработчик', 'Пилот', 'Тестовая вакансия A', '1', 'Python'),
(900002, '990000002', 'Пилот B — Frontend-разработчик', 'Пилот', 'Тестовая вакансия B', '1', 'React'),
(900003, '990000003', 'Пилот C — Инженер по тестированию', 'Пилот', 'Тестовая вакансия C', '1', 'Playwright');

INSERT INTO hh.prompts (id, type, name, prompt_text) VALUES
(900001, 'extract', 'Пилотный разбор выборки', 'Извлеки данные для основного расчёта.'),
(900002, 'extract', 'Пилотный разбор для экспорта', 'Извлеки требования для частотного экспорта.');

INSERT INTO hh.vacancy_extractions (id, prompt_id, vacancy_id, requirements, responsibilities, nice_to_have) VALUES
(900001, 900001, 900001, 'ansible', NULL, NULL),
(900002, 900001, 900003, 'selenium', NULL, NULL),
(900003, 900002, 900001, 'terraform', 'grafana', 'prometheus'),
(900004, 900002, 900002, 'webpack', NULL, NULL);
