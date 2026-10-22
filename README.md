# 订单数据分析 Agent

一个直接使用 LangGraph 实现的中文订单分析应用：本地 Qwen 模型选择指标工具，工具执行参数化 SQL，模型根据结果生成说明。浏览器同时展示真实数据表、SQL、参数、模型 Token 和工具轨迹。

参考 [langchain-ai/langgraph](https://github.com/langchain-ai/langgraph)，2026-10-14 页面约 43.2k Star，MIT 许可证。采用其真实 StateGraph 和 SqliteSaver，业务工具、界面和评测由本项目实现；不是上游完整平台的复现，也不属于上游贡献。

## 本机启动

已安装项目虚拟环境，并下载免费本地推理运行时和模型，不需要付费 API Key。

```powershell
cd 'E:\桌面\我的简历\llm-analytics-agent'
.\scripts\start_demo.ps1
```

打开 http://127.0.0.1:8093/ ，即可用真实本地模型分析订单。应用和模型仅绑定 127.0.0.1。两项服务会占用内存，退出终端不会自动结束隐藏服务；可以按实际端口定位属于本项目的进程后停止。

移到其他电脑时先运行 `py -3.13 -m venv .venv`，然后 `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`。`scripts/download_runtime.py` 下载固定版本模型和 llama.cpp；约 1.12 GB GGUF 加 19.4 MB 压缩运行时，网络只用于安装和下载。脚本为 Windows x64 环境编写。

## 功能和优化

- LangGraph 状态图：模型生成工具动作 → 参数验证与工具执行 → 查询成功后总结；错误观测反馈后可重试，默认最多 8 次模型调用。
- 4 类业务指标：订单数量、营收（元）、平均客单价（元）、取消占比；支持商家/类别筛选、按商家/类别/状态分组、年月和精度限定。
- 结构化动作：llama.cpp 的 JSON Schema 输出约束 + Pydantic 参数校验。使用自定义 JSON 工具动作协议，不冒充未验证的原生 function-calling/MCP 集成。
- 业务规范化：程序根据明确中文限定处理金额口径、月初到下月初范围、筛选、分组、排序和小数位。轨迹同时保留模型原参数、实际参数和修正原因。
- SQL 扩展：只读连接、SQLite authorizer、表和函数白名单、最多 100 行以及 VM 指令预算。受约束指标使用占位符传参，避免让模型自由拼接业务条件。
- SQLite checkpoint：每一步持久化，工具节点后可暂停，重建进程中的 Agent 对象后从同一线程继续，不重放已经完成的节点。未声称任意崩溃时点都保证 exactly-once。
- 查询缓存：相同 SQL 和参数复用结果，监测数据库文件版本后失效；网页服务共享缓存，缓存中只保存成功结果。
- 可观测性：记录模型用量/耗时、SQL/参数、结果、工具错误、缓存命中、状态和 thread_id；支持 HTTP API 与 CLI。
- 输出核验：模型总结不含查询数值或出现无法对应结果的数字时，回退到实际查询结果，并返回 answer_validation；数值匹配只是一道检查，不代表自然语言语义都正确。

默认模型为 Qwen2.5-1.5B-Instruct Q4_K_M，官方模型卡声明 Apache-2.0，中文与结构化输出能力与低内存占用适合本地实训；不进行训练或微调。权重修订固定为 `91cad51170dc346986eccefdc2dd33a9da36ead9`，llama.cpp 为 `b11429`，文件大小和 SHA-256 见 `runtime/manifest.json`。

替换模型端点可设置 `AGENT_LLM_BASE_URL`、`AGENT_LLM_MODEL`、`AGENT_LLM_API_KEY`。端点必须支持 Chat Completions 和 JSON Schema 输出；当前已实测的端点是本地 llama.cpp，没有宣称其他提供商全部兼容。

## 实测数据

订单为固定种子 `20261014` 生成的 360 笔模拟数据，不是真实校园系统用户数据。

| 实验 | 结果 | 含义 |
| --- | --- | --- |
| 自由 SQL 基线，8 题开发集 | 5/8，62.5% | 真实本地模型；原始提示和 SQL 工具 |
| 指标工具 + JSON Schema + 业务规范化，同一 8 题 | 8/8，100% | 完整工作流执行结果匹配，不是模型自身准确率 |
| 实现冻结后新增 4 题最终验证集 | 4/4 | 组合不同月份、类别和精度；未根据这批结果继续调参 |
| 相同 SQL 连续请求 100 次 | 数据库执行 100 → 1，减少 99% | 工具层确定性缓存基准，未宣称 LLM Token 降低 99% |
| 行为回归 | 13 项通过 | Mock 验证隔离策略、错误反馈、缓存、预算、恢复、参数规范化、总结回退和 HTTP 边界 |

基线和优化使用相同本地模型、固定数据、温度 0；实际运行报告保留系统提示、源码哈希、数据哈希和逐题执行轨迹。开发集用于迭代，不能当盲测；早期 `holdout_questions.json` 暴露问题后已转为开发诊断集，其报告保留，最终验证仅指 `final_holdout_questions.json`。这4题创建时指标工具已冻结，未据其结果调参；之后仅为网页总结增加数值核验并复测。13 项行为测试使用 ScriptedModel，与真实模型实验分开。

匹配指标检查 SQL 结果值、行数和顺序；没有把模型自然语言说明的忠实度、端到端业务正确性、并发或生产性能计入准确率。小样本 100% 不代表复杂问题或企业数据的泛化能力。中文规则只覆盖本项目明确的业务问法，任意长文本、多商家比较和未知业务指标需进一步扩展与评测。

## 复现实验

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m agent_app ask '共有多少笔订单？' --out reports/query.json
.\.venv\Scripts\python.exe -m agent_app evaluate --baseline --out reports/baseline_reproduced.json
.\.venv\Scripts\python.exe -m agent_app evaluate --out reports/model_evaluation.json
.\.venv\Scripts\python.exe -m agent_app evaluate --questions data/final_holdout_questions.json --out reports/final_holdout_evaluation.json
.\.venv\Scripts\python.exe -m agent_app benchmark
```

暂停/恢复示例：`python -m agent_app ask '共有多少笔订单？' --pause`，记下 thread_id，再执行 `python -m agent_app resume <thread_id>`。`storage/checkpoints.db` 保留过程；同一 thread 不重复发起新任务。

接口：`GET /health`；`POST /api/ask`，body 为 `{"question":"所有已完成订单营收是多少元？"}`；`POST /api/resume`，body 为 `{"thread_id":"已有线程ID"}`。响应包含 answer、trace、model_trace、model_calls、db_executions、status 和 thread_id。

## 简历与面试

推荐定位“订单数据分析 Agent 与工作流评测”，展示模型接口、结构化工具调用、业务语义层、失败处理、持久化和评测，与 RAG 知识检索、Bifrost 网关形成互补。植物病害项目在视觉算法和端侧 AI 方向仍有价值，原简历和工程文件保留。

写进简历前应能解释：为什么自由 SQL 会错；JSON Schema 与 Pydantic 的职责；金额/状态/日期口径；哪些规范化是规则完成的；SQLite authorizer 的作用；checkpoint 恢复的边界；缓存键与失效；基线对比的控制条件；为什么不能用小样本数据声称生产准确率。代码和数据由本次 AI 辅助实现，项目说明不应代替自己的理解和复现。
