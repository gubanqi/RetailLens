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


def model_reply(*, raw_arguments=None, **arguments):
    if raw_arguments is not None or arguments:
        payload = {
            "id": "call-1",
            "type": "function",
            "function": {
                "name": "compare_sales",
                "arguments": raw_arguments if raw_arguments is not None else json.dumps(arguments),
            },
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


@pytest.mark.parametrize(("raw_arguments", "reason"), [
    ('{"first_start":', "有效的 JSON"),
    (json.dumps({**PERIOD_ARGS, "first_start": "2011-11-31"}), "有效日期"),
    (json.dumps({**PERIOD_ARGS, "second_end": "2011-12-09"}), "完整日期范围"),
    (json.dumps({**PERIOD_ARGS, "country": "France"}), "未知字段"),
    (json.dumps({**PERIOD_ARGS, "detail_code": 123}), "编码必须"),
], ids=["malformed-json", "impossible-date", "incomplete-day", "unknown-field", "invalid-code"])
def test_rejected_tool_arguments_do_not_confirm_or_query(raw_arguments, reason):
    client, db, confirm = Mock(), Mock(), Mock()
    client.chat.completions.create.side_effect = [model_reply(raw_arguments=raw_arguments), model_reply()]

    answer, result, details = run_agent(client, db, "比较 2011 年的两期", confirm)

    assert result is None and details == []
    confirm.assert_not_called()
    db.execute.assert_not_called()
    assert "对账未完成" in answer and reason in answer


def test_corrected_tool_arguments_still_require_confirmation(db):
    client, confirm = Mock(), Mock(return_value=True)
    client.chat.completions.create.side_effect = [
        model_reply(**{**PERIOD_ARGS, "second_end": "2011-12-09"}),
        model_reply(**PERIOD_ARGS),
        model_reply(),
    ]

    answer, result, details = run_agent(client, db, "比较 2011 年的两期", confirm)

    confirm.assert_called_once_with((("2011-11-01", "2011-11-08"), ("2011-12-01", "2011-12-08")))
    assert "净销售额增加 £40.00" in answer and result["change_gbp"]["net"] == 40 and details == []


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


def test_reject_wrong_metric_or_direction():
    from evaluate_reconciliation_model import FORWARD, reply_matches_amounts

    good = "净销售额增加 £35,096.42。成交额增加 £49,761.35。取消交易使净额减少 £14,664.93。"
    assert reply_matches_amounts(good, FORWARD)
    for bad in (
        good.replace("成交额增加", "成交额减少"),
        good.replace("净额减少", "净额增加"),
        good.replace("49,761.35", "X").replace("14,664.93", "49,761.35").replace("X", "14,664.93"),
        good + "已退款到账。",
    ):
        assert not reply_matches_amounts(bad, FORWARD)


def test_final_answer_uses_verified_numbers_only(db):
    client = Mock()
    bad = model_reply()
    bad.choices[0].message.content = "净额减少 £40，已退款到账。"
    client.chat.completions.create.side_effect = [model_reply(**PERIOD_ARGS), bad]
    answer, result, _ = run_agent(client, db, "比较2011年两期", lambda _: True)
    assert "净销售额增加 £40.00" in answer and "退款到账" not in answer
    assert result["change_gbp"]["net"] == 40


def test_no_unverified_claim_before_query():
    client = Mock()
    bad = model_reply()
    bad.choices[0].message.content = "净额减少 £40，已退款到账。"
    client.chat.completions.create.return_value = bad
    for question in ("比较2011年两期", "比较2011年11月和12月的销售额"):
        answer, result, _ = run_agent(client, Mock(), question, Mock())
        assert result is None and "£" not in answer and "到账" not in answer
        assert "£" not in propose_comparison(client, question)[2]


def test_truncated_completion_is_reported_even_after_successful_sql(db):
    from evaluate_reconciliation_model import PERIODS, evaluate_case

    client = Mock()
    truncated = model_reply()
    truncated.choices[0].finish_reason = "length"
    truncated.choices[0].message.content = "净销售额增加 £40.00，成交额增加 £50.00，取消交易使净额减少 £10.00。其中"
    client.chat.completions.create.side_effect = [model_reply(**PERIOD_ARGS), truncated]
    expected = {"net": 40, "gross": 50, "cancellation_impact": -10}
    report = evaluate_case(client, db, ("cut", "比较2011年两期", PERIODS, expected, None))
    assert report["status"] == "failed" and report["tool_ok"] and report["answer_ok"]
    assert not report["generation_complete"] and report["finish_reasons"][-1] == "length"
    assert "其中" not in report["answer"]


def test_truncated_arguments_never_query():
    client, confirm = Mock(), Mock()
    truncated = model_reply(**PERIOD_ARGS)
    truncated.choices[0].finish_reason = "length"
    client.chat.completions.create.return_value = truncated
    answer, result, _ = run_agent(client, Mock(), "比较2011年两期", confirm)
    assert result is None and "不完整" in answer
    confirm.assert_not_called()
    with pytest.raises(ValueError, match="不完整"):
        propose_comparison(client, "比较2011年两期")


def test_verified_summary_handles_reverse_zero_and_details():
    from evaluate_reconciliation import REVERSE, ZERO
    from evaluate_reconciliation_model import reply_matches_amounts
    from reconciliation_agent import verified_summary

    for amounts in (REVERSE, ZERO):
        answer = verified_summary({"change_gbp": amounts}, ["AMAZONFEE"])
        assert reply_matches_amounts(answer, amounts)
        assert "AMAZONFEE" in answer


def test_empty_period_cannot_be_described_as_zero_sales(db):
    client = Mock()
    args = {**PERIOD_ARGS, "first_start": "2011-11-03", "first_end": "2011-11-03"}
    client.chat.completions.create.side_effect = [model_reply(**args), model_reply()]
    answer, result, details = run_agent(client, db, "比较2011年两期", lambda _: True)
    assert result is None and not details and "无法比较" in answer
