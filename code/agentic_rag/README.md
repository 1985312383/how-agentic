# Agentic RAG：围绕“知禾”构建智能体检索系统

<!-- 正式合入时将章号占位符 X 与目录名 agentic_rag 统一替换为正式章号 -->

材料校验与本地轻量检索模型说明见[材料准备](MATERIALS.md)，五类核心回归体检题集与右侧诊断视图排障方法见[检索诊断与效果评价](EVALUATION.md)。

试着向本地校园知识助手“知禾（CampusPilot）”提问：“我这学期选的《人工智能导论》，期末万一发烧去不了考场，最晚提前多久申请、找谁审批？”读完左侧答复后，点开右侧“运行诊断视图”，核对它选了哪个检索工具、如何经由课程总表拿到桥接代码 `AI-101`，又是怎样淘汰旧分类、叠加秋季通知的线上电子备案细则的。

![知禾（CampusPilot）实际问答界面与运行诊断视图](../../docs/assets/agentic_rag/zh/campuspilot-live-preview.jpg)

## 先运行知禾（CampusPilot）

在 `code/agentic_rag/` 下用 Python 3.12 运行下面的命令。本地演示只用 Python 标准库，无需 API 密钥或额外下载。

```powershell
python campus_pilot/app.py --open-browser
```

打开后默认显示缓考题。点击回答的引用编号，在右侧核对手册、课程代码和秋季通知。切换到绩点题，展开同一轮的两路查询，再点击「对比三种方案」和「标准证据注入重放」。完整操作见[知禾使用说明](campus_pilot/README.md)。

网页和实验默认离线运行：程序用本地 BM25 查询真实语料，以[教学规则](shared/demo.py)模拟规划、建卡和回答，页面标明「本地教学演示」。单步和无控多步基线展示实际命中的摘录。**模拟结果不能用于判断模型质量、调用成本或网络延迟。**

想让模型自己规划查询、回答新问题，请按[材料准备](MATERIALS.md)配置服务，并在网页「设置」中启用实时模型，或在命令行显式传入 `--run`。

全章六个实验均围绕同一套青禾大学资料库与核心模块展开，无需重复造轮子。

## 用六个实验逐层拆解设计

实验 X-1 至 X-5 依次观察并处理检索失误，实验 X-6 则回到完整知禾，在诊断视图护航下自主扩展一项新的检索能力。

| 正文位置 | 实验入口 | 核心验证问题 | 与 `campus_pilot/` 的关系 |
| --- | --- | --- | --- |
| X.1.2、X.3.1、X.5.2 | [X-1 最小检索循环会在哪里失手](X-1_minimal_loop/README.md) | 420 字符固定切分 + 单一通用搜索 + 原样累加历史，会在哪四类问题上出错？ | 作为无控多步基线，暴露状态、层级、工具噪声与空转四处硬伤 |
| X.1.3、X.4.1、X.5.2 | [X-2 停用旧文件与顺着目录补齐前提](X-2_status_and_hierarchy/README.md) | 不重启服务导入新通知如何立即屏蔽旧规？平时周三问晚归怎样读回第 3 章开头的寒暑假前提？ | 复用 `index_store.py` 与 `tools.py` 的原子快照刷新、父子分段和 `read_section` |
| X.3.1、X.4.1～X.4.2、X.5.2 | [X-3 按手头线索选工具与守住来源边界](X-3_tools_and_authority/README.md) | 口语混着表格号 `JW-03` 怎么查？百科四分制 `3.3` 与本校五分制 `4.5`、双现行文件冲突如何划清边界？ | 对比单一入口与四工具分工 + 查询改写，验证内外知识源隔离与冲突并列展示 |
| X.3.2、X.4.2、X.5.2 | [X-4 多步追查与工作区里的证据取舍](X-4_multihop_scratchpad/README.md) | 多轮原始历史与结构化证据卡片差在哪？并行拆解与串行交替追查各自在什么资料条件下更划算？ | 复用 `scratchpad.py` 的单次合并评估建卡（去噪、留桥、修订叠加）并对比条件 A/B/C |
| X.4.3、X.5.2 | [X-5 什么时候该走快道，什么时候该停手核验](X-5_routing_and_grounding/README.md) | 简单查号如何省掉多余轮次且不漏隐蔽多跳？未收录国奖题如何停步，又不让字面核查误杀 `87 分` 区间换算？ | 复用 `harness.py` 的状态继承单步升级、连续无增量停机与高风险按需支撑核验 |
| X.5.3 | [X-6 为知禾增加一项检索能力](X-6_capability_extension/README.md) | 面对多列规章表格里的区间落点与“同上”省略，如何选层改造并用五类回归题守住原有体验？ | 提供设计引导 `OPEN_DESIGN.md` 与五类回归体检脚本，在 `campus_pilot/` 副本上动手落地 |

