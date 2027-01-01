from base64 import b64encode
from datetime import date, timedelta
from math import fsum
from pathlib import Path
import os
import sqlite3

from native_scope import ScopeRequestError, scope_client
import pandas as pd
import streamlit as st

from reconciliation_agent import compare_sales, propose_comparison, web_clarification
from reconciliation_real_sql import open_transactions, query_product_details, workbook_version
from sales_attribution import attribution
from transaction_review import MIN_SAMPLE, invoice_lines, review_period

DEMO_QUESTION = "2011 年 12 月 1–8 日的净销售额比 11 月同期多还是少？能看到明细吗？"
DATE_RANGES = (("2011-11-01", "2011-11-08"), ("2011-12-01", "2011-12-08"))
GROSS = "成交额"
CANCEL = "取消金额"
NET = "净销售额"
OVERVIEW = "对账总览"
ATTRIBUTION = "差额归因"
REVIEW = "异常复核"
SCOPE = "统计口径"
DETAILS = "交易明细"

hero_path = Path(__file__).with_name("retail_neon_city.webp")
STYLE = hero_path.with_name("retail_neon.css").read_text(encoding="utf-8")


def money(amount, signed=False):
    sign = "−" if amount < 0 else "+" if signed and amount > 0 else ""
    return f"{sign}£{abs(amount):,.2f}"


@st.cache_data(show_spinner=False, max_entries=32)
def load_reconciliation(source_version, periods, requested_code):
    with open_transactions(expected_version=source_version) as db:
        result, _ = compare_sales(db, periods, None)
        details = {}
        codes = [item["code"] for item in result.get("top_code_changes", []) if item["code"]]
        if result["status"] == "verified" and requested_code:
            codes = [requested_code] + [code for code in codes if code != requested_code]
        for code in codes:
            details[code] = []
            for start, end in periods:
                exclusive_end = (date.fromisoformat(end) + timedelta(days=1)).isoformat()
                rows = query_product_details(db, start, exclusive_end, code)
                details[code].append((len(rows), rows[:20]))
    return result, details


def use_example():
    st.session_state.retail_question = DEMO_QUESTION
    st.session_state.pop("scope_state", None)
    st.session_state.pop("confirmed_scope", None)


def request_scope():
    question = st.session_state.retail_question.strip()
    st.session_state.pop("confirmed_scope", None)
    st.session_state.pop("detail_product", None)
    st.session_state.pop("active_view", None)
    st.session_state.pop("real_reconciliation", None)
    st.session_state.pop("proposed_periods", None)
    st.session_state.pop("requested_code", None)
    st.session_state.pop("scope_message", None)
    compact_question = "".join(question.split()).rstrip("？?")
    compact_example = "".join(DEMO_QUESTION.split()).rstrip("？?")
    if not question:
        st.session_state.scope_state = "empty"
    elif compact_question == compact_example:
        st.session_state.proposed_periods = DATE_RANGES
        st.session_state.scope_state = "ready"
    else:
        st.session_state.scope_state = "extract"


def extract_scope():
    clarification = web_clarification(st.session_state.retail_question)
    if clarification:
        st.session_state.scope_message = clarification
        st.session_state.scope_state = "clarify"
        return
    key = (st.session_state.get("deepseek_key") or os.getenv("DEEPSEEK_API_KEY", "")).strip()
    if not key:
        st.session_state.scope_message = "自由提问需要 DeepSeek API Key。填好后重新点击「分析」。"
        st.session_state.scope_state = "clarify"
        return
    try:
        with st.spinner("正在提取两期日期…"):
            client = scope_client(key)
            periods, code, message = propose_comparison(client, st.session_state.retail_question.strip())
    except ScopeRequestError:
        periods, code, message = None, None, "DeepSeek 请求失败。请检查凭证、网络或额度后重试。"
    except ValueError:
        periods, code, message = None, None, (
            "模型返回的对账参数未通过校验。请核对两期的年份、起止日期、比较方向和明细编码后重试。"
        )
    st.session_state.proposed_periods = periods
    st.session_state.requested_code = code
    st.session_state.scope_message = message
    st.session_state.scope_state = "ready" if periods else "clarify"


