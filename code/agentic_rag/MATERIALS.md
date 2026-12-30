# 材料准备

本章的[青禾大学语料](campus_pilot/corpus/)、[五道体检题与标准证据位置](campus_pilot/cases.json)、[固定三轮输入](X-4_multihop_scratchpad/fixed_hits.json)和[固定核验草稿](X-5_routing_and_grounding/verification_cases.json)随代码提供。以下命令从 `code/agentic_rag/` 运行，推荐 Python 3.12。

## 1. 先在本地走一遍

```powershell
python campus_pilot/app.py --open-browser
python X-4_multihop_scratchpad/run.py --local --step 1
```

这两条命令不需要 API 密钥或额外依赖。默认网页与各实验以离线「本地演示」模式运行：实际执行 SQLite 建库、BM25 检索、原文定位和工作区更新，规划、摘录选择和生成由 [demo.py](shared/demo.py) 中的教学规则演示。单步与最小循环基线直接展示候选摘录。打开网页后可选择五道标准问题，自定义问题需要启用实时模型。

## 2. 使用真实语言模型

准备支持原生工具调用和 JSON 对象输出的 Chat Completions 兼容接口。用自己的服务信息替换下列值，接口地址填写根路径，如需 `/v1` 请保留这个后缀。不要再追加 `/chat/completions`。

```powershell
$env:LLM_BASE_URL = "https://example.org/v1"
$env:LLM_MODEL_ID = "填入模型 ID"
$env:LLM_API_KEY = "填入密钥"
python X-5_routing_and_grounding/run.py --case jw03 --force-route single_step --run --lexical-only
```

macOS 和 Linux 使用 `export LLM_MODEL_ID=...` 等命令。程序也接受 `LLM_MODEL`（优先采用 `LLM_MODEL_ID`），并会自动读取仓库根目录下的 `.env` 文件（请勿将含真实密钥的 `.env` 放入 `code/` 目录或提交至仓库）。网页也可以在右上角「运行设置」中直接填写模型信息、测试连通性并启用实时模型。实时请求会把选用的资料和问题发给指定的模型服务，可能产生费用，建议先选一题体验。

## 3. 启用本地混合检索

命令行的实时实验默认使用 BM25 与向量混合召回、RRF 融合和交叉编码器重排。若只想观察工作区和路由，可像上面一样用 `--lexical-only` 跳过向量与重排。网页的「本地混合召回与重排」开关单独控制检索方式。

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r campus_pilot/requirements.txt
.venv/Scripts/python.exe campus_pilot/inspector.py compare --case ai101 --mode full --run
```

macOS 和 Linux 将 `.venv/Scripts/python.exe` 替换为 `.venv/bin/python`。两个本地轻量检索模型均可在 CPU 上直接运行，首次加载时若本地未找到缓存会自动联网下载锁定版本的权重：

- **中文向量嵌入模型**：`BAAI/bge-small-zh-v1.5`（锁定提交 `7999e1d3359715c523056ef9478215996d62a620`）
- **多语种交叉编码重排模型**：`cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`（锁定提交 `1427fd652930e4ba29e8149678df786c240d8825`）

已有权重的读者可通过 `EMBEDDING_MODEL_PATH` 与 `RERANKER_MODEL_PATH` 两个环境变量分别指定完整模型目录。启动网页时请使用安装了依赖的同一 Python 解释器。

## 4. 保存并复盘实验

每次命令行运行都会生成一份独立的 `report.json`。下面的第一条命令会调用模型，第二条只读取同一问题的真实记录。

```powershell
python X-1_minimal_loop/run.py --case dorm --run --lexical-only --output results/dorm-live
python X-1_minimal_loop/run.py --case dorm --lexical-only --bundle results/dorm-live
```

- `--output` 需要新目录，以免覆盖原有回答。报告会包含提问、原文、公开回答和用量（环境密钥会自动脱敏），分享前请检查内容。
- `--bundle` 接受已保存的运行目录或 `report.json` 文件路径，直接复盘历史轨迹而不重新发起模型调用（支持配合 `--case` 查看单题）。
- 网页右上角的「导出轨迹」可保存当前问答或三方案对照结果，「导入轨迹」也支持直接打开命令行实验输出的 `report.json` 进行可视化检视。
