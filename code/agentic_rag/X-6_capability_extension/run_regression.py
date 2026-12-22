"""实验 X-6。共用知禾诊断面板的五题与标准卡，逐题回看改造前后的差异。"""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from campus_pilot.inspector import execute, list_cases
from shared.lesson import lesson_cli, select


def configure(parser):
    parser.add_argument("--baseline", type=Path, help="改造前的结果目录或 report.json")
    parser.epilog = "可选 --case jw03 / dorm / ai101 / gpa / scholarship"


def read_baseline(args, selected):
    path = args.baseline
    report = json.loads((path / "report.json" if path.is_dir() else path).read_text(encoding="utf-8"))
    if report.get("source") != ("live" if args.run else "demo"):
        raise ValueError("请分别比较两次实时运行或两次本地演示，不能混用。")
    if args.run and report.get("options", {}).get("lexical_only") != args.lexical_only:
        raise ValueError("两次运行请使用相同的检索方式。")
    rows = {r.get("case_id"): r for r in report.get("results", [])}
    for key in selected:
        if (key not in rows or rows[key].get("question") != selected[key] or rows[key].get("mode") != "full"
                or not {"metrics", "usage", "steps", "model", "answer", "elapsed_ms"} <= rows[key].keys()):
            raise ValueError(f"改造前的报告缺少同题完整知禾轨迹 {key}。")
    return rows


def measurements(row):
    usage, metrics = row["usage"], row["metrics"]
    names = [c["name"] for step in row["steps"] for c in step["calls"]]
    return {"covered": metrics["covered"], "expected": metrics["expected"],
            "missing": metrics["missing"], "uncited": metrics["uncited"],
            "calls": usage["calls"], "simulated_calls": usage["simulated_calls"],
            "tokens": None if usage["unknown"] else usage["input_tokens"] + usage["output_tokens"],
            "elapsed_ms": row["elapsed_ms"], "table_calls": names.count("query_structured_table")}


def compare(row, old):
    key = row["case_id"]
    current = measurements(row)
    warnings = []
    if key in ("jw03", "dorm", "ai101") and current["table_calls"]:
        warnings.append("纯文字条文题调用了查表工具")
    if key == "jw03" and (row["route"] != "single_step" or row.get("route_upgrade")
                           or current["calls"] + current["simulated_calls"] > 2):
        warnings.append("未按单步快查完成")
    if current["uncited"]:
        warnings.append("有断言缺少有效引用")
    summary = f"查表 {current['table_calls']} 次。"
    if old:
        if old["model"] != row["model"]:
            raise ValueError("前后使用的模型不同，请选择相同模型的基线。")
        before = measurements(old)
        if before["expected"] != current["expected"]:
            raise ValueError("前后标准证据数量不同，请核对体检题集。")
        if current["covered"] < before["covered"]:
            warnings.append("标准证据覆盖下降")
        count = "calls" if row["source"] == "live" else "simulated_calls"
        if key == "jw03" and current[count] != before[count]:
            warnings.append("快查题调用次数变化")
        summary += (f"改造前 → 改造后，入卡 {before['covered']} → {current['covered']}，"
                    f"{'模型' if count == 'calls' else '模拟'}调用 {before[count]} → {current[count]}，"
                    f"耗时 {before['elapsed_ms']:.1f} → {current['elapsed_ms']:.1f} ms。")
        if row["source"] == "live":
            tokens = ["未知" if item["tokens"] is None else str(item["tokens"]) for item in (before, current)]
            summary += f"服务报告 Token {tokens[0]} → {tokens[1]}。"
        row["baseline"] = {"measurements": before, "answer": old["answer"]}
    row.update(measurements=current, warnings=warnings,
               summary=summary + ("请复核：" + "、".join(warnings) if warnings else "请对照原文复核答案。"))


def run(args):
    questions = {item["id"]: item["question"] for item in list_cases()}
    selected = {k: questions[k] for k in select(args.case, questions)}
    baseline = read_baseline(args, selected) if args.baseline else {}
    results = []
    for key in selected:
        row, = execute(case_id=key, mode="full", live=args.run, hybrid=args.hybrid, local=True)["results"]
        row["case_id"] = key
        compare(row, baseline.get(key))
        results.append(row)
    return results


if __name__ == "__main__":
    lesson_cli(__file__, configure, run)