def confirm_scope():
    st.session_state.confirmed_scope = True
    st.session_state.active_view = OVERVIEW


def show_details():
    st.session_state.active_view = DETAILS


def show_attribution():
    st.session_state.active_view = ATTRIBUTION


def render_scope(confirmed):
    st.subheader("统计口径" if confirmed else "待确认统计口径")
    if st.session_state.get("scope_message"):
        st.warning(st.session_state.scope_message)
    first, second = st.session_state.proposed_periods
    st.markdown(
        f"**基期**　{first[0]} 至 {first[1]}（含首尾）  \n"
        f"**对比期**　{second[0]} 至 {second[1]}（含首尾）  \n"
        "**范围**　全部国家和地区、全部商品。编码仅用于明细，金额单位为英镑  \n"
        "**指标**　成交额、取消金额、净销售额"
    )
    if st.session_state.get("requested_code"):
        st.text(f"追查明细编码  {st.session_state.requested_code}")
    if date.fromisoformat(first[1]) - date.fromisoformat(first[0]) != (
        date.fromisoformat(second[1]) - date.fromisoformat(second[0])
    ):
        st.caption("两个区间的天数不同，页面比较各期合计金额。")
    st.caption("本例用取消金额分析退款影响。取消记录本身无法确认退款到账。")
    if not confirmed:
        st.button("确认口径并计算", type="primary", on_click=confirm_scope)


def render_table(frame, *, summary=False):
    css_class = "rl-table rl-table-summary" if summary else "rl-table"
    table = frame.to_html(index=False, border=0, escape=True)
    st.html(f'<div class="{css_class}">{table}</div>')


def render_waterfall(start, gross, cancellation, end):
    """Draw cumulative signed changes on one scale, including negative balances."""
    subtotal = start + gross
    low, high = min(0, start, subtotal, end), max(0, start, subtotal, end)
    span = high - low or 1

    def pos(value):
        return f"{(value - low) * 100 / span:.5f}%"

    rows = [
        ("基期净额", 0, start, start, "#99b7e8"),
        ("成交额变动", start, subtotal, gross, None),
        ("取消影响", subtotal, end, cancellation, None),
        ("对比期净额", 0, end, end, "#dbedff"),
    ]
    parts = [f'<div class="rl-flow" style="--zero:{pos(0)}">']
    for label, a, b, amount, tone in rows:
        color = tone or ("var(--pink)" if amount < 0 else "var(--cyan)")
        width = abs(b - a) * 100 / span
        parts.append(
            f'<div class="rl-step" style="--tone:{color};--start:{pos(min(a,b))};'
            f'--size:{width:.5f}%;--end:{pos(b)}"><span>{label}</span>'
            f'<span class="rl-track"><i></i></span><b>{money(amount, signed=tone is None)}</b></div>'
        )
    st.html("".join(parts) + "</div>")


def render_summary(result):
    previous, current = result["period_totals_gbp"]
    change = result["change_gbp"]
    gross_effect = change["gross"]
    cancel_effect = change["cancellation_impact"]
    net_change = change["net"]

    direction = "减少" if net_change < 0 else "增加" if net_change > 0 else "持平"
    chart, totals = st.columns([1, 1.12], gap="large")
    chart.subheader(f"净销售额{direction}")
    first, second = result["periods_inclusive"]
    with chart:
        st.html(
            f'<div class="rl-dates"><span>基期　{first[0]} 至 {first[1]}</span>'
            f'<span>对比期　{second[0]} 至 {second[1]}</span></div>'
        )
        st.html(f'<div class="rl-metric">{money(net_change, signed=True)}</div>')
        render_waterfall(previous["net"], gross_effect, cancel_effect, current["net"])
    totals.subheader("两期金额对照")
    keys = ("gross", "cancellation", "net")
    summary = pd.DataFrame({
        "指标": (GROSS, CANCEL, NET),
        "基期": [money(previous[key]) for key in keys],
        "对比期": [money(current[key]) for key in keys],
        "差额": [money(value, signed=True) for value in (gross_effect, -cancel_effect, net_change)],
    })
    with totals:
        render_table(summary, summary=True)
        st.markdown(
            f"成交额变动 **{money(gross_effect, signed=True)}**，"
            f"取消金额变动对净额的影响 **{money(cancel_effect, signed=True)}**。"
        )
        st.caption("已核对各编码变化加总与两期总额一致。")
        with st.container(horizontal=True):
            st.button("查看差额归因", on_click=show_attribution, type="primary")
            st.button("查看交易明细", on_click=show_details)


