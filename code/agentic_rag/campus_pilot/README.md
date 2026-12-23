# 知禾（CampusPilot）：本地校园规章智能体检索助手

知禾用一组构造的青禾大学规章演示智能体检索。左侧是绑定原文卡片的答复，右侧可以逐轮查看查询参数、工作区去噪拒收记录、上下文压缩漏斗与支撑核验。

![知禾（CampusPilot）实际问答界面与运行诊断视图](../../../docs/assets/agentic_rag/zh/campuspilot-live-preview.jpg)

## 启动知禾

在 `code/agentic_rag/campus_pilot/` 下执行以下命令（推荐 Python 3.12）。

```powershell
python app.py --open-browser
```

默认地址是 `http://127.0.0.1:8770/`。保持终端开启，结束时按 Ctrl+C。首次体验不用安装依赖，默认在当前真实语料上执行本地检索并由教学规则模拟模型决策。点击右上角「运行设置」可启用实时模型和可选的本地混合检索，详见[材料准备](../MATERIALS.md)。

1. 从工作台顶部的五个回归体检题胶囊按钮选择一道题。实时模式下选题会填入输入框，点击「开始查证」才发起请求；自行输入的新问题需要启用实时模型。
2. 实时运行时，右侧每完成一轮就更新查询、卡片和上下文水位。蓝色条表示检索与重排耗时，紫色条表示模型规划或评估建卡耗时。展开各轮记录可核对命中文本与工作区去噪拒收原因；回答生成后，点击 `[C2]` 等引用胶囊可双向高亮句子与原文卡片，再到「生成核验与账单」查看草稿核验与 API 调用明细。
3. 点击「对比三种方案」后，在右侧表格中切换方案。点击「标准证据注入重放」可跳过检索和建卡，重新执行生成与核验。重放仅适用于五道标准题。
4. 「导出轨迹」保存当前问答或对照结果。「导入轨迹」也支持实验脚本输出的 `report.json`。导入只在浏览器本地展示记录，不会重跑模型。

以缓考题为例，展开第 2 轮课程总表的命中片段。浅蓝色区域单列了表末附注，里面写明要凭课程代码核对当学期通知。附注和表头保留各自的原文位置，引用时只能选取其中一段连续文字。目录路径只用于定位。

规划器若猜错小节号，轨迹会显示工具返回的提示。它可以先查目录，再按实际编号点读。首次只读到新目录的轮次计入总轮数，跳过评估建卡并保留当前无增量计数。重复查同一目录仍按无增量处理。

如需隔离不同实验或改造分支的 SQLite 库与活动索引缓存，可在启动时指定独立数据目录与端口：

```powershell
python app.py --port 8780 --data-dir ./results/dev-run --open-browser
```

## 预置“青禾大学”多源语料清单

问答时，`index_store.py` 会将 [`corpus/`](corpus/) 下的预置 Markdown 文档导入本地 SQLite 并构建活动混合快照。各文件的元数据角色与实验设计对应关系如下：

| 语料文件 | `source_type` | 初始 `status` | 涵盖的核心规则与实验线索 |
| --- | --- | --- | --- |
| [`academic_handbook.md`](corpus/academic_handbook.md) | `handbook` | `active` | 第 4.3 节分档缓考审批（24h vs 48h 两级审批）、第 4.4 节五分制绩点表（`90～100` 记 `5.0`、`85～89` 记 `4.5` 及 `"同上"` 省略列）、第 5 章课程总表（`AI-101` 默认通识选修及代码附注）、第 6 章表格索引（`JW-01`～`JW-07`） |
| [`dormitory_guide.md`](corpus/dormitory_guide.md) | `handbook` | `active` | 第 1 章平时教学周 23:00 锁门与逾时登记、第 2.2 节一卡通遗失 10 秒冻结与 `JW-03` 补办指引、第 3 章章首“仅限寒暑假集中留校”前提 + 两千两百余字 3.1 节 + 3.2 节小程序晚归延时报备及 3.3～3.6 节假期配套规范 |
| [`notice_2026_spring.md`](corpus/notice_2026_spring.md) | `term_notice` | `deprecated` | 春季跨院选课上限临时定为 **4 学分**（实验 X-1 未过滤状态时混入，实验 X-2 演示被秋季通知在线接替停用） |
| [`notice_2026_autumn.md`](corpus/notice_2026_autumn.md) | `term_notice` | `active` | `supersedes: notice_2026_spring`；跨院选课上限调至 **6 学分**；仅按代码将 `AI-101` 等调为**专业核心课**；新增传染病居家隔离凭校医院线上证明电子备案细则 |
| [`staff_attendance_rules.md`](corpus/staff_attendance_rules.md) | `handbook` | `active` | 仅适用于在职教职工因病请假（连续 3 天以上报人事处审批），用于检验适用对象前提过滤 |
| [`college_elective_rules.md`](corpus/college_elective_rules.md) | `handbook` | 按需启用 | `optional_conflict_sample: true`，学院现行细则规定跨院上限 4 学分且无替代说明，供实验 X-3 检验双现行条文冲突并列展示 |
| [`wiki_concepts.md`](corpus/wiki_concepts.md) | `external_wiki` | `active` | 通用 GPA 加权平均公式与四分制示例（`85～89` 通常记 `3.3`），严禁充当本校制度依据 |

