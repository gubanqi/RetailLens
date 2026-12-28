from base64 import b64encode
from datetime import date, timedelta
from pathlib import Path
import os
import sqlite3

from openai import APIError, OpenAI
import pandas as pd
import streamlit as st

from reconciliation_agent import compare_sales, propose_comparison, year_clarification
from reconciliation_real_sql import open_transactions, query_product_details

DEMO_QUESTION = "2011 年 12 月 1–8 日的净销售额比 11 月同期多还是少？能看到明细吗？"
DATE_RANGES = (("2011-11-01", "2011-11-08"), ("2011-12-01", "2011-12-08"))
GROSS = "成交额"
CANCEL = "取消金额"
NET = "净销售额"
OVERVIEW = "对账总览"
SCOPE = "统计口径"
DETAILS = "交易明细"

hero_path = Path(__file__).with_name("retail_neon_city.webp")
STYLE = """
    <style>
    .stApp {
      --rl-bg: #080d18;
      --rl-panel: #0a1424ef;
      --rl-ink: #f1f7ff;
      --rl-muted: #c0cee0;
      --rl-line: #7490ac6b;
      --rl-accent: #94f8f0;
      --rl-pink: #ffade8;
      background: linear-gradient(90deg, #070e1cef, #071220c2 38%, #0a142a55 72%, #190b2155),
        url("data:image/webp;base64,__CITY__") center right / cover no-repeat fixed var(--rl-bg);
      color: var(--rl-ink); color-scheme: dark;
    }
    .stApp [data-testid="stHeader"] { background: transparent; }
    .stApp [data-testid="stHeader"] button { color: var(--rl-muted); }
    .stMainBlockContainer {
      max-width: 90rem; padding: 3rem clamp(1rem, 4.4vw, 4rem) .9rem;
    }
    .rl-top {
      display: flex; justify-content: space-between; align-items: center; gap: 1rem;
      padding: 0 0 .75rem; border-bottom: 1px solid var(--rl-line);
    }
    .rl-brand { color: var(--rl-ink); font-size: 1.35rem; font-weight: 760; }
    .rl-brand span { color: var(--rl-accent); }
    .rl-source { color: var(--rl-muted); font-size: .825rem; text-align: right; }
    .st-key-workspace [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]) {
      gap: clamp(1.15rem, 4vw, 3.6rem); align-items: center;
    }
    .rl-intro h1 {
      color: var(--rl-ink); margin: 0; padding: 0;
      font: 800 clamp(2.3rem, 4.8vw, 4rem)/1.09 "Microsoft YaHei UI", "PingFang SC", sans-serif;
      letter-spacing: -.055em;
    }
    .rl-intro h1 span { color: var(--rl-pink); }
    .rl-intro p { margin: .8rem 0 .3rem; color: #d5e5f7; line-height: 1.65; }
    .st-key-cockpit {
      background: var(--rl-panel); border: 1px solid var(--rl-line);
      border-top-color: #94f8f07a; border-radius: .85rem;
      backdrop-filter: blur(14px);
      box-shadow: 0 1.4rem 3rem #05081259;
      padding: clamp(.85rem, 2vw, 1.45rem);
      scrollbar-color: #607b9b #13243a;
    }
    .st-key-workspace :is(h2, h3, p, label) { color: var(--rl-ink); }
    .st-key-workspace [data-testid="stCaptionContainer"] :is(div, p, span) {
      color: var(--rl-muted);
    }
    .st-key-workspace [data-testid="stForm"] { border: 0; padding: 0; }
    .stApp [data-baseweb="textarea"], .stApp [data-baseweb="select"] > div {
      background: #0b1729; border-color: var(--rl-line); color: var(--rl-ink);
    }
    .stApp textarea { color: var(--rl-ink); background: transparent; }
    .stApp textarea::placeholder { color: var(--rl-muted); opacity: 1; }
    .stApp button[data-testid^="stBaseButton"] {
      background: #25374e; border-color: var(--rl-line); color: var(--rl-ink);
    }
    .stApp button[data-testid*="primary"] { background: var(--rl-accent); color: #092633; }
    .stApp button p { color: inherit; }
    .stApp button:hover { filter: brightness(1.14); }
    .stApp :is(button, textarea, input):focus-visible {
      outline: 2px solid var(--rl-accent); outline-offset: 2px;
    }
    .stApp [data-testid="stAlert"] > div { background: #263752; }
    .stApp [data-testid="stAlert"] p { color: var(--rl-ink); }
    .st-key-active_view [data-testid="stWidgetLabel"] { display: none; }
    .st-key-active_view [role="radiogroup"] {
      border-bottom: 1px solid var(--rl-line); padding-bottom: .6rem;
    }
    .st-key-active_view label:has(input:checked) p { color: var(--rl-accent); }
    .rl-metric { margin: .1rem 0; display: flex; align-items: baseline; gap: .6rem; flex-wrap: wrap; }
    .rl-metric strong { font-size: clamp(1.8rem, 3.2vw, 2.8rem); color: var(--rl-pink); letter-spacing: -.04em; }
    .rl-metric span { color: var(--rl-muted); font-size: .82rem; }
    .rl-table { width: 100%; max-height: 12rem; overflow: auto; }
    .rl-table table {
      width: 100%; border-collapse: collapse; font-size: .83rem;
      color: var(--rl-ink); font-variant-numeric: tabular-nums;
    }
    .rl-table :is(th, td) {
      border-bottom: 1px solid var(--rl-line); padding: .45rem .5rem;
      white-space: nowrap; text-align: right;
    }
    .rl-table :is(th, td):first-child { text-align: left; padding-left: 0; }
    .rl-table th { position: sticky; top: 0; background: #14243a; color: var(--rl-muted); font-weight: 650; }
    .rl-table-summary tbody tr:last-child td { color: var(--rl-accent); font-weight: 700; }
    @media (min-width: 901px) {
      .st-key-workspace [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]) {
        flex-wrap: nowrap;
      }
      .st-key-workspace [data-testid="stColumn"] { min-width: 0; }
    }
    @media (min-width: 901px) and (min-height: 650px) {
      .st-key-workspace { min-height: calc(100dvh - 8rem); justify-content: center; }
      .st-key-cockpit { max-height: calc(100dvh - 9rem); overflow-y: auto; }
    }
    @media (max-width: 900px) {
      .st-key-workspace [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]) {
        flex-wrap: wrap;
      }
      .st-key-workspace [data-testid="stColumn"] { min-width: 100%; }
    }
    </style>
"""