@st.cache_data(show_spinner=False, max_entries=12)
def load_attribution(version, result):
    with open_transactions(expected_version=version) as db:
        return attribution(db, result)


def render_contributors(rows, label):
    increases = [r for r in rows if round(r[3], 2) > 0][:5]
    decreases = [r for r in rows if round(r[3], 2) < 0][:5]
    selected = increases + decreases
    other = [r for r in rows if r not in selected]
    st.subheader(f"按{label}拆解")
    if not selected:
        st.caption("没有达到一便士的单项变化。")
    else:
        for group, title in ((increases, "最大增项"), (decreases, "最大减项")):
            if group:
                key, _, _, value = group[0]
                st.text(f"{title}　{key or '未标注'}　{money(value, signed=True)}")
    if other:
        selected.append((f"其余 {len(other)} 项", *(fsum(r[i] for r in other) for i in (1, 2, 3))))
    selected.append(("全部合计", *(fsum(r[i] for r in rows) for i in (1, 2, 3))))
    frame = pd.DataFrame([
        [name or "未标注", *(money(round(v, 2), signed=True) for v in values)]
        for name, *values in selected
    ], columns=[label, "成交额变动", "取消影响", "净额贡献"])
    render_table(frame, summary=True)


def render_attribution(version, result):
    try:
        data = load_attribution(version, result)
    except (OSError, ValueError, sqlite3.Error) as error:
        st.error(f"无法核对归因数据：{error}")
        return
    first, second = result["periods_inclusive"]
    change = result["change_gbp"]
    st.subheader(f"净销售额变动　{money(change['net'], signed=True)}")
    st.caption(f"基期 {first[0]} 至 {first[1]}　｜　对比期 {second[0]} 至 {second[1]}，均含首尾。比较期间合计，未按天折算。")
    orders = data["orders"]
    if orders:
        n0, n1 = orders["counts"]
        a0, a1 = orders["averages"]
        st.write(f"成交订单从 **{n0:,}** 单变为 **{n1:,}** 单，平均每单成交额从 "
                 f"**{money(a0)}** 变为 **{money(a1)}**。两项合计使成交额变动 "
                 f"**{money(change['gross'], signed=True)}**。")
        cols = st.columns(3)
        for col, label, amount in zip(cols, ("订单量影响", "平均每单金额影响", "取消金额影响"),
                                      (orders["volume"], orders["ticket"], change["cancellation_impact"])):
            col.metric(label, money(round(amount, 2), signed=True))
    else:
        st.info("有一期没有成交订单或缺少成交发票号，无法可靠拆分订单量与平均每单金额。")
    st.caption("下面两张表分别解释同一笔净额变化，不能相加。各列出最多 5 项增幅和 5 项降幅，其余合并。")
    codes, countries = st.columns(2, gap="large")
    with codes:
        render_contributors(data["codes"], "交易编码")
    with countries:
        render_contributors(data["countries"], "国家或地区")
    with st.expander("计算方法与限制"):
        st.write("成交订单按有正成交额的发票号去重。订单量影响 = 单量差 × 两期平均每单金额的均值。"
                 "平均每单金额影响 = 每单金额差 × 两期单量的均值。两项各分摊一半交互影响。")
        st.write("取消影响 = 基期取消金额 − 对比期取消金额。取消记录不能证明退款已到账。"
                 "编码包含费用等非商品项，国家或地区沿用原表 Country 字段。"
                 "使用未舍入金额核对，显示到便士可能有尾差。贡献分解不能证明业务因果关系。")
    st.button("查看交易明细", on_click=show_details)


