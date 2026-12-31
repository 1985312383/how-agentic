# 实验 X-6　为知禾增加一项检索能力

对应正文 X.5.3。从[完整知禾](../campus_pilot/README.md)出发，在独立分支上做一次改造。可以从[设计指南](OPEN_DESIGN.md)选择表格查询、相近课程消歧或历史规定对比，也可以带入自己的资料与问题。

## 先保存基线

在本目录执行下面第一条命令，确认能看到五类常规体检题的结果。再用知禾问两道有代表性的专项题，导出诊断轨迹，写下当前第一次丢失依据的位置和改造后的验收标准。

```powershell
python run_regression.py --local --output results/baseline
```

## 改造后重跑同一组题

使用同一个工作区里改造后的 `campus_pilot/`，保持体检问题与标准卡片不变。第二次运行选一个新目录，保留旧报告。

```powershell
python run_regression.py --local --baseline results/baseline --output results/after
python run_regression.py --local --case jw03 --baseline results/baseline
```

[回归脚本](run_regression.py)复用知禾[诊断入口](../campus_pilot/inspector.py)和[五类体检题](../campus_pilot/cases.json)。每题在 `report.json` 中保留改造前的回答和指标、当前完整轨迹与需要复核的信号。用 `--case` 选择 `jw03`、`dorm`、`ai101`、`gpa` 或 `scholarship` 可以只查某一项。

`--local` 用于检查本地程序和教学规则。新增工具若需要模型自主选择，应在**改造前和改造后**都使用相同模型、相同检索方式，另存一组实时结果。下面两条命令分别在改动前后执行，均会调用[模型接口](../MATERIALS.md)。

```powershell
python run_regression.py --run --output results/live-before
python run_regression.py --run --baseline results/live-before --output results/live-after
```

## 逐题复核

- 先对比专项题的原始命中、证据卡片和回答引用，记录一处还没解决的边界情况。
- 对照[五类日常问题](../EVALUATION.md)，检查证据覆盖与回答是否退化。单步快查应保持原有调用次数，单次耗时变化需要结合时间线解释。
- 如果新增了 `query_structured_table`，前三种纯文字或编号场景（单跳编号、父章前提、跨文档桥接）应避免误调用。后两种涉及分值折算或成绩记载的场景可以按需查表，需核对分值、记载规则和额外开销。再独立验证停用旧文档后旧表格是否退出候选。

脚本不会替读者实现扩展，也不会根据一次耗时或关键词命中判定作业通过。
