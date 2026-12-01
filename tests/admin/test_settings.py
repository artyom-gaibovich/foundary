"""Предметные сценарии настроек, разрешения правил и конкурентной записи."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from psycopg.errors import RaiseException
from psycopg.types.json import Jsonb

from foundary.common import ApplicationError, checksum, new_id
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_services
from foundary.settings.domain.rules import RuleLayer, resolve
from foundary.settings.domain.workspace import prepare
from foundary.storage.legacy import CATALOG, cutover, verify
from foundary.storage.migrations import migrate

AUDIT = {"actor": "Оператор теста", "reason": "Проверка синтетических настроек"}


def profession(definition, document):
    reviews = {}
    parts = [
        ("Устранил повторную обработку запроса", "через ключ идемпотентности", "повтор возвращает сохранённый результат."),
        ("Ограничил очередь обработчиков", "семафором", "число одновременно исполняемых запросов контролируется."),
        ("Добавил проверку схемы", "до записи", "некорректные сообщения возвращаются с объяснением."),
    ]
    achievements = [entity for entity in document["entities"] if entity["type"] == "achievement"]
    if achievements:
        reviews = {e["id"]: dict(zip(("what", "how", "result"), p, strict=True)) for e, p in zip(achievements, parts, strict=True)}
    return {"structure": definition, "examples": [{"label": "Синтетический пример", "document": document, "achievement_reviews": reviews}],
            "parent_id": None, "dictionary": [{"term": "Термин", "aliases": ["Вариант"]}], "rules": []}


def rule(code="TONE-001", **properties):
    return {"rule_id": code, "revision_id": new_id(), "statement": "Соблюдать согласованную форму.",
            "purpose": "Единая подача.", "provenance": "Синтетический реестр", "severity": "required",
            "check_method": "human", "scope": {}, "parameters": {}, "override_policy": "editable",
            "examples": ["Проверочный пример"], "active": True, **properties}


def cap(limit, previous):
    return rule("MAX-SKILLS", statement=f"Предел {limit}", check_method="deterministic", detector="skill_cap",
                parameters={"max_skills": limit}, override_policy="tighten_only", overrides_revision_id=previous)


def test_admission_checks_it_teacher_and_forbids_programs(contracts):
    for definition, document in contracts:
        body = profession(definition, document)
        assert prepare("profession", body, new_id(), new_id())[1] == definition["profession_key"]
    it = profession(*contracts[0])
    invalid = deepcopy(it)
    next(entity for entity in invalid["examples"][0]["document"]["entities"] if entity["type"] == "achievement")["values"]["text"] = "Достижение без способа и результата."
    with pytest.raises(ApplicationError) as error:
        prepare("profession", invalid, new_id(), new_id())
    assert error.value.details[0]["path"] == "body.examples.0.document.entities.5.values.text.what"
    it["structure"]["types"]["job"]["fields"][0]["python"] = "print('unsupported')"
    with pytest.raises(ApplicationError) as error:
        prepare("profession", it, new_id(), new_id())
    assert error.value.details[0]["path"].startswith("body.structure.types.job.fields.0")


def test_resolution_matrix_and_one_off_profile_precedence():
    context = {"mode": "point", "profession": "teacher", "grade": "senior"}
    parent = cap(28, "system:MAX-SKILLS:1")
    direction = cap(25, parent["revision_id"])
    next_cap = cap(23, direction["revision_id"])
    inactive = rule("INACTIVE", active=False)
    elsewhere = rule("ELSEWHERE", scope={"profession": ["it"], "grade": ["senior"]})
    pools = [RuleLayer("Родитель", [parent], "parent"), RuleLayer("Направление", [next_cap, inactive, direction, elsewhere], "profession")]
    temporary = RuleLayer("Операция", [cap(24, "profile:techie:cap:1")], "one_off")
    result = resolve(context, pools, "techie", "honest", ["Docker"], {}, temporary)
    assert not result["can_start"] and result["max_skills"] == 20
    assert result["conflicts"][0]["code"] == "RULE_CONFLICT"
    assert [entry["to"]["rule"]["parameters"]["max_skills"] for entry in result["overrides"]] == [28, 25, 23, 20]
    excluded = {entry["rule"]["rule_id"]: entry["reason"] for entry in result["excluded"]}
    assert excluded["INACTIVE"] == "inactive" and excluded["ELSEWHERE"] == "out_of_scope"
    assert result["inject"] == []
    for density in ("balance", "monster"):
        result = resolve(context, pools, density, "overreach", ["Docker"], {})
        assert result["can_start"] and result["inject"] == ["Docker"] and result["policy_exceptions"][0]["rule_id"] == "EV-003"
        assert result["max_skills"] == 23
    with pytest.raises(ApplicationError) as error:
        resolve({**context, "mode": "niche"}, pools, "balance", "overreach", [], {})
    assert error.value.code == "INVALID_POLICY"


def test_resolution_blocks_semantic_and_locked_conflicts():
    first, second = rule("FIRST", statement="Использовать первое лицо."), rule("SECOND", statement="Избегать первого лица.")
    context = {"mode": "niche", "profession": "teacher"}
    result = resolve(context, [RuleLayer("Две инструкции", [first, second], "profession")], "balance", None, [], {})
    assert not result["can_start"] and result["conflicts"][0]["status"] == "unreviewed"
    pair = frozenset((first["revision_id"], second["revision_id"]))
    reviewed = resolve(context, [RuleLayer("Две инструкции", [first, second], "profession")], "balance", None, [], {pair: "Оценено оператором"})
    assert reviewed["can_start"] and reviewed["resolution_hash"] != result["resolution_hash"]
    protected = rule("EV-002", overrides_revision_id="system:EV-002:1")
    wildcard = rule("WILD", scope={"role": ["*"]})
    result = resolve(context, [RuleLayer("Направление", [protected, wildcard], "profession")], "balance", None, [], {})
    assert {entry["code"] for entry in result["conflicts"]} == {"NEEDS_CONTEXT", "RULE_CONFLICT"}


def client_for(db, tmp_path):
    return TestClient(create_app(build_services(db, tmp_path), readiness=lambda: db.ready("migrations/admin"),
                                 storage_status=lambda: {"backend": "postgres"}))


def edit(client, definition_id, kind, body, expected=None, stage="draft"):
    return client.put(f"/api/settings/workspaces/{definition_id}", json={
        **AUDIT, "kind": kind, "body": body, "expected_revision_id": expected, "stage": stage,
    })


def test_postgres_starter_settings_are_usable_and_repeatable(empty_db, tmp_path):
    db = empty_db
    migrate(db, "migrations/admin")
    with db.connection() as conn:
        revisions = conn.execute("SELECT * FROM settings_revisions").fetchall()
        registered = conn.execute("SELECT revision_id, checksum FROM settings_rule_revisions").fetchall()
        rule_checksums = {str(row["revision_id"]): row["checksum"] for row in registered}
        assert conn.execute("SELECT count(*) AS total FROM resume_versions").fetchone()["total"] == 0

    assert {row["kind"] for row in revisions} == {"profession", "profile"}
    for row in revisions:
        body, _ = prepare(row["kind"], row["body"], str(row["definition_id"]), str(row["revision_id"]))
        assert row["body"] == body and row["checksum"] == checksum(body)
        for item in body["rules"]:
            assert rule_checksums[item["revision_id"]] == checksum(item)

    source = SimpleNamespace(read=lambda: {table: [] for table in CATALOG})
    report = verify(db, source.read())
    assert report["verified"] and report["rows"] == 0
    cutover(db, source, report["report_hash"], source_quiesced=True)

    with client_for(db, tmp_path) as client:
        items = client.get("/api/settings/workspaces").json()["workspaces"]
        direction, profile = (next(item for item in items if item["key"] == key) for key in ("it", "techie"))
        assert direction["active_revision_id"] and profile["active_revision_id"]
        response = client.post("/api/settings/resolve", json={
            "context": {"mode": "niche"}, "profession_id": direction["definition_id"],
            "profile_id": profile["definition_id"],
        })
        assert response.status_code == 200, response.text
        resolved = response.json()
        assert resolved["can_start"] and resolved["max_skills"] == 20
        assert {"CR-006", "LOG-001", "DATE-ORDER", "TECH-001"} <= {
            entry["rule"]["rule_id"] for entry in resolved["effective_rules"]
        }

        updated = edit(client, profile["definition_id"], "profile", {
            "key": "techie", "label": "Профиль оператора", "preset": "techie", "rules": [],
        }, profile["latest_revision_id"])
        assert updated.status_code == 201, updated.text
        migrate(db, "migrations/admin")
        with db.connection() as conn:
            assert conn.execute("SELECT count(*) AS total FROM settings_revisions").fetchone()["total"] == 3
        assert client.get(f"/api/settings/workspaces/{profile['definition_id']}").json() == updated.json()


def test_postgres_starter_settings_skip_activated_database(db):
    db.ready("migrations/admin")
    with db.connection() as conn:
        assert conn.execute("SELECT 1 FROM settings_workspaces").fetchone() is None


def test_postgres_racing_first_save_and_racing_edit(db, tmp_path):
    workspace_id = new_id()
    with client_for(db, tmp_path) as client:
        def race(expected, first, second):
            start = Barrier(2)

            def run(label):
                body = {"key": "race", "label": label, "preset": "balance", "rules": []}
                start.wait(timeout=5)
                return edit(client, workspace_id, "profile", body, expected)

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(run, (first, second)))
            assert sorted(response.status_code for response in results) == [201, 409]
            winner = next(response.json() for response in results if response.status_code == 201)
            assert client.get("/api/settings/workspaces/" + workspace_id).json() == winner
            return winner["latest_revision_id"]

        first = race(None, "Первый", "Второй")
        latest = race(first, "Третий", "Четвёртый")
        entries = client.get(f"/api/settings/workspaces/{workspace_id}/history").json()["revisions"]
        assert [item["revision_id"] for item in entries] == [latest, first]
        with pytest.raises(RaiseException):
            with db.connection() as conn:
                conn.execute("UPDATE settings_revisions SET reason='Подмена' WHERE revision_id=%s", (first,))


def test_postgres_rules_restore_legacy_get_and_ephemeral_reuse(db, tmp_path, contracts):
    teacher = profession(*contracts[1])
    base_rule = rule()
    teacher["rules"] = [base_rule]
    direction, profile, operation = new_id(), new_id(), new_id()
    with client_for(db, tmp_path) as client:
        first = edit(client, direction, "profession", teacher, stage="active")
        assert first.status_code == 201, first.text
        old = first.json()["active_revision_id"]
        teacher["rules"][0]["purpose"] = "Уточнённое назначение."
        updated = edit(client, direction, "profession", teacher, old, "active")
        assert updated.status_code == 201, updated.text
        current = updated.json()["active_revision_id"]
        assert updated.json()["active"]["body"]["rules"][0]["revision_id"] != teacher["rules"][0]["revision_id"]
        got = client.get(f"/api/settings/revisions/{old}")
        assert got.status_code == 200 and "sections" in got.json()["body"]
        restored = client.post(f"/api/settings/workspaces/{direction}/restore/{old}", json={
            **AUDIT, "kind": "profession", "expected_revision_id": current,
        })
        assert restored.status_code == 201, restored.text
        new = restored.json()["active_revision_id"]
        assert new not in (old, current)
        history = client.get(f"/api/settings/workspaces/{direction}/history").json()["revisions"]
        assert [entry["revision_id"] for entry in history] == [new, current, old]
        assert history[0]["restored_from"] == old and history[0]["body"]["rules"] == history[2]["body"]["rules"]
        assert history[1]["body"]["rules"][0]["purpose"] == "Уточнённое назначение."
        active_profile = edit(client, profile, "profile", {"key": "operator_profile", "label": "Локальный профиль", "preset": "balance", "rules": []}, stage="active").json()
        temporary = rule("LOCAL", statement="Разовое изменение.")
        base_context = {"context": {"mode": "point", "profession": "teacher"}, "policy": "overreach", "gap": ["Docker"], "profile_id": profile}
        run = client.post("/api/settings/resolve", json={**base_context, "one_off": [temporary], "operation_id": operation}).json()
        assert any(item["layer"] == "one_off" for item in run["effective_rules"])
        again = client.post("/api/settings/resolve", json={**base_context, "operation_id": new_id()}).json()
        assert all(item["layer"] != "one_off" for item in again["effective_rules"])
        reuse = client.post(f"/api/settings/workspaces/{profile}/reuse-rule", json={
            **AUDIT, "rule": temporary, "operation_id": operation, "expected_revision_id": active_profile["latest_revision_id"],
        })
        assert reuse.status_code == 201, reuse.text
        reused = reuse.json()
        assert reused["latest"]["stage"] == "draft" and reused["active"]["body"]["rules"] == []
        entry = client.get(f"/api/settings/workspaces/{profile}/history").json()["revisions"][0]
        assert entry["body"]["rules"][0]["statement"] == "Разовое изменение." and entry["actor"] == AUDIT["actor"]


def test_legacy_settings_projection_and_unchanged_structure(db, tmp_path, contracts):
    definition, _ = contracts[0]
    rule_id = new_id()
    raw = {
        "id": "DEMO-001", "category_id": "demo", "severity": "blocker", "check_method": "deterministic",
        "detector": "unsupported-check", "statement": "Синтетическое правило", "rationale": "Проверка происхождения",
        "example_good": "Положительный пример", "example_bad": "Отрицательный пример", "ord": 1,
    }
    with db.connection() as conn:
        conn.execute("""
            INSERT INTO settings_revisions(revision_id,definition_id,kind,body,checksum,actor,reason)
            VALUES (%s,%s,'legacy_structure',%s,'synthetic','test','Перенос')
        """, (definition["revision_id"], definition["definition_id"], Jsonb(definition)))
        for table, source, target in [
            ("rules.rule", raw, rule_id),
            ("rules.rule_applies_section", {"rule_id": "DEMO-001", "section": "about", "position": 1}, new_id()),
        ]:
            conn.execute("INSERT INTO legacy_rows VALUES (%s,%s,%s,%s,'synthetic')",
                         (table, str(uuid4()), target, Jsonb(source)))
    with client_for(db, tmp_path) as client:
        assert client.get("/api/settings/revisions/" + definition["revision_id"]).json()["body"] == definition
        imported = client.get("/api/settings/imported").json()
        assert imported["structures"][0]["revision_id"] == definition["revision_id"]
        card = imported["rules"][0]
        assert card["source_detector"] == "unsupported-check" and not card["rule"]["active"]
        projected = card["rule"]
        assert projected["scope"]["section"] == ["about"]
        response = edit(client, new_id(), "rule_pack", {"key": "legacy_cards", "label": "Перенос", "placement": "general", "rules": [projected]})
        assert response.status_code == 201, response.text
        resolved = client.post("/api/settings/resolve", json={"context": {"mode": "niche", "profession": "it", "section": "about"}}).json()
        assert all(item["rule"]["rule_id"] != projected["rule_id"] for item in resolved["effective_rules"])