@st.cache_data(show_spinner=False, max_entries=12)
def load_review(version, period, expected):
    with open_transactions(expected_version=version) as db:
        # Keep the duplicate sort local to this connection even without a writable temp directory.
        db.execute("PRAGMA temp_store=MEMORY")
        return review_period(db, period, expected)


def render_review(version, result):
    periods = result["periods_inclusive"]
    labels = [f"{name}　{start} 至 {end}" for name, (start, end)
              in zip(("基期", "对比期"), periods)]
    period_index = labels.index(st.selectbox("复核时段", labels, index=1))
    period = periods[period_index]
    report = load_review(version, period, result["period_totals_gbp"][period_index])
    categories = {"大额成交": "gross", "大额取消": "cancellation", "疑似重复": "copies"}
    for col, (title, field) in zip(st.columns(3), categories.items()):
        item = report[field]
        if field == "copies":
            col.metric(title, f"{len(item)} 组")
        else:
            col.metric(title, "样本不足" if item["limit"] is None else f"{len(item['hits'])} 张")
    st.caption("仅列出需人工复核的线索。类别可能重叠，原始记录和对账金额保持不变。")
    if report["missing"]:
        st.warning(f"有 {report['missing']} 行缺少发票号，已保留在对账中，未参与筛查。")
    category = st.segmented_control("查看线索", list(categories), default="大额成交",
                                    required=True, label_visibility="collapsed")
    key = categories[category]
    duplicates = key == "copies"
    if duplicates:
        st.caption("同一发票的编码、时间、描述、数量、单价、国家或地区均相同才归为一组。"
                   "不比较客户编号，缺少编码的行不分组。分行录入也可能产生相同记录。")
        hits = report[key]
        rows = [[n, inv, code, stamp, qty, price, country, count]
                for n, (inv, code, stamp, qty, price, country, count, _) in enumerate(hits, 1)]
        columns = ["组号", "发票号", "编码", "时间", "数量", "单价（GBP）", "国家或地区", "出现次数"]
    else:
        sample, limit, hits = (report[key][k] for k in ("sample", "limit", "hits"))
        if limit is None:
            st.info(f"本期只有 {sample} 张有效发票，少于 {MIN_SAMPLE} 张，暂不判断金额异常。")
            return
        st.caption(f"本期共 {sample} 张{category[2:]}发票，按票汇总，金额严格高于 {money(limit)} 时列入。"
                   "成交与取消分开计算，取消按绝对金额显示。")
        with st.expander("阈值如何计算？"):
            st.write("将本期同类发票按金额排序，取第 25 和第 75 百分位数。"
                     "上限为第 75 百分位数加上两者差值的 3 倍，取到便士。"
                     "这是演示筛查规则，不代表交易有误。各期上限不同，命中数量不能直接衡量风险变化。")
        rows = [[inv, money(amount), money(amount - limit), n] for inv, amount, n in hits]
        columns = ["发票号", "金额", "超出阈值", "明细行数"]
    if not hits:
        st.info("本期没有符合此条件的记录。")
        return
    render_table(pd.DataFrame(rows, columns=columns))
    options = [f"第 {i} 组　{row[0]} · {row[1]}" if duplicates else f"{row[0]}　{money(row[1])}"
               for i, row in enumerate(hits, 1)]
    chosen = hits[options.index(st.selectbox("选择记录，核对 Excel 原始行", options))]
    with open_transactions(expected_version=version) as db:
        lines = invoice_lines(db, period, chosen[0])
    if duplicates:
        ids = set(chosen[-1])
        lines = [line for line in lines if line[0] in ids]
    render_table(pd.DataFrame(lines, columns=[
        "Excel 行号", "编码", "描述", "时间", "国家或地区", "数量", "单价（GBP）", "净额（GBP）"
    ]))


