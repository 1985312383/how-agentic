"""实验 X-3。固定资料和提问，对比单一入口与四工具分工。"""
from contextlib import closing
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from campus_pilot.harness import run_question
from campus_pilot.tools import Tools
from shared.lesson import lesson_cli, select
from shared.scenarios import build_store


QUESTIONS = {
    "card": "饭卡在操场跑丢了怎么挂失？补办要填的 JW-03 表交到哪？",
    "gpa": "什么是学分绩点（GPA）的加权平均算法？在青禾大学考 85 分折算多少绩点？",
    "conflict": "信息学院本科生本学期跨院选课最多能选多少学分？",
}


def configure(parser):
    parser.epilog = "可选 --case " + " / ".join(QUESTIONS)


def inspect_identifiers(tools):
    # 单独做词项匹配对照。以下两组命中不进入问答模型。
    records = []
    for code in ("JW-03", "AI-101"):
        parts = code.split("-")
        # 将表格首列按连字符切开，任一词项相同即进入候选。
        first_column = {line.split("|")[1].strip() for hit in tools.store.chunks()
                        for line in hit["text"].splitlines() if line.startswith("| ")}
        matches = sorted(token for token in first_column if set(parts).intersection(token.split("-")))
        exact = tools.call("lookup_identifier", {"code": code})
        records.append({"code": code, "parts": parts, "split_matches": matches, "exact_hits": exact})
    return records


def run(args):
    results = []
    for case_id in select(args.case, QUESTIONS):
        scenario = "dual_active_conflict" if case_id == "conflict" else "cond_b_code_only"
        with closing(build_store(scenario, hybrid=args.hybrid)) as store:
            tools = Tools(store)
            for mode in ("generic", "tools"):
                trace = run_question(QUESTIONS[case_id], tools, mode=mode, live=args.run)
                trace.update(case_id=case_id, scenario=scenario)
                if case_id == "card" and mode == "tools":
                    trace["identifiers"] = inspect_identifiers(tools)
                    trace["summary"] = "\n".join(
                        f"{r['code']} 拆词后匹配表号或课程号 {', '.join(r['split_matches'])}，"
                        f"按完整代码定位到 {len(r['exact_hits'])} 处原文。" for r in trace["identifiers"])
                results.append(trace)
    return results


if __name__ == "__main__":
    lesson_cli(__file__, configure, run)
