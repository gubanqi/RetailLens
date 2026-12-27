import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from evaluate_reconciliation import BASE_ARGS, FORWARD
from evaluate_reconciliation_model import verify_streamlit_page


def test_streamlit_free_question_with_real_data(monkeypatch):
    client = Mock()
    call = SimpleNamespace(function=SimpleNamespace(
        name="compare_sales",
        arguments=json.dumps({**BASE_ARGS, "detail_code": "AMAZONFEE"}),
    ))
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=[call]))],
    )
    monkeypatch.setattr("openai.OpenAI", lambda **kwargs: client)
    result = verify_streamlit_page("offline-test-key")
    assert result["status"] == "passed", result
    client.chat.completions.create.assert_called_once()


def test_fastapi_with_real_data():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from reconciliation_api import app

    with TestClient(app) as client:
        response = client.post("/reconciliation", json={**BASE_ARGS, "detail_code": "AMAZONFEE"})
        assert response.status_code == 200
        result = response.json()
        assert result["change_gbp"] == FORWARD
        assert [period["total_rows"] for period in result["details"]] == [2, 2]
        assert result["details"][1]["rows"][0]["invoice_no"] == "C580604"
        assert client.post("/reconciliation", json={**BASE_ARGS, "second_end": "2011-12-09"}).status_code == 422
        assert client.post("/reconciliation", json={**BASE_ARGS, "country": "France"}).status_code == 422
        assert client.get("/docs").status_code == 200
