"""HTTP-контракт частотного экспорта без внешних баз данных."""

from codecs import BOM_UTF8
from io import BytesIO
import re
from zipfile import ZipFile

from fastapi.testclient import TestClient

from foundary.common import new_id
from foundary.demand.domain.workspace import vacancy_record
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_services


def test_frequency_export_uses_selected_rows_and_requested_extractions(tmp_path, monkeypatch):
    def vacancy(key, skill):
        return vacancy_record(
            "clickhouse", key, f"10{key}", None, None, None,
            {"key_skills": skill, "requirements": "Старый текст"}, extraction={"prompt_id": 1},
        )

    workspace_id = new_id()
    workspace = {"revision": 2, "body": {
        "vacancies": [vacancy("1", "Python, Python"), vacancy("2", "Kafka"), vacancy("3", "Playwright")],
        "excluded_vacancies": ["3"],
        "input": {"frequency": {"min_df": 1, "min_token_len": 3}},
    }}
    services = build_services(None, tmp_path)
    monkeypatch.setattr(services.demand.store, "read", lambda _: workspace)
    requests = []

    def latest_extractions(card_ids, prompt_id):
        requests.append((card_ids, prompt_id))
        return {1: {"requirements": "Сервисы, сервиса, Go", "responsibilities": None}}

    monkeypatch.setattr(services.demand.vacancies, "latest_extractions", latest_extractions)
    app = create_app(services, readiness=lambda: None, storage_status=lambda: {})
    path = f"/api/demand/workspaces/{workspace_id}/frequency-export"
    body = {"revision": 2, "vacancy_keys": ["1", "3"], "prompt_id": 2,
            "sections": ["skills", "requirements", "responsibilities", "nice_to_have"]}

    with TestClient(app) as client:
        preview = client.post(path + "/preview", json=body)
        assert preview.status_code == 200
        assert preview.json() == {"covered": 1, "total": 2}
        response = client.post(path, json=body)
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/zip"
        disposition = response.headers["content-disposition"]
        match = re.fullmatch(r'attachment; filename="(\d{8}T\d{6}Z_vacancy-frequency)\.zip"', disposition)
        assert match, disposition
        filename = match[1]
        with ZipFile(BytesIO(response.content)) as archive:
            expected = {
                "skills/skills.csv": "skill,df,df_pct\r\nplaywright,1,50.0\r\npython,1,50.0\r\n",
                "requirements/words.csv": "word,df,df_pct,tf,tf_per_doc\r\nсервис,1,50.0,2,2.0\r\n",
                "responsibilities/words.csv": "word,df,df_pct,tf,tf_per_doc\r\n",
                "nice_to_have/words.csv": "word,df,df_pct,tf,tf_per_doc\r\n",
            }
            assert set(archive.namelist()) == {f"{filename}_{name}" for name in expected}
            for name, csv_text in expected.items():
                assert archive.read(f"{filename}_{name}") == BOM_UTF8 + csv_text.encode()

        for endpoint in (path, path + "/preview"):
            assert client.post(endpoint, json={**body, "revision": 1}).status_code == 409
            assert client.post(endpoint, json={**body, "vacancy_keys": ["unknown"]}).status_code == 404
            assert client.post(endpoint, json={**body, "sections": []}).status_code == 422
        assert client.post(path, json={**body, "sections": ["skills"], "prompt_id": None}).status_code == 200
        assert client.post(path + "/preview", json={**body, "prompt_id": None}).status_code == 200

    assert requests == [({1, 3}, 2), ({1, 3}, 2), ({1, 3}, None)]
    assert workspace["revision"] == 2 and workspace["body"]["excluded_vacancies"] == ["3"]
