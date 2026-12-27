from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from reconciliation_agent import compare_sales, parse_comparison, propose_comparison, run_agent


PERIOD_ARGS = {
    "first_start": "2011-11-01",
    "first_end": "2011-11-08",
    "second_start": "2011-12-01",
    "second_end": "2011-12-08",
}


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("""
            CREATE TABLE transactions (
                source_row INTEGER, StockCode TEXT, InvoiceNo TEXT,
                InvoiceDate TEXT, Description TEXT,
                Quantity INTEGER, UnitPrice REAL, is_cancelled INTEGER
            )
        """)
        connection.executemany(
            "INSERT INTO transactions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (2, "A", "1001", "2011-10-31 12:00:00", "Item A", 1, 900, 0),
                (3, "A", "1002", "2011-11-01 00:00:00", "Item A", 1, 100, 0),
                (4, "A", "C1003", "2011-11-08 23:59:59", "Item A", -1, 10, 1),
                (5, "A", "1004", "2011-12-01 00:00:00", "Item A", 1, 150, 0),
                (6, "A", "C1005", "2011-12-08 23:59:59", "Item A", -1, 20, 1),
                (7, "A", "1006", "2011-12-09 00:00:00", "Item A", 1, 900, 0),
            ],
        )
        yield connection


def model_reply(**arguments):
    if arguments:
        payload = {
            "id": "call-1",
            "type": "function",
            "function": {"name": "compare_sales", "arguments": json.dumps(arguments)},
        }
        call = SimpleNamespace(
            id=payload["id"], function=SimpleNamespace(**payload["function"]),
            model_dump=lambda **kwargs: payload,
        )
        message = SimpleNamespace(content=None, tool_calls=[call])
    else:
        message = SimpleNamespace(content="对账完成", tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def test_date_boundaries_and_details(db):
    periods, code = parse_comparison(json.dumps({**PERIOD_ARGS, "detail_code": "A"}))
    result, details = compare_sales(db, periods, code)
    assert result["change_gbp"] == {"gross": 50, "cancellation_impact": -10, "net": 40}
    assert result["periods_inclusive"] == periods
    assert result["local_detail_count"] == 4
    assert [[row[0] for row in rows] for _, _, rows in details] == [[3, 4], [5, 6]]


def test_accepts_same_day_range():
    periods, _ = parse_comparison(json.dumps({**PERIOD_ARGS, "first_end": "2011-11-01"}))
    assert periods[0] == ("2011-11-01", "2011-11-01")


def test_rejects_incomplete_final_day():
    with pytest.raises(ValueError, match="完整日期范围"):
        parse_comparison(json.dumps({**PERIOD_ARGS, "second_end": "2011-12-09"}))


def test_cancelled_confirmation_does_not_query():
    client, confirm = Mock(), Mock(return_value=False)
    client.chat.completions.create.return_value = model_reply(**PERIOD_ARGS)
    db = Mock()
    _, result, details = run_agent(client, db, "比较 2011 年的两期", confirm)
    assert result is None and details == []
    confirm.assert_called_once()
    db.execute.assert_not_called()


def test_followup_cannot_change_confirmed_dates(db):
    client, confirm = Mock(), Mock(return_value=True)
    client.chat.completions.create.side_effect = [
        model_reply(**PERIOD_ARGS),
        model_reply(**{**PERIOD_ARGS, "second_start": "2011-11-30"}),
        model_reply(),
    ]
    _, result, _ = run_agent(client, db, "比较 2011 年的两期", confirm)
    assert result["change_gbp"]["net"] == 40
    confirm.assert_called_once()
    messages = client.chat.completions.create.call_args.kwargs["messages"]
    assert json.loads(messages[-1]["content"])["status"] == "error"


def test_missing_year_asks_before_calling_model():
    client, db, confirm = Mock(), Mock(), Mock()
    question = "比较 11 月 1 到 8 日和 12 月 1 到 8 日的净销售额。"
    answer, result, details = run_agent(client, db, question, confirm)
    assert "年份" in answer and result is None and details == []
    assert propose_comparison(client, question) == (None, None, answer)
    client.chat.completions.create.assert_not_called()
    db.execute.assert_not_called()
    confirm.assert_not_called()
