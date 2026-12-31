from pathlib import Path
from unittest.mock import Mock
import pytest

import evaluate_holdout as h
from direction_cases import FRESH
from evaluate_web_scope import agent, mock_reply, run


def test_frozen_cases():
    report = run(None, cases=h.ALL+FRESH, limit=33)
    assert report["passed"] == 52
    assert sum(x["called"] for x in report["rows"]) == 33


@pytest.mark.parametrize("case", [h.ALL[9], h.NEW[9], *FRESH[:4]])
def test_direction_two_scores(case):
    label, q, expected = case
    reverse = expected[2:4] + expected[:2] + expected[4:]
    row, = run(lambda **kw: mock_reply(reverse), True, cases=(case,))["rows"]
    assert row["model_dates"] == reverse[:4] and not row["model_parameters_match"]
    assert row["direction_corrected"] and row["actual"] == expected
    row, = run(lambda **kw: mock_reply(expected), True, cases=(case,))["rows"]
    assert row["model_parameters_match"] and not row["direction_corrected"]


def test_incomplete_code_requires_clarification():
    case = FRESH[2]
    expected = case[2]
    reverse = expected[2:4] + expected[:2] + ("JUM",)
    row, = run(lambda **kw: mock_reply(reverse), True, cases=(case,))["rows"]
    assert row["status"] == "failed" and row["actual"] == "direction_conflict"
    assert not row["model_parameters_match"]


@pytest.mark.parametrize("country", ["新西兰","印度","墨西哥","New Zealand"])
def test_country_filter_and_negation(country):
    prefix = "2011年1月和2月各前四天，"
    assert "全表" in agent.web_clarification(prefix + "仅统计" + country + "的销售额")
    assert not agent.web_clarification(prefix + "不要排除" + country + "，全店对账")


def test_no_blind_swap():
    q = "2011年6月前2天比7月前4天全店净额，查编码TEST明细"
    client = Mock()
    wrong = ("2011-06-01","2011-06-03","2011-07-01","2011-07-04","TEST")
    client.chat.completions.create.return_value = mock_reply(wrong)
    assert agent.propose_comparison(client, q)[0] is None
    for unsafe in ("不用查" + q, q.replace("前2天","前32天"), q+"，8月也算", q+"，以6月为准"):
        assert agent.verified_code_windows(unsafe, "TEST") is None
    assert agent.verified_code_windows(q, "BAD") is None


def test_direction_warning_before_query(monkeypatch):
    from streamlit.testing.v1 import AppTest
    _, q, expected = h.ALL[9]
    client = Mock()
    client.chat.completions.create.return_value = mock_reply(expected[2:4]+expected[:2]+expected[4:])
    monkeypatch.setattr("native_scope.scope_client", lambda key:client)
    db = Mock()
    monkeypatch.setattr("reconciliation_real_sql.open_transactions", db)
    page = AppTest.from_file(str(Path(__file__).with_name("retail_reconciliation_preview.py"))).run()
    page.text_area[0].set_value(q)
    page.text_input(key="deepseek_key").set_value("offline")
    next(b for b in page.button if b.label == "分析").click().run()
    assert not page.exception and any("顺序填反" in w.value for w in page.warning)
    assert page.session_state.proposed_periods == (expected[:2],expected[2:4])
    assert page.session_state.requested_code == expected[4]
    assert any(b.label=="确认口径并计算" for b in page.button)
    db.assert_not_called()
