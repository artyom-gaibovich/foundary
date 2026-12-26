"""Управление сбором резюме и предварительная проверка выдачи."""

from datetime import time
from threading import Lock
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, StrictBool

from foundary.common import ApplicationError
from foundary.demand.domain.collection import schedule_zone
from foundary.runtime.collection_api import JobBody
from foundary.runtime.resume_search import ResumeSearch


PREVIEW_LOCK = Lock()
PREVIEW_WAIT_SECONDS = 5


class ResumeJob(JobBody):
    settings: ResumeSearch


class Account(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verified: StrictBool


def resume_collection_routes(services):
    router = APIRouter(prefix="/api/resume-collection")

    @router.get("/account")
    def account():
        return {"verified": services.resume_queue.verified()}

    @router.put("/account")
    def set_account(body: Account):
        return services.resume_queue.set_verified(body.verified)

    @router.post("/preview")
    def preview(body: ResumeSearch):
        # Отмена запроса в браузере не прерывает синхронное чтение сайта в потоке API.
        if not PREVIEW_LOCK.acquire(timeout=PREVIEW_WAIT_SECONDS):
            raise ApplicationError("RESUME_PREVIEW_BUSY", "Идёт другой подсчёт. Повторите через несколько секунд.", 503)
        try:
            with services.resume_source.session() as session:
                return session.preview(body.model_dump(mode="json", exclude_none=True))
        finally:
            PREVIEW_LOCK.release()

    @router.get("/jobs")
    def jobs():
        return {"jobs": services.resume_queue.jobs()}

    def save(body, job_id=None):
        schedule_zone(body.timezone)
        return services.resume_queue.save_job(body.name, body.settings.model_dump(mode="json", exclude_none=True),
                              time.fromisoformat(body.local_time), body.timezone, body.enabled,
                              job_id=job_id, revision=body.revision)

    @router.post("/jobs", status_code=201)
    def create(body: ResumeJob):
        return save(body)

    @router.put("/jobs/{job_id}")
    def update(job_id: UUID, body: ResumeJob):
        return save(body, job_id)

    @router.post("/jobs/{job_id}/run", status_code=202)
    def run_job(job_id: UUID):
        return services.resume_queue.enqueue(job_id=job_id)

    @router.post("/runs", status_code=202)
    def run_once(body: ResumeSearch):
        return services.resume_queue.enqueue(settings=body.model_dump(mode="json", exclude_none=True))

    @router.get("/runs")
    def runs(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
        return {"runs": services.resume_queue.runs(limit=limit, offset=offset)}

    @router.get("/runs/{run_id}")
    def run(run_id: UUID):
        return services.resume_queue.run(run_id)

    @router.post("/runs/{run_id}/stop")
    def stop(run_id: UUID):
        return services.resume_queue.stop(run_id)

    @router.post("/runs/{run_id}/retry", status_code=202)
    def retry(run_id: UUID):
        return services.resume_queue.retry(run_id)

    return router
