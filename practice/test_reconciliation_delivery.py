import json
from pathlib import Path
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


def test_streamlit_rejects_invalid_model_date(monkeypatch):
    from streamlit.testing.v1 import AppTest

    client = Mock()
    call = SimpleNamespace(function=SimpleNamespace(
        name="compare_sales",
        arguments=json.dumps({**BASE_ARGS, "second_end": "2011-12-09"}),
    ))
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=[call]))],
    )
    open_db = Mock()
    monkeypatch.setattr("openai.OpenAI", lambda **kwargs: client)
    monkeypatch.setattr("reconciliation_real_sql.open_transactions", open_db)
    path = Path(__file__).with_name("retail_reconciliation_preview.py")
    page = AppTest.from_file(str(path)).run()
    page.text_area[0].set_value("请比较 2011 年 11 月和 12 月各前 8 天的销售额。")
    page.text_input(key="deepseek_key").set_value("offline-test-key")
    next(button for button in page.button if button.label == "分析").click().run()

    assert not page.exception
    assert any("对账参数未通过校验" in item.value for item in page.text)
    assert all(button.label != "确认口径并计算" for button in page.button)
    assert "real_reconciliation" not in page.session_state
    client.chat.completions.create.assert_called_once()
    open_db.assert_not_called()


def test_fastapi_with_real_data(monkeypatch):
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
        query = Mock()
        monkeypatch.setattr("reconciliation_api.compare_sales", query)
        invalid_date = client.post("/reconciliation", json={**BASE_ARGS, "second_end": "2011-12-09"})
        assert invalid_date.status_code == 422
        assert "完整日期范围" in invalid_date.json()["detail"]
        assert client.post("/reconciliation", json={**BASE_ARGS, "country": "France"}).status_code == 422
        query.assert_not_called()
        assert client.get("/docs").status_code == 200
