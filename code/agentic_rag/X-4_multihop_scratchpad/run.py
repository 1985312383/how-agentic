"""实验 X-4。先固定工具返回，再比较并行拆解与交替追查。"""
from contextlib import closing
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from campus_pilot.harness import run_fixed, run_question
from campus_pilot.tools import Tools
from shared.lesson import lesson_cli, select
from shared.scenarios import build_store


QUESTION = "本学期《人工智能导论》期末发烧去不了考场，提前多久申请、找谁审批？"
AMBIGUOUS = "我这学期选的人工智能那门导论课，期末发烧去不了考场怎么办？"
CONDITIONS = {
    "a": ("cond_a_with_name", QUESTION),
    "b": ("cond_b_code_only", QUESTION),
    "c": ("cond_c_ambiguous_courses", AMBIGUOUS),
    "c-exact": ("cond_c_ambiguous_courses", QUESTION),
}


def configure(parser):
    parser.add_argument("--step", choices=(1, 2), type=int,
                        help="1 固定输入和跑偏样本，2 比较三种资料条件")
    parser.epilog = "可选 --case fixed / off-topic / a / b / c / c-exact"


def read_round(tools, references):
    # 固定文档与节号，从当前语料直接取原文。只用指定节，避免自动追加的章首改变实验输入。
    hits = []
    for ref in references:
        sections = tools.call("read_section", ref)
        section = next((h for h in sections if h["kind"] == "section"), None)
        if section is None:
            raise ValueError(f"固定片段已失效，请核对语料与节号 {ref}")
        hits.append(section)
    return hits


def fixed_input(tools, case_id, live):
    fixture = json.loads(Path(__file__).with_name("fixed_hits.json").read_text(encoding="utf-8"))
    rounds = [read_round(tools, refs) for refs in fixture["rounds"]]
    if case_id == "off-topic":
        # 附加观察：固定第二轮改写词，实际到校内库查询。单独保留评估器自己的回退建议。
        retry = tools.call("search_campus", {"query": fixture["retry_query"]})
        rounds = [read_round(tools, fixture["round1_off_topic"]), retry]
    trace = run_fixed(QUESTION, tools, rounds, live=live)
    trace["case_id"] = case_id
    if case_id == "off-topic":
        step = trace["steps"][0]
        trace["retry_query"] = fixture["retry_query"]
        trace["summary"] = (f"首轮评估为 {step['verdict']}，建议动作为 {step['fallback']}。"
                            f"对照组用固定词「{fixture['retry_query']}」重查后，"
                            f"第二轮卡片变更 {trace['steps'][1]['changed_cards']} 张。")
    else:
        trace["summary"] = (f"原始输入 {len(trace['raw_input'])} 字符，"
                            f"工作区输入 {len(trace['card_input'])} 字符。核对两份输入中的旧分类与代码出处。")
    return trace


def run(args):
    ids = ["fixed", "off-topic"] if args.step != 2 else []
    if args.step != 1:
        ids.extend(["a", "b", "c"])
        if args.case == "c-exact":
            ids.append("c-exact")
    results = []
    for case_id in select(args.case, ids):
        if case_id in ("fixed", "off-topic"):
            with closing(build_store(hybrid=args.hybrid and case_id == "off-topic")) as store:
                results.append(fixed_input(Tools(store), case_id, args.run))
            continue
        scenario, question = CONDITIONS[case_id]
        with closing(build_store(scenario, hybrid=args.hybrid)) as store:
            # 同一份库、相同问题，各开一次空白工作区。
            for mode in ("parallel", "tools"):
                trace = run_question(question, Tools(store), mode=mode, live=args.run)
                trace.update(case_id=case_id, scenario=scenario)
                results.append(trace)
    return results


if __name__ == "__main__":
    lesson_cli(__file__, configure, run)