建议按以下节奏体验各实验：

- **X-1 与 X-2**：先跑 X-1 核对最小循环在四道日常考务与宿管题中取得了哪些材料，再通过 X-2 观察底层活动索引原子切换与目录树 `parent_guard` 回读如何先解决掉旧规混入和父章前提丢失。
- **X-3 与 X-4**：X-3 聚焦单轮及跨源的工具选择与职责边界；X-4 先在固定三轮检出片段上做无模型波动的输入对照（`messages` 原样累加 vs `EvidenceCard` 工作区），再放开规划器比较条件 A/B/C 下并行与串行的调用账单。
- **X-5**：同时检验“往快处省”（复杂度三级路由与 `state` 继承升级）和“往稳处收”（连续两轮 `changed_cards == 0` 停机与高风险按需核验），重点观察升级时重置 `stagnant_steps = 0` 的容错效果。

## 在同一道题上换一个条件

以下命令从本章代码目录运行。每次运行生成独立的 `results/<运行编号>/report.json`，可以从网页右上角的「导入轨迹」打开。子目录里的 README 还提供了每个实验的观察方法和选项。

```powershell
python X-1_minimal_loop/run.py --case dorm
python X-2_status_and_hierarchy/run.py --case status
python X-3_tools_and_authority/run.py --case conflict
python X-4_multihop_scratchpad/run.py --step 1
python X-4_multihop_scratchpad/run.py --step 2 --case c
python X-5_routing_and_grounding/run.py --case ai101 --force-route single_step --empty-first
python X-5_routing_and_grounding/run.py --case interval
python campus_pilot/inspector.py compare --case ai101
python campus_pilot/inspector.py replay --case ai101
python X-6_capability_extension/run_regression.py --local --output results/baseline
```

用 `--local` 可直接按当前语料重算，用 `--help` 查看题号与实验选项。执行 `python -B -m unittest test_lessons` 可以离线核对本章的关键行为。

## 回到知禾，增加一项检索能力

[实验 X-6：为知禾增加一项检索能力](X-6_capability_extension/README.md)提供了需求提纲、分层代码定位与三条硬性验收标准。你可以从正文表 X-6 的多列规章表格查询、同名相近课程消歧、跨期版本演进对比、视觉版面检索或 MCP 知识服务接入中任选一项，或直接换入手头常用的制度手册与技术文档，配合 AI 编码工具完成改造并用五类回归题集前后核验。

## 目录结构

```text
code/agentic_rag/
├── campus_pilot/                   主项目：完整知禾（左右分栏 Web UI + 右侧诊断面板 + SQLite/混合快照）
│   ├── corpus/                     青禾大学预置语料（学业手册、宿舍指南、春秋两季通知、教职工规定、冲突样本、本地百科）
│   ├── web/                        前端问答区与运行诊断视图（并发时间线、水位漏斗、引用反向高亮）
│   ├── cases.json                  五道体检题和标准证据在当前语料中的定位信息
│   ├── app.py                      本地 HTTP 服务、API 配置与重放接口
│   ├── index_store.py              文档元数据、upsert_document、标题父子分段与原子混合快照
│   ├── tools.py                    search_campus、lookup_identifier、read_section 与 search_wiki
│   ├── scratchpad.py               EvidenceCard、候选评估精炼与卡片去噪留桥拼装（底层单次合并 LLM 调用）
│   ├── harness.py                  plan_next_step、run_agentic_rag_loop、dispatch_query 与按需支撑核验
│   └── inspector.py                轨迹时间线统计、上下文水位漏斗、断言绑定校验与 replay_with_gold_cards
├── X-1_minimal_loop/               实验 X-1：420 字符切分 + minimal_rag_loop 四题复现四类失误
├── X-2_status_and_hierarchy/       实验 X-2：在线停用春季通知快照同步 + 晚归题路径前缀与 read_section
├── X-3_tools_and_authority/        实验 X-3：单一搜索 vs 四工具+查询改写（JW-03 / GPA 3.3 vs 4.5 / 双现行冲突）
├── X-4_multihop_scratchpad/        实验 X-4：固定三轮片段测 messages vs 卡片；条件 A/B/C 测并行 vs 串行
├── X-5_routing_and_grounding/      实验 X-5：路由状态继承升级账单 + 字面核验误杀 87 分 vs 高风险按需核验
├── X-6_capability_extension/       实验 X-6：设计引导 OPEN_DESIGN.md + 表 X-5 五类回归体检入口
├── shared/                         实验场景、模型调用、离线演示与轨迹复盘
├── EVALUATION.md                   五类核心回归体检题集、四级排障漏斗与标准证据重放说明
├── MATERIALS.md                    预置语料、实时模型连接与混合检索权重说明
└── README.md                       本章实验导航
```
