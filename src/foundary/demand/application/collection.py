"""Оркестрация очереди, сохранения карточек и извлечения требований."""

from datetime import datetime, timezone

from foundary.common import ApplicationError
from foundary.demand.domain.collection import CARD_FIELDS
from foundary.runtime_logging import log_context, write_event


class VacancyCollectionWorker:
    def __init__(self, store, source, catalog, extraction):
        self.store = store
        self.source = source
        self.catalog = catalog
        self.extraction = extraction

    def run_one(self):
        with self.store.worker_lock() as acquired:
            if not acquired:
                return False
            run = self.store.claim()
            if run is None:
                return False
            with log_context(correlation_id=run["correlation_id"], run_id=run["run_id"]):
                self._run(run)
            return True

    def _run(self, run):
        run_id = run["run_id"]
        phase = "collection" if run["collection_state"] != "succeeded" else "extraction"
        write_event("operation.attempt.started", level="INFO", outcome="started",
                    stage="vacancy_collection", attempt_number=run["attempts"])
        try:
            with self.catalog.connection() as catalog:
                if phase == "collection":
                    self.store.phase(run_id, phase, "running")
                    with self.source.session() as source:
                        self._collect(run, catalog, source)
                    self.store.phase(run_id, phase, "succeeded")
                    phase = "extraction"
                if run["settings"]["selection_ids"]:
                    self.store.phase(run_id, phase, "running")
                    catalog.prepare_extractions()
                    self.extraction.run(run, catalog)
                    self.store.phase(run_id, phase, "succeeded")
                else:
                    self.store.phase(run_id, phase, "skipped")
        except ApplicationError as error:
            self.store.phase(run_id, phase, "failed")
            self.store.finish(run_id, error)
            write_event("operation.completed", level="WARNING", outcome="failed", error_code=error.code)
        else:
            self.store.finish(run_id)
            write_event("operation.completed", level="INFO", outcome="succeeded")

    def _collect(self, run, catalog, source):
        run_id, settings = run["run_id"], run["settings"]
        hh_ids = run["search_ids"]
        if hh_ids is None:
            hh_ids = source.search(settings)
            self.store.search_result(run_id, hh_ids)
        catalog.prepare()
        staged = self.store.cards(run_id)
        maximum = catalog.maximum_key()
        unavailable = set(run["unavailable_ids"])
        for hh_id in hh_ids:
            if hh_id in unavailable:
                continue
            row = staged.get(hh_id)
            if row is None:
                try:
                    card = source.card(hh_id)
                except ApplicationError as error:
                    if error.code != "HH_VACANCY_UNAVAILABLE":
                        raise
                    self.store.card_unavailable(run_id, hh_id)
                    continue
                previous = catalog.current(hh_id)
                version = datetime.now(timezone.utc).isoformat()
                change = "new" if previous is None else (
                    "updated" if any(card[key] != previous[key] for key in CARD_FIELDS) else "unchanged"
                )
                card.update(
                    loaded_at=version, updated_at=version,
                    created_at=previous["created_at"] if previous else version,
                    search_query=(previous["search_query"] or settings["query"]) if previous else settings["query"],
                )
                row = self.store.stage_card(run_id, hh_id, card, change, previous["id"] if previous else None, maximum)
            if not row["stored"]:
                catalog.save_card(row["card_id"], hh_id, row["card"])
                self.store.card_stored(run_id, hh_id)
