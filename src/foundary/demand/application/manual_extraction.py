"""Ручное извлечение из выделенных каталожных вакансий."""

from foundary.common import ApplicationError, checksum
from foundary.demand.application.collection_extraction import extraction_digest
from foundary.runtime_logging import current_correlation_id, log_context, write_event

STAGE = "vacancy_extraction"


class ManualExtraction:
    def __init__(self, demand, read_cards, freeze_connection, store):
        self.demand = demand
        self.read_cards = read_cards
        self.freeze_connection = freeze_connection
        self.store = store

    def start(self, workspace_id, revision, keys, prompt_id, connection_id, run_id, *, prompt_revision=None):
        keys = sorted(set(keys))
        request = [workspace_id, revision, keys, prompt_id, connection_id]
        if prompt_revision is not None:
            request.append(prompt_revision)
        digest = checksum(request)
        previous = self.store.confirmed(run_id, digest)
        if previous is not None:
            return previous

        def prepare():
            return self._prepare(workspace_id, revision, keys, prompt_id, prompt_revision, connection_id)

        run, created = self.store.enqueue(run_id, workspace_id, revision, digest, prepare)
        if created:
            write_event("operation.queued", level="INFO", outcome="queued", stage=STAGE, **run)
        return run

    def _prepare(self, workspace_id, revision, keys, prompt_id, prompt_revision, connection_id):
        workspace = self.demand.read(workspace_id)
        if workspace["revision"] != revision:
            raise ApplicationError("DEMAND_REVISION_CONFLICT", "Выборка изменилась. Откройте актуальную редакцию.", 409)
        body = workspace["body"]
        if body["mode"] != "niche":
            raise ApplicationError("DEMAND_EXTRACTION_UNAVAILABLE", "Извлечение доступно в составе рабочей выборки.", 409)
        catalog_keys = {row["key"] for row in body["vacancies"] if row["source"] == "clickhouse"}
        if not keys or not catalog_keys.issuperset(keys):
            raise ApplicationError("DEMAND_VACANCY_NOT_FOUND", "В составе выборки есть не все выделенные вакансии.", 409)
        selection = body.get("selection")
        prompt = self.demand.active_prompt(prompt_id, prompt_revision)
        if selection and self.demand.selection(selection["id"])["revision"] != selection["revision"]:
            raise ApplicationError("DEMAND_SELECTION_CONFLICT", "Настройки отбора изменились. Пересчитайте выборку.", 409)

        connection = self.freeze_connection(connection_id)
        card_ids = {int(key) for key in keys}
        cards = self.read_cards(card_ids)
        if cards.keys() != card_ids:
            raise ApplicationError("DEMAND_VACANCY_NOT_FOUND", "Часть выбранных вакансий недоступна в каталоге.", 409)
        items = [(card_id, card, extraction_digest(card, prompt, connection)) for card_id, card in sorted(cards.items())]
        return selection, prompt, connection, items

    def runs(self, workspace_id, limit, offset):
        return self.store.runs(workspace_id, limit, offset)

    def run(self, workspace_id, run_id):
        return self.store.run(workspace_id, run_id)

    def retry(self, workspace_id, run_id):
        run = self.store.retry(workspace_id, run_id)
        write_event("operation.queued", level="INFO", outcome="queued", stage=STAGE,
                    request_correlation_id=current_correlation_id(), **run)
        return run


class ManualExtractionWorker:
    def __init__(self, store, extraction, catalog):
        self.store = store
        self.extraction = extraction
        self.catalog = catalog

    def run_one(self):
        with self.store.worker_lock() as acquired:
            if not acquired:
                return False
            run = self.store.claim()
            if run is None:
                return False
            with log_context(run_id=run["run_id"], correlation_id=run["correlation_id"],
                             stage=STAGE, attempt_number=run["attempts"]):
                self._run(run)
            return True

    def _run(self, run):
        run_id = run["run_id"]
        write_event("operation.attempt.started", level="INFO", outcome="started")
        error = None
        try:
            with self.catalog.connection() as catalog:
                catalog.prepare_extractions()
                for item in self.store.pending(run_id):
                    self._extract(run, item, catalog)
        except ApplicationError as failure:
            error = failure
        if error is None and self.store.has_errors(run_id):
            error = ApplicationError("VACANCY_EXTRACTION_PARTIALLY_FAILED", "Часть вакансий не обработана. Смотрите причины в составе запуска.")
        self.store.finish(run_id, error)
        if error:
            write_event("operation.attempt.completed", level="WARNING", outcome="failed", error_code=error.code)
            write_event("operation.completed", level="ERROR", outcome="failed", error_code=error.code)
        else:
            write_event("operation.attempt.completed", level="INFO", outcome="succeeded")
            write_event("operation.completed", level="INFO", outcome="succeeded")

    def _extract(self, run, item, catalog):
        try:
            published = self.extraction.run(item, run["prompt"], run["connection"], catalog)
        except ApplicationError as error:
            self.store.finish_item(run["run_id"], item["card_id"], "failed", error)
        else:
            self.store.finish_item(run["run_id"], item["card_id"], "succeeded" if published else "superseded")
