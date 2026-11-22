"""Коррекция распознанных сведений с сохранением идентификаторов записей."""

from foundary.common import ApplicationError, new_id, require_uuid
from foundary.resumes.domain.validation import validate_document


def revise_resume(previous, definition, sections, entities):
    original = {entity["id"]: entity for entity in previous["entities"]}
    sources = {source["id"]: source for source in previous["sources"]}
    result = []
    for entity in entities:
        if set(entity) != {"id", "type", "values"} or not isinstance(entity["values"], dict):
            raise ApplicationError("DOCUMENT_INVALID", "Для записи нужны идентификатор, тип и значения.")
        require_uuid(entity["id"])
        old = original.get(entity["id"])
        if old and entity["type"] != old["type"]:
            raise ApplicationError("DOCUMENT_INVALID", "Запись другого типа требует нового идентификатора.")
        before = old["values"] if old else {}
        values = entity["values"]
        changed = sorted(key for key in before.keys() | values.keys() if (key in before) != (key in values) or before.get(key) != values.get(key))
        refs = old["source_refs"].copy() if old else []
        if changed:
            def retained(source_id):
                _, _, field = sources[source_id]["locator"].partition(";field:")
                return field not in changed if field else False

            refs = [source_id for source_id in refs if retained(source_id)]
            source_id = new_id()
            sources[source_id] = {"id": source_id, "kind": "operator_edit", "artifact_ref": previous["version_id"],
                                  "locator": f"entity:{entity['id']};fields:{','.join(changed)}"}
            refs.append(source_id)
        result.append({**entity, "source_refs": refs})
    document = {**previous, "document_id": new_id(), "version_id": new_id(), "sections": sections.copy(),
                "entities": result, "sources": list(sources.values())}
    validate_document(definition, document, allow_missing=True)
    return document
