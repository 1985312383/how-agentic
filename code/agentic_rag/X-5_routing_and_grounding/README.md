# 实验 X-5　什么时候该走快道，什么时候该停手核验

对应正文 X.4。在本目录运行 `python run.py`，默认优先展示匹配的预录结果。`--local` 跳过预录，使用本地检索与教学规则。按[材料准备](../MATERIALS.md)配置后，`--run` 会对选中的各组发起真实请求，建议先用 `--case` 选择一题。

## 第一部分　比较路由与升级

```powershell
python run.py --part routing
python run.py --case ai101 --force-route single_step --local
python run.py --case ai101 --force-route single_step --empty-first --local
```

`routing` 给三类请求各跑三次，分别强制多步、锁定单步、交给[知禾路由](../campus_pilot/harness.py)决定。缓考题额外跑一次「从单步开始，允许升级」，共 10 条轨迹。对照缓考题的两条单步轨迹，看看同样的首轮查询留下了哪些证据，允许升级后又补齐了哪些缺口。

| `--case` | 重点观察 |
| --- | --- |
| `hello` | 日常寒暄能不能直接答复？有没有意外给出具体校规？ |
| `jw03` | 能否直接构造 `lookup_identifier("JW-03")`？查到 3 号窗口之前调用了几次模型？ |
| `ai101` | 单步锁死后缺了哪些依据？若允许升级，首轮信息是否被保留？ |

`--force-route single_step` 只指定首次进入哪条路径，仍然允许升级。打开报告里的 `route_upgrade`，核对升级时已获得的卡片编号、已查请求和未闭合缺口，再看下一步有没有重查首轮。实时运行若模型首轮判断已有充分依据，报告会如实显示没有升级。

再加 `--empty-first` 模拟首轮没有检索命中，第二轮起恢复正常检索。检查 `stagnant_before` 和 `stagnant_after` 是否从 1 重置为 0。这个受控样本只用于上面第三条命令的单步缓考场景。

## 第二部分　比较停止阈值与草稿核验

```powershell
python run.py --part grounding
python run.py --part stopping --local
python run.py --case interval --local
python run.py --case unsupported --verification on_demand --local
```

`grounding` 包括国奖停机样本和四组草稿。`stopping` 单独对照国奖题的无增量阈值 2 与 4，也可以加 `--stagnant-limit 3` 自定阈值。逐轮查看 `changed_cards`、停机原因、工作区剩余缺口及核验记录。若模型主动结束，记录它在哪一步停下。

[固定草稿](verification_cases.json)各对应一段手册原文。脚本在当前版本定位原文后，将同一张证据卡和同一份草稿交给字面核查 `literal`、全量核验 `always`、按需核验 `on_demand`。观察核验触发原因和输出差异。

| `--case` | 操作与观察 |
| --- | --- |
| `interval` | 原文只写 `85～89`。草稿说 87 分对应 3.7，字面核查会误删吗？ |
| `unsupported` | 草稿前半句按实得记 90 分，后半句猜测缓考不能参评国家奖学金。核验保留了什么？ |
| `uncited` | 有专业核心课提前 48 小时的证据，草稿缺引用。是否触发核验？ |
| `bound` | 只给上一组草稿补上 `[C1]`。按需核验能省下几次调用？ |

结果目录的 `report.json` 同时保留 `verification.draft`、`verification.triggered`、`verification.reasons` 和最终 `answer`，便于区分「核验后保留」和「无须二次核验」。
