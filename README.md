# RetailLens｜零售销售分析与对账 Agent

RetailLens 用自然语言发起两期销售对账。DeepSeek 提取日期和需要追查的编码，用户确认后，本地 SQLite 计算差额。结果可以追到原始 Excel 的行号、发票号和交易时间。

## Windows 安装与数据准备

1. 使用 Python 3.12。在项目根目录的 PowerShell 执行以下命令。已有环境时，可以把第一行省略。

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

2. 从 UCI Online Retail 下载 `Online Retail.xlsx`，放到 `practice/Online Retail.xlsx`。文件保留原始行序，Excel 行号用于明细复核。评测所用文件的 SHA-256 为 `43465a06f2ccf7c8b5bd2892bc7defb52f97487934fe93b16ae4c3936424676d`。[UCI 数据集、字段和许可](https://archive.ics.uci.edu/dataset/352/online%2Bretail)
3. 页面背景文件位于 `practice/retail_neon_city.webp`。启动与演示均在本机进行。

## 三种入口

### Streamlit 演示

```powershell
.\.venv\Scripts\python.exe -m streamlit run .\practice\retail_reconciliation_preview.py --server.address 127.0.0.1 --server.port 8503
```

本机页面地址 [http://127.0.0.1:8503](http://127.0.0.1:8503)。保持启动终端运行。点「填入示例」→「分析」→「确认口径并计算」，即可直接试用真实数据。自由提问时使用页面的密码框，或从进程环境读取 `DEEPSEEK_API_KEY`。页面允许先核对显示的日期和范围，再查库。

### 命令行 Agent

```powershell
.\.venv\Scripts\python.exe .\practice\reconciliation_agent.py
```

输入问题，按本机密码提示输入 DeepSeek Key，再核对基期、对比期与比较方向。确认后，模型会收到聚合结果，发票明细留在本机。

### FastAPI

```powershell
.\.venv\Scripts\python.exe -m uvicorn reconciliation_api:app --app-dir practice --host 127.0.0.1 --port 8504
```

接口说明 [http://127.0.0.1:8504/docs](http://127.0.0.1:8504/docs)。`POST /reconciliation` 接收两个含首尾的日期区间和可选编码。接口直接执行固定 SQL，适合已经取得明确日期的调用方，无需模型 Key。

```powershell
$body = @{
    first_start = '2011-11-01'
    first_end = '2011-11-08'
    second_start = '2011-12-01'
    second_end = '2011-12-08'
    detail_code = 'AMAZONFEE'
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8504/reconciliation' -ContentType 'application/json' -Body $body
```

## 可复现的对账案例

> 2011 年 12 月 1–8 日比 2011 年 11 月 1–8 日的净销售额多还是少？成交额和取消金额各有什么影响？请展示 AMAZONFEE 的交易明细。

| 指标（GBP） | 基期 11 月 1–8 日 | 对比期 12 月 1–8 日 | 对比期减基期 |
| --- | ---: | ---: | ---: |
| 成交额 | 388,110.73 | 437,872.08 | +49,761.35 |
| 取消金额 | 21,670.67 | 36,335.60 | +14,664.93 |
| 净销售额 | 366,440.06 | 401,536.48 | **+35,096.42** |

净销售额 = 成交额 − 取消金额。取消金额增加对净额的影响为 **−£14,664.93**。按编码拆解后，`AMAZONFEE` 的绝对影响最大，为 **−£15,259.56**。可以在明细页复核 11 月的 Excel 第 446436、446535 行，以及 12 月的第 524603、524604 行。原表描述为 `AMAZON FEE`。

### 业务口径

- 成交行的发票号无 `C` 前缀，数量和单价为正。取消行的发票号以 `C` 开头，数量为负、单价为正。取消金额按正数列示。
- 输入日期包含首尾。Python 给结束日加一天，SQL 使用 `>= 起点` 和 `< 排除终点`。2011 年 12 月 9 日只有部分数据，完整可比日期截至 8 日。
- 两期总额覆盖全表。编码用于追溯明细，排行榜包含平台费用和邮费等编码。取消记录可定位到原始交易行，退款到账状态与原订单关联需要其他证据。

## 运行评测

```powershell
.\.venv\Scripts\python.exe -m pytest -q practice
.\.venv\Scripts\python.exe .\practice\evaluate_reconciliation.py
.\.venv\Scripts\python.exe .\practice\evaluate_reconciliation_model.py --with-page
```

前两条使用本地数据。固定参数评测包含 40 个用例，结果保存到 `evaluation/`。第三条需要 DeepSeek Key，一次输入即可跑 6 道命令行用例和 1 次网页自由提问验收。程序分别记录日期、工具结果和回答，网页验收也写入报告。最终回答的自动检查基于金额和方向词，可与原回复一起复核。

| 验收记录 | 结果 |
| --- | --- |
| 固定参数评测 | [40/40，含独立 Pandas 基准](evaluation/reconciliation_20261227T072139455088Z.json) |
| pytest 本地演示基线 | 11 项通过。Streamlit 使用模拟模型与真实交易数据，FastAPI 使用真实交易数据 |
| DeepSeek 首轮联网评测 | [5/6，缺少年份题失败](evaluation/reconciliation_model_20261220T065827361671Z.json) |
| 修复后的整组联网验收 | [6/6，Streamlit 页面通过](evaluation/reconciliation_model_20261227T142222006125Z.json)。缺少年份题由本地规则追问。页面实测净额增加 £35,096.42，并返回 AMAZONFEE 的 4 条明细 |

### 复现工具参数异常

```powershell
.\.venv\Scripts\python.exe -m pytest -q practice -k "rejected_tool_arguments or corrected_tool_arguments or rejects_invalid_model_date"
```

测试用模拟响应让模型误填 `second_end = 2011-12-09`。这一天只有部分记录。命令行应给出日期越界的失败原因，且不请求确认、不执行对账 SQL。Streamlit 应提示参数未通过校验，不显示确认按钮。测试还覆盖无效 JSON、不可能的日期、未知字段和错误的编码类型。模型改正参数后，仍需用户确认才查询。

## 面试演示顺序

1. **30 秒讲场景。** 用自然语言发起两期对账，先确认时间，再查金额和明细。
2. **90 秒演示流程。** 展示日期确认、净额增量和取消影响，再点开 `AMAZONFEE` 回看原始行。
3. **60 秒讲一次真实故障。** 早期模型把两个日期窗口都往前移了一天，SQL 仍然算出了内部一致的结果。现在将日期确认放在查询之前，由 Python 转换日期边界，并用离线测试和真实模型评测分别检查两层行为。

演示时可打开 `practice/reconciliation_agent.py` 讲提取参数和日期校验，再打开 `practice/reconciliation_real_sql.py` 讲固定 SQL 与明细复核。简历引用的评测成绩以已保存报告为准，个人贡献以本人实际操作和验证为准。
