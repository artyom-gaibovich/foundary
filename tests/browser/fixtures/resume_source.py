"""Изолированная демонстрация. Подключается только отдельным тестовым Compose."""

from contextlib import contextmanager
from time import sleep

from foundary.runtime import bootstrap
from foundary.runtime.api import application
from foundary.storage.postgres import Database


class SyntheticSource:
    def __init__(self, queue):
        self.queue = queue

    @contextmanager
    def session(self):
        yield self

    def _ids(self, settings):
        ids = ["demo01", "demo02", "demo03", "demo04", "demo05"]
        if settings.get("area") == "1":
            ids = ["demo01", "demo04"]
        return ids

    def preview(self, settings):
        ids = self._ids(settings)
        return {"total": len(ids), "available": len(ids if self.queue.verified() else self._visible(ids))}

    @staticmethod
    def _visible(ids):
        return [s for s in ids if s <= "demo03"]

    def search(self, settings, stopped):
        self.counts = tuple(self.preview(settings).values())
        ids = self._ids(settings)
        return ids if self.queue.verified() else self._visible(ids)

    def card(self, hh_id):
        sleep(0.35)
        pos = int(hh_id[-1]) - 1
        with self.queue.db.connection() as conn:
            repeat = conn.execute("SELECT EXISTS(SELECT 1 FROM collected_resumes WHERE hh_id=%s) AS yes",
                                  (hh_id,)).fetchone()["yes"]
        title = ["Backend-разработчик Node.js", "Разработчик сервисов на Node.js", "Инженер-программист Node.js",
                 "Разработчик Node.js", "Ведущий разработчик Node.js"][pos]
        text = "Поддерживаю сервис доставки.\n\nПочта check@example.invalid"
        if pos == 0 and repeat:
            text += "\nНастроил фоновые задачи."
        complete = pos != 2
        data = {"title": title, "region": ["Москва", "Самара", "Казань", "Москва", "Омск"][pos],
                "total_experience": "4 года", "experience": [], "skills": []}
        if complete:
            data.update(experience=[dict(company="Пример Логистика", period="2022 — по настоящее время",
                                         position=title, description=text if not pos else "Разработал сервис остатков.")],
                        skills=[dict(name="Node.js", level="Продвинутый"), dict(name="PostgreSQL")],
                        salary=dict(amount=250000, currency="RUB"), work_format=["Удалённо"],
                        education=[dict(year=2021, institution="Учебный университет", program="Информатика")],
                        about="Провожу разборы планов выполнения SQL.", languages=[dict(name="Английский", level="B2")])
        return {"complete": complete, "updated_at": f"2026-12-{20-pos:02}T00:00:00Z", "resume": data}


def app():
    bootstrap.employer_source = SyntheticSource
    return application()


if __name__ == "__main__":
    bootstrap.employer_source = SyntheticSource
    worker = bootstrap.build_resume_worker(Database.from_environment())
    while True:
        if not worker.run_one():
            sleep(0.5)