def money(amount, signed=False):
    sign = "−" if amount < 0 else "+" if signed and amount > 0 else ""
    return f"{sign}£{abs(amount):,.2f}"


@st.cache_data(show_spinner=False)
def load_reconciliation(source_version, periods, requested_code):
    with open_transactions() as db:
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
    clarification = year_clarification(st.session_state.retail_question)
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
            client = OpenAI(api_key=key, base_url="https://api.deepseek.com", timeout=15, max_retries=0)
            periods, code, message = propose_comparison(client, st.session_state.retail_question.strip())
    except APIError:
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


def render_scope(confirmed):
    st.subheader("统计口径" if confirmed else "待确认统计口径")
    first, second = st.session_state.proposed_periods
    st.markdown(
        f"**基期**　{first[0]} 至 {first[1]}（含首尾）  \n"
        f"**对比期**　{second[0]} 至 {second[1]}（含首尾）  \n"
        "**范围**　原始交易的全部商品编码，金额单位为英镑  \n"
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


def render_summary(result):
    previous, current = result["period_totals_gbp"]
    change = result["change_gbp"]
    gross_effect = change["gross"]
    cancel_effect = change["cancellation_impact"]
    net_change = change["net"]

    direction = "减少" if net_change < 0 else "增加" if net_change > 0 else "持平"
    st.subheader(f"对比期净销售额{direction}")
    first, second = result["periods_inclusive"]
    st.caption(f"{first[0]} 至 {first[1]} → {second[0]} 至 {second[1]}（含首尾）")
    st.html(f'<p class="rl-metric"><strong>{money(net_change, signed=True)}</strong><span>净销售额差额</span></p>')
    keys = ("gross", "cancellation", "net")
    summary = pd.DataFrame({
        "指标": (GROSS, CANCEL, NET),
        "基期": [money(previous[key]) for key in keys],
        "对比期": [money(current[key]) for key in keys],
        "差额": [money(value, signed=True) for value in (gross_effect, -cancel_effect, net_change)],
    })
    render_table(summary, summary=True)
    st.markdown(
        f"成交额变动 **{money(gross_effect, signed=True)}**，"
        f"取消金额变动对净额的影响 **{money(cancel_effect, signed=True)}**。"
    )
    st.caption("已核对各编码变化加总与两期总额一致。")
    st.button("查看交易明细", on_click=show_details)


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
st.html(STYLE.replace("__CITY__", hero_data))
st.html(
    '<header class="rl-top"><span class="rl-brand">Retail<span>Lens</span></span>'
    '<span class="rl-source">Online Retail 原始交易 / GBP（英镑）</span></header>'
)

with st.container(key="workspace"):
    intake, cockpit = st.columns([0.83, 1])
    with intake:
        st.html(
            '<div class="rl-intro"><h1>零售销售<br><span>分析与对账</span></h1>'
            '<p>比较两段时期的净销售额，拆解成交与取消金额的变化，再核对交易明细。</p></div>'
        )
        with st.form("reconciliation_question"):
            st.text_area(
                "对账问题",
                key="retail_question",
                height=100,
                placeholder="输入包含两期起止日期的销售对账问题",
            )
            with st.expander("DeepSeek API Key（自由提问需要）"):
                st.text_input("DeepSeek API Key", type="password", key="deepseek_key")
            with st.container(horizontal=True):
                st.form_submit_button("分析", type="primary", on_click=request_scope)
                st.form_submit_button("填入示例", on_click=use_example)
        st.caption("确认日期后才查询。固定示例可以直接试用。")

    with cockpit, st.container(key="cockpit"):
        if st.session_state.get("scope_state") == "extract":
            extract_scope()
        scope_state = st.session_state.get("scope_state")
        if st.session_state.get("confirmed_scope"):
            try:
                if "real_reconciliation" not in st.session_state:
                    with st.spinner("正在读取原始交易并核对差额…"):
                        version = hero_path.with_name("Online Retail.xlsx").stat().st_mtime_ns
                        st.session_state.real_reconciliation = load_reconciliation(
                            version,
                            st.session_state.proposed_periods,
                            st.session_state.get("requested_code"),
                        )
                result, details = st.session_state.real_reconciliation
            except (OSError, ValueError, sqlite3.Error) as error:
                st.error(f"无法完成对账：{error}")
                st.stop()
            if result["status"] != "verified":
                st.warning("至少有一个时期没有明细，无法比较。")
                st.stop()
            view = st.radio("对账视图", [OVERVIEW, SCOPE, DETAILS], horizontal=True, key="active_view")
            if view == SCOPE:
                render_scope(confirmed=True)
            elif view == DETAILS:
                render_details(result, details)
            else:
                render_summary(result)
        elif scope_state == "ready":
            render_scope(confirmed=False)
        else:
            st.subheader("对账工作区")
            if scope_state == "empty":
                st.warning("请输入对账问题，或点击「填入示例」。")
            elif scope_state == "clarify":
                st.text(st.session_state.scope_message)
            else:
                st.info("输入问题并点击「分析」，先核对拟使用的时段和指标。")
