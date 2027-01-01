import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from evaluate_reconciliation import BASE_ARGS, FORWARD
from evaluate_reconciliation_model import verify_streamlit_page


@pytest.mark.real_data
def test_streamlit_free_question_with_real_data(monkeypatch):
    client = Mock()
    call = SimpleNamespace(function=SimpleNamespace(
        name="compare_sales",
        arguments=json.dumps({**BASE_ARGS, "detail_code": "AMAZONFEE"}),
    ))
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=[call]))],
    )
    monkeypatch.setattr("native_scope.scope_client", lambda key: client)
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
    monkeypatch.setattr("native_scope.scope_client", lambda key: client)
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


@pytest.mark.real_data
def test_fastapi_with_real_data(monkeypatch):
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


def test_snapshot_reuse_and_refresh(tmp_path, monkeypatch):
    import sqlite3
    import pandas as pd
    import reconciliation_real_sql as sql

    workbook = tmp_path / "sample.xlsx"
    workbook.write_bytes(b"version-one")
    version = sql.workbook_version(workbook)
    snapshot_dir = tmp_path / "snapshots"

    def mock_excel(path, **kwargs):
        amount = 10 if path.read_bytes() == b"version-one" else 20
        return pd.DataFrame({
            "InvoiceNo": ["1001", "C1002"], "StockCode": ["001", "001"],
            "Description": [None, "Test"], "Quantity": [2, -1],
            "UnitPrice": [amount, 1.5], "InvoiceDate": pd.to_datetime(["2011-11-01", "2011-11-02"]),
        })

    reader = Mock(side_effect=mock_excel)
    monkeypatch.setattr(pd, "read_excel", reader)
    with sql.open_transactions(workbook, snapshot_dir) as db:
        assert sql.query_totals(db, "2011-11-01", "2011-11-02")[3] == 20
        with pytest.raises(sqlite3.OperationalError):
            db.execute("UPDATE transactions SET Quantity=0")
    with sql.open_transactions(workbook, snapshot_dir) as db:
        rows = sql.query_product_details(db, "2011-11-01", "2011-11-03", "001")
        assert [(r[0], r[3], r[-1]) for r in rows] == [(2, None, 20), (3, "Test", -1.5)]
    assert reader.call_count == 1
    workbook.write_bytes(b"version-two")
    assert sql.workbook_version(workbook) != version
    with sql.open_transactions(workbook, snapshot_dir) as db:
        assert sql.query_totals(db, "2011-11-01", "2011-11-02")[3] == 40
    assert reader.call_count == 2
    with pytest.raises(ValueError, match="已更新"):
        with sql.open_transactions(workbook, snapshot_dir, expected_version=version):
            pytest.fail("过期的页面缓存键不能读取新版本数据")


def test_api_rechecks_workbook_between_requests(monkeypatch):
    from contextlib import nullcontext
    from fastapi.testclient import TestClient
    import reconciliation_api as api

    version = ["first"]
    monkeypatch.setattr(api, "open_transactions", lambda: nullcontext(version[0]))
    monkeypatch.setattr(api, "compare_sales", lambda db, periods, code: ({"version": db}, []))
    with TestClient(api.app) as client:
        assert client.post("/reconciliation", json=BASE_ARGS).json()["version"] == "first"
        version[0] = "second"
        assert client.post("/reconciliation", json=BASE_ARGS).json()["version"] == "second"
