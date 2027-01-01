# RetailLens 测试

在项目根目录使用 Python 3.12，先按 README 安装 requirements.txt。下面的命令均使用当前环境的 python。模拟模型无需密钥。

## 日常检查

```powershell
python -m pip check
python -m pytest -q --strict-markers -m "not real_data" practice
python practice/evaluate_holdout.py
```

tests.yml 在推送、拉取请求和手动触发时执行这组检查。数据库测试使用临时生成的小型 Excel，覆盖取消单、时间边界、缺少国家列、版本变化、回滚和只读快照。模拟提案预检使用预设回复，不能衡量真实模型准确率。

## 真实工作簿

按 README 放好原始的 practice/Online Retail.xlsx。首次导入需要等待。

```powershell
python -m pytest -q -m real_data practice
python -m pytest -q practice
```

第一条只验证依赖工作簿的 Streamlit 和 FastAPI 流程。第二条运行全部测试，仍要求工作簿。缺少数据时请使用日常检查命令。

## 统计覆盖率

在独立测试环境安装 coverage 后运行。需要比较时请保持文件清单、数据和参数一致。

```powershell
python -m coverage run --branch --source=practice --omit="*/test_*.py" -m pytest -q practice
python -m coverage report -m
```
