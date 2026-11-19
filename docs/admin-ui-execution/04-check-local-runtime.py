"""Проверка рабочего экземпляра после миграции. Все запросы используют GET."""

import json
import os
from urllib.request import urlopen

BASE = os.environ.get("FOUNDRY_LOCAL_URL", "http://127.0.0.1:11180")


def get(path):
    with urlopen(BASE + path, timeout=8) as response:
        return json.load(response)


def run():
    assert get("/health/ready") == {"ready": True}
    storage = get("/api/storage")
    assert storage["backend"] == "postgres"
    assert storage["demand_source"] == "clickhouse"
    versions = get("/api/versions")["versions"]
    assert len(versions) == storage["versions"] == 6
    structures = {version["body"]["structure_revision_id"] for version in versions}
    for revision in structures:
        saved = get("/api/settings/revisions/" + revision)
        assert saved["kind"] == "legacy_structure"
        assert saved["body"]["revision_id"] == revision and saved["body"]["sections"]
    references = get("/api/history/unavailable")["references"]
    assert len(references) == storage["unavailable_references"] == 13
    imported = get("/api/settings/imported")
    assert len(imported["rules"]) == 114
    assert len(imported["role_packs"]) == 5
    assert len(get("/api/vacancies?limit=1")["vacancies"]) == 1
    operations = get("/api/operations")
    assert operations == {"operations": []}
    with urlopen(BASE + "/operations", timeout=8) as response:
        assert response.status == 200
        assert response.headers.get("content-security-policy")
        assert "<div id=\"root\">" in response.read().decode()
    return {"ready": True, "storage": storage["backend"], "versions": len(versions),
            "referencedStructures": len(structures), "unavailableReferences": len(references),
            "importedRules": len(imported["rules"]), "rolePacks": len(imported["role_packs"]),
            "sampleVacancies": 1, "operations": len(operations["operations"]), "operationsRoute": 200}


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
