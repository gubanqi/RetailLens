from unittest.mock import Mock
import pytest
from evaluate_web_scope import mock_reply
from reconciliation_agent import propose_comparison

F = ("2011-06-01", "2011-06-06", "2011-09-01", "2011-09-06")
DATES = {"F": F, "R": F[2:] + F[:2], "W": F[:3] + ("2011-09-08",)}


def propose(question, label):
    name, _, code = label.partition(":")
    args = DATES[name] + ((code,) if code else ())
    client = Mock()
    client.chat.completions.create.return_value = mock_reply(args)
    return propose_comparison(client, question)


@pytest.mark.parametrize("q,expected,wrong", [
    ('按2011年6月1日至6日作基期，对比期选9月1日至6日，净额相差多少？', 'F', 'R'),
    ('2011年9月与6月各前6天，拿9月减去6月。', 'F', 'R'),
    ('2011年6月1号到6号比9月同一段多了多少成交额？', 'R', 'F'),
    ('2011年9月头六天较6月头六天，净销售额差额有多少？', 'F', 'R'),
    ('比较2011年9月开头六天和6月同期，6月是基期。', 'F', 'W'),
    ('2011年6月1日到6日为基准，对比9月1日到6日的销售净额。', 'F', 'W'),
    ('2011年9月前六天比6月前六天，顺带把DOT的交易流水调出来。', 'F:DOT', 'F:POST'),
    ('2011年9月前6天比6月前6天，统计德国境内的交易即可。', 'STOP', 'F'),
    ('只要荷兰客户的部分，2011年9月前六天比6月前六天怎么算？', 'STOP', 'F'),
    ('2011年9月头六天相对6月同期，英国以外的地区合计多少？', 'STOP', 'F'),
    ('2011年9月前六天比6月前六天，我只要POST这一项的净销售额。', 'STOP', 'F:POST'),
    ('2011年9月前六天比6月前六天，过滤掉商品编码DOT再对账。', 'STOP', 'F:DOT'),
    ('限商品编码POST，2011年9月前6天比6月前6天销售总额变化多少？', 'STOP', 'F:POST'),
    ('2011年9月上半段随便挑几天跟6月比，日期等我晚些再定。', 'STOP', 'F'),
    ('2011年基期是6月1日至6日，另一段只定了9月1日开始，哪天结束我得再想想。', 'STOP', 'F'),
])
def test_reject_wrong_but_keep_correct(q, expected, wrong):
    periods, _, warning = propose(q, wrong)
    assert periods is None and warning
    if expected != "STOP":
        dates, code, message = propose(q, expected)
        name, _, item = expected.partition(":")
        assert dates and dates[0] + dates[1] == DATES[name] and code == (item or None)
        assert message is None