注：预置语料故意未收录《国家奖学金评选细则》，用于验证部分未收录复合题的无增量停机与拒答边界。

## 正文三层设计与代码模块对照

正文 X.2 至 X.5 节的核心机制分别落在以下五个独立模块中，所有随文实验（`X-1`～`X-6`）均直接导入这些模块：

| 模块文件 | 所在层级与核心职责 | 实现时须对齐的关键契约 |
| --- | --- | --- |
| `index_store.py` | **检索基础设施层**：管理 `DocumentMeta`、`upsert_document`、标题树父子分段（跨段表格自动补表头）与内存活动快照 | `supersedes` 将旧通知标为 `deprecated` 后，必须原子执行 `refresh_active_snapshot()` 同步替换内存 BM25、向量矩阵与目录树；多轮组装前二次复核所引文档当前 `status` |
| `tools.py` | **检索动作与工具层**：向智能体暴露 `search_campus`（BM25 + 向量 + RRF + 重排）、`lookup_identifier`、`read_section` 与 `search_wiki` | `normalize_hyphen_code` 保持 `AI-101`、`JW-03` 连字符完整不拆碎；`read_section` 展开小节时沿目录树自动附带上级章首 `parent_guard` |
| `scratchpad.py` | **工作区层**：维护 `EvidenceCard`（`primary_rule` / `bridge_fact` / `amendment` / `conflict_peer`），分离后台全量轨迹与前景有效卡片 | 单轮的“候选评估精炼（CRAG 受控校内回退）”与“工作区卡片提取对齐”在底层**合并为同一次结构化 LLM 调用**，单轮检索仅需“规划 1 次 + 评估建卡 1 次”；淘汰旧分类时完整保留 `bridge_fact` |
| `harness.py` | **外层运行程序层**：负责 `dispatch_query` 三级路由、`plan_next_step`、`run_agentic_rag_loop` 去重止损与 `finalize_with_on_demand_check` | `advance` 拦截整轮重复查询时同步递增 `stagnant_steps += 1` 并计入轮次上限；`single_step` 由规则直构 `initial_call`（不调大模型），发现未闭合缺口升级多步循环时继承 `cards`/`open_gaps`/`tried` 并**重置 `stagnant_steps = 0`** |
| `inspector.py` | **跨层诊断与重放层**：统计并发/串行步骤耗时、三段上下文水位漏斗、句级 `[card_id]` 反向高亮与 `replay_with_gold_cards` | 支持跳过上游检索直接注入标准 `EvidenceCard` 重跑生成与核验，快速切分检索建卡与生成核验的排障责任 |

建议按一次完整请求的流转顺序阅读代码：`app.py` 接收提问 → `harness.py` 的 `dispatch_query` 完成入口分流或升级进入 `run_agentic_rag_loop` → `tools.py` 在 `index_store.py` 活动快照上执行并发调用 → `scratchpad.py` 单次结构化调用完成评估去噪与卡片拼装 → `harness.py` 按高风险信号决定是否触发二次支撑核验 → `inspector.py` 汇总轨迹送回前端右侧面板渲染。
