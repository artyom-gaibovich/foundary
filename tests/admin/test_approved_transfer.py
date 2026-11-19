"""Реальный исходный снимок: узкое разрешение оператора и отрицательные сценарии."""

import copy
import json
import os
from pathlib import Path
import pytest
from foundary.common import ApplicationError
from foundary.storage.legacy import ClickHouseSource, analyze, copy_rows, verify, cutover
from foundary.storage.legacy_resume import materialize_documents
from foundary.demand.infrastructure.clickhouse import clickhouse_client


@pytest.fixture
def real_source():
    if os.environ.get("FOUNDARY_TEST_REAL_SOURCE") != "1":
        pytest.skip("Реальный ClickHouse проверяется только явно")
    client = clickhouse_client()
    try:
        data = ClickHouseSource(client).read()
        manifest = json.loads(Path("migrations/admin/approved-unavailable-links.json").read_text())
        yield data, manifest
    finally:
        client.close()


def test_approved_manifest_is_exact_and_source_bound(real_source):
    data, manifest = real_source
    assert len(analyze(data)[0]["issues"]) == 13
    approved = analyze(data, manifest)[0]
    assert not approved["issues"] and len(approved["unavailable_references"]) == 13
    shuffled = {table: list(reversed(rows)) for table, rows in reversed(list(data.items()))}
    assert analyze(shuffled, manifest)[0] == approved
    modified = copy.deepcopy(manifest)
    modified["entries"][0]["field"] = "different_field"
    assert analyze(data, modified)[0]["issues"]
    changed = copy.deepcopy(data)
    changed["resume.resume"][0]["about_summary"] = "Иная исходная запись"
    assert analyze(changed, manifest)[0]["issues"]
    broken = copy.deepcopy(data)
    broken["analysis.adapt_plan"][0]["candidate_slug"] = "nonexistent-synthetic-source"
    assert analyze(broken, manifest)[0]["issues"]
    false_match = copy.deepcopy(data)
    false_match["resume.resume"][0]["version_label"] = manifest["entries"][0]["source_version_label"]
    assert analyze(false_match, manifest)[0]["issues"]


def test_actual_copy_repeat_projection_and_corruption_block(db, real_source):
    data, manifest = real_source
    with pytest.raises(ApplicationError):
        copy_rows(db, data)
    with pytest.raises(ApplicationError) as error:
        copy_rows(db, data, stop_after=17, manifest=manifest)
    assert error.value.code == "TRANSFER_INTERRUPTED"
    copy_rows(db, data, manifest=manifest)
    materialize_documents(db, data)
    first = verify(db, data, manifest)
    assert first["verified"] and first["mapped_documents"] == 6
    assert len(first["unavailable_references"]) == 13
    copy_rows(db, data, manifest=manifest)
    materialize_documents(db, data)
    assert verify(db, data, manifest)["report_hash"] == first["report_hash"]
    shuffled = {table: list(reversed(rows)) for table, rows in reversed(list(data.items()))}
    assert verify(db, shuffled, manifest)["report_hash"] == first["report_hash"]
    assert not verify(db, data)["verified"]
    with db.connection() as conn:
        # Только отдельная тестовая база: имитируем повреждение сохранённой копии.
        conn.execute("ALTER TABLE legacy_unavailable_references DISABLE TRIGGER USER")
        conn.execute("UPDATE legacy_unavailable_references SET source_version_label='damaged-copy' WHERE ctid=(SELECT ctid FROM legacy_unavailable_references LIMIT 1)")
        conn.execute("ALTER TABLE legacy_unavailable_references ENABLE TRIGGER USER")
    assert not verify(db, data, manifest)["verified"]
    class FixedSource:
        def read(self):
            return copy.deepcopy(data)
    with pytest.raises(ApplicationError) as error:
        cutover(db, FixedSource(), first["report_hash"], source_quiesced=True, manifest=manifest)
    assert error.value.code == "CUTOVER_BLOCKED"
