"""Последовательный сбор резюме с восстановлением по сохранённой выдаче."""

from foundary.common import ApplicationError
from foundary.runtime_logging import log_context, write_event


class ResumeWorker:
    def __init__(self, store, source, catalog):
        self.store = store
        self.source = source
        self.catalog = catalog

    def run_one(self):
        with self.store.worker_lock() as acquired:
            if not acquired:
                return False
            run = self.store.claim()
            if run is None:
                return False
            with log_context(correlation_id=run["correlation_id"], run_id=run["run_id"],
                             stage="resume_collection", attempt_number=run["attempts"]):
                self._run(run)
            return True

    def _run(self, run):
        write_event("operation.attempt.started", level="INFO", outcome="started")
        error = None
        try:
            with self.source.session() as source:
                self._collect(run, source)
        except ApplicationError as exc:
            error = exc
        except Exception:
            error = ApplicationError("RESUME_COLLECTION_FAILED", "Не удалось завершить сбор резюме.", 500)

        if error and error.code == "HH_RESUME_DAILY_LIMIT":
            paused = self.store.pause_until_reset(run["run_id"])
            write_event("operation.attempt.completed", level="WARNING" if paused else "INFO",
                        outcome="failed" if paused else "cancelled", error_code=error.code)
            if paused:
                write_event("operation.retry.scheduled", level="INFO", outcome="scheduled", error_code=error.code)
            return

        if not self.store.finish(run["run_id"], error):
            write_event("operation.attempt.completed", level="INFO", outcome="cancelled")
            return
        outcome = "failed" if error else "succeeded"
        code = error.code if error else None
        write_event("operation.attempt.completed", level="WARNING" if error else "INFO", outcome=outcome, error_code=code)
        write_event("operation.completed", level="ERROR" if error else "INFO", outcome=outcome, error_code=code)

    def _collect(self, run, source):
        run_id = run["run_id"]

        def stopped():
            return self.store.stopped(run_id)

        ids = run["search_ids"]
        if ids is None:
            ids = list(dict.fromkeys(source.search(run["settings"], stopped)))
            if not self.store.search_result(run_id, ids, source.counts):
                return
        processed = self.store.stored_ids(run_id).union(run["unavailable_ids"])
        for hh_id in ids:
            if hh_id in processed:
                continue
            if stopped():
                return
            try:
                card = source.card(hh_id)
            except ApplicationError as error:
                if error.code != "HH_RESUME_UNAVAILABLE":
                    raise
                card = None
            if not self.store.save_card(run_id, hh_id, card, self.catalog):
                return