def render_details(result, details):
    st.subheader("按编码追溯差额")
    render_table(pd.DataFrame([
        {"编码": item["code"] or "无编码", "净额差": money(item["net_change_gbp"], signed=True)}
        for item in result["top_code_changes"]
    ]))
    if not details:
        return
    code = st.selectbox("查看编码明细", list(details), key="detail_product")
    for (start, end), (count, rows) in zip(result["periods_inclusive"], details[code]):
        st.caption(f"{start} 至 {end}（含首尾）｜展示 {len(rows)}/{count} 条")
        if rows:
            frame = pd.DataFrame(rows, columns=[
                "Excel 行号", "发票号", "交易时间", "原表描述", "数量", "单价（GBP）", "净额（GBP）",
            ])
            frame["净额（GBP）"] = frame["净额（GBP）"].map(money)
            render_table(frame)


st.set_page_config(page_title="RetailLens | 零售对账", layout="wide")
hero_data = b64encode(hero_path.read_bytes()).decode("ascii")
st.html("<style>" + STYLE.replace("__CITY__", hero_data) + "</style>")
with st.container(key="mast", horizontal=True, vertical_alignment="center"):
    st.html('<div class="rl-brand"><i></i>Retail<span>Lens</span></div>', width="stretch")
    st.html('<div class="rl-source">Online Retail 原始交易　/　GBP 英镑</div>', width="content")
    with st.popover("设置", icon=":material/tune:"):
        st.text_input("DeepSeek API Key", type="password", key="deepseek_key")
        st.caption("自由提问会将问题发送给 DeepSeek，可能产生费用。固定示例仅在本地计算。")


def render_form():
    with st.form("reconciliation_question"):
        st.text_area(
            "对账问题",
            key="retail_question",
            height=116,
            placeholder="输入包含两期起止日期的销售对账问题",
        )
        with st.container(horizontal=True):
            st.form_submit_button("分析", type="primary", icon=":material/query_stats:", on_click=request_scope)
            st.form_submit_button("填入示例", icon=":material/edit_note:", on_click=use_example)
    st.caption("示例无需密钥。自由提问请先在设置中填写密钥。")


if st.session_state.get("confirmed_scope"):
    with st.expander("修改对账问题"):
        render_form()
    with st.container(key="report"):
        try:
            version = workbook_version()
            if ("real_reconciliation" not in st.session_state
                    or st.session_state.get("workbook_version") != version):
                with st.spinner("正在读取原始交易并核对差额…"):
                    st.session_state.real_reconciliation = load_reconciliation(
                        version,
                        st.session_state.proposed_periods,
                        st.session_state.get("requested_code"),
                    )
                    st.session_state.workbook_version = version
            result, details = st.session_state.real_reconciliation
        except (OSError, ValueError, sqlite3.Error) as error:
            st.error(f"无法完成对账：{error}")
            st.stop()
        if result["status"] != "verified":
            st.warning("至少有一个时期没有明细，无法比较。")
            st.stop()
        view = st.segmented_control(
            "对账视图", [OVERVIEW, ATTRIBUTION, REVIEW, SCOPE, DETAILS], required=True,
            key="active_view", label_visibility="collapsed",
        )
        if view == REVIEW:
            try:
                render_review(version, result)
            except (OSError, ValueError, sqlite3.Error) as error:
                st.error(f"无法复核交易：{error}")
        elif view == ATTRIBUTION:
            render_attribution(version, result)
        elif view == SCOPE:
            render_scope(confirmed=True)
        elif view == DETAILS:
            render_details(result, details)
        else:
            render_summary(result)

else:
    with st.container(key="workspace"):
        intake, cockpit = st.columns([0.9, 1])
        with intake:
            st.html(
                '<div class="rl-intro"><h1>零售销售<br><span>分析与对账</span></h1>'
                '<p>比较两期净销售额，找出差额来源，追溯到每笔交易。</p></div>'
            )
            render_form()
        if st.session_state.get("scope_state"):
            with cockpit, st.container(key="cockpit"):
                if st.session_state.scope_state == "extract":
                    extract_scope()
                if st.session_state.scope_state == "ready":
                    render_scope(confirmed=False)
                elif st.session_state.scope_state == "empty":
                    st.warning("请输入对账问题，或点击「填入示例」。")
                elif st.session_state.scope_state == "clarify":
                    st.text(st.session_state.scope_message)
