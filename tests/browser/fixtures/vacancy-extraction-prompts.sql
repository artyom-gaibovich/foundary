INSERT INTO hh.vacancies (id, vacancy_id, title, employer, description, area, key_skills) VALUES
(910001, '991000001', 'Backend Go', 'Учебная команда', 'Обязанности: разрабатывать сервисы на Go. Требования: Go и PostgreSQL. Будет плюсом: опыт с Docker.', '1', 'Go, PostgreSQL, Docker');

INSERT INTO hh.prompts (id, type, name, prompt_text) VALUES
(910001, 'extract', 'Исторический разбор Go', 'Извлеки технические требования к вакансии Backend Go.');
