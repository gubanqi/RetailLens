from unittest.mock import Mock

import pytest

from evaluate_web_scope import mock_reply
from reconciliation_agent import propose_comparison, run_agent, web_clarification


QUESTION = "2011年12月前五天比11月前五天净销售额变化多少？"
FIVE = ("2011-11-01", "2011-11-05", "2011-12-01", "2011-12-05")
EIGHT = ("2011-11-01", "2011-11-08", "2011-12-01", "2011-12-08")


def proposal(question, args):
    client = Mock()
    client.chat.completions.create.return_value = mock_reply(args)
    return propose_comparison(client, question)


@pytest.mark.parametrize("suffix,args", [
    ("", EIGHT), ("另查编码DOT的明细", EIGHT + ("DOT",)),
    ("另查编码DOT的明细", EIGHT + ("AMAZONFEE",)),
    ("另查编码DOT的明细", FIVE + ("AMAZONFEE",)),
    ("另查编码DOT的明细", FIVE), ("明细查编码DOT。", FIVE + ("DO",)),
    ("不用查编码DOT的明细", FIVE + ("DOT",)),
])
def test_wrong_window_or_detail_never_reaches_confirmation(suffix, args):
    dates, code, warning = proposal(QUESTION + suffix, args)
    assert dates is None and code is None and warning


def test_valid_dates_and_unequal_lengths():
    assert proposal(QUESTION, FIVE) == ((FIVE[:2], FIVE[2:]), None, None)
    args = FIVE[:3] + ("2011-12-03", "DOT")
    q = "2011年12月前3天比11月前五天全店销售，另查商品编码DOT的明细"
    assert proposal(q, args) == ((args[:2], args[2:4]), "DOT", None)
    assert proposal(q, FIVE + ("DOT",))[0] is None


@pytest.mark.parametrize("scope", [
    "只考虑英国", "按英国订单计算", "英国市场", "只看商品编码DOT的净额",
    "仅看 SKU DOT 的净销售额", "只统计英国", "按英国的交易汇总",
])
def test_restrictions_stop_before_model(scope):
    client = Mock()
    client.chat.completions.create.return_value = mock_reply(FIVE)
    dates, code, warning = propose_comparison(client, QUESTION + scope)
    assert dates is None and code is None and "全表" in warning
    client.chat.completions.create.assert_not_called()


@pytest.mark.parametrize("scope", ["不排除英国", "不要只考虑英国", "全店对账，另查编码DOT明细",
                                   "只看编码DOT的明细", "不是只看商品编码DOT的净额"])
def test_whole_store_stays_available(scope):
    assert web_clarification(QUESTION + scope) is None


def test_cli_guards_before_confirmation():
    client, db, confirm = Mock(), Mock(), Mock()
    assert "全表" in run_agent(client, db, QUESTION + "只考虑英国", confirm)[0]
    client.chat.completions.create.assert_not_called()
    call = Mock(id="example")
    call.function = mock_reply(EIGHT).choices[0].message.tool_calls[0].function
    reply = mock_reply(EIGHT)
    reply.choices[0].message.tool_calls = [call]
    client.chat.completions.create.return_value = reply
    assert "日期与原句不符" in run_agent(client, db, QUESTION, confirm)[0]
    confirm.assert_not_called()
    assert not db.mock_calls


def test_page_stops_invalid_window_before_query(monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest

    client, db = Mock(), Mock()
    monkeypatch.setattr("native_scope.scope_client", lambda key: client)
    monkeypatch.setattr("reconciliation_real_sql.open_transactions", db)
    page = AppTest.from_file(str(Path(__file__).with_name("retail_reconciliation_preview.py"))).run()
    for dates in (EIGHT, FIVE):
        client.chat.completions.create.return_value = mock_reply(dates)
        page.text_area[0].set_value(QUESTION)
        page.text_input(key="deepseek_key").set_value("offline")
        next(b for b in page.button if b.label == "分析").click().run()
        assert not page.exception
        assert any(b.label == "确认口径并计算" for b in page.button) == (dates == FIVE)
        if dates == FIVE:
            assert any("全部国家和地区" in m.value for m in page.markdown)
        else:
            assert any("日期与原句不符" in t.value for t in page.text)
    db.assert_not_called()
