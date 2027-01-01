# RetailLens · 零售销售对账

[![Windows · Python 3.12](https://github.com/gubanqi/RetailLens/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/gubanqi/RetailLens/actions/workflows/tests.yml) · [测试说明](TESTING.md) · [24 道模拟题逐题结果](docs/evaluation.md) · 8 个正常提案放行，16 个异常拦截

2011 年 12 月前八天比 11 月同期多卖了多少？输入两个期间，核对基期和对比期后，系统用 SQLite 计算净额变化。可以继续查看商品与国家贡献、异常发票和 Excel 原始行。示例和固定参数接口均可离线使用。

**[▶ 观看 42 秒演示](https://raw.githubusercontent.com/gubanqi/RetailLens/main/docs/demo.mp4)** · 1080p · 中文字幕 · 无声 · [MP4 文件](docs/demo.mp4)

[![RetailLens 对账总览，净销售额增加 £35,096.42](docs/demo.png)](https://raw.githubusercontent.com/gubanqi/RetailLens/main/docs/demo.mp4)

使用 UCI Online Retail 交易数据和本地固定示例，演示如何确认比较方向、拆解净额变化，再回查发票与 Excel 原始行。

## 先跑一次示例

在项目根目录打开 Windows PowerShell，使用 Python 3.12。下载 [UCI Online Retail](https://archive.ics.uci.edu/dataset/352/online+retail)，解压后保留原始行序，将工作簿放到 `practice/Online Retail.xlsx`。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m streamlit run practice/retail_reconciliation_preview.py --server.address 127.0.0.1 --server.port 8503
```

打开 [本机网页](http://127.0.0.1:8503/)，点「填入示例」→「分析」→「确认口径并计算」。首次导入 541,909 行需要等待，之后复用本地数据库。保留工作簿和启动窗口。

| 指标（英镑） | 11 月 1–8 日 | 12 月 1–8 日 | 对比期减基期 |
|---|---:|---:|---:|
| 成交额 | 388,110.73 | 437,872.08 | +49,761.35 |
| 取消金额 | 21,670.67 | 36,335.60 | +14,664.93 |
| 净销售额 | 366,440.06 | 401,536.48 | **+35,096.42** |

净销售额等于成交额减取消金额。取消单不能证明退款到账。商品和国家分别解释同一差额，不能相加。异常标记仅供复核。

## 从问题到交易行

![用户核对模型提案后执行固定 SQL，再由净额差异回查原始交易](docs/architecture.svg)

1. [日期和方向检查](practice/reconciliation_agent.py)识别缺失条件。自由提问会向 DeepSeek 发送问题、提示词和工具定义，可能计费。请使用页面密码框，不要输入真实客户资料。
2. [网页](practice/retail_reconciliation_preview.py)展示待确认的日期。能独立核对日期和编码且仅方向颠倒时，页面会提示调整。限定国家或商品的汇总不受支持，仍需人工确认。
3. [SQL 查询](practice/reconciliation_real_sql.py)对照工作簿版本，按日期和编码核对总额。[差额归因](practice/sales_attribution.py)和[交易复核](practice/transaction_review.py)补充解释。

## 验证

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m pytest -q -p no:cacheprovider practice
.\.venv\Scripts\python.exe -B -X utf8 practice/evaluate_holdout.py
```

第二条仅检查模拟流程。历史网页评测使用 52 道自编题，18 题本地处理、34 题调用模型，系统通过 50/52，其中新增题通过 10/12。该结果只涵盖确认前的提案。之后处理了前置明细要求和部分地区限制，尚未重新联网测量。见[逐题记录](evidence/web-scope.json)。

[详细使用与历史测试](GUIDE.md)包含 FastAPI、命令行及数据校验。命令行多轮模式在确认后可能向模型发送汇总金额。可选 [OpenClaw 查询脚本](openclaw/retail-reconciliation/query.py)依赖本机 8504 接口，网关需自行配置。
