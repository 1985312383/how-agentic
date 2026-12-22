"""共享实验入口。默认只读历史记录或本机重算；发起新请求必须指定 --run。"""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import uuid

ROOT = Path(__file__).resolve().parents[1]
RESOURCES = ROOT.parents[1] / "resources" / "agentic_rag"


def select(case, ids):
    if case == "all":
        return list(ids)
    if case not in ids:
        raise ValueError("当前实验可选 " + " / ".join(ids))
    return [case]


def signature(folder, options):
    """题目、提示、程序、语料任一变化，不能把旧回答当成本次结果。"""
    digest = hashlib.sha256()
    digest.update(json.dumps(options, sort_keys=True, default=str).encode())
    for base in dict.fromkeys((ROOT / "shared", ROOT / "campus_pilot", Path(folder))):
        paths = [*base.glob("*.py"), *base.glob("*.json"), *(base / "corpus").glob("*.md")]
        for path in sorted(paths):
            digest.update(path.relative_to(ROOT).as_posix().encode())
            digest.update(path.read_text(encoding="utf-8").encode())
    return digest.hexdigest()


def find_record(folder, options):
    """依次查找单题、整批和旧版固定文件名。只放宽能从结果行中还原的两个筛选条件。"""
    directory = RESOURCES / folder.name / "recorded_cases"
    if not directory.is_dir():
        return None
    variants = [options]
    if options["case"] != "all":
        variants.append(dict(options, case="all"))
    if options.get("command") == "compare" and options.get("mode") in ("single", "minimal", "full"):
        variants += [dict(item, mode="compare") for item in variants]
    for variant in variants:
        path = directory / (signature(folder, variant) + ".json")
        if path.is_file():
            return path
    path = directory / "report.json"
    return path if path.is_file() else None


def load_record(folder, options, bundle=None):
    """一个完整的真实批次可按题号复盘，但绝不复用别的输入参数或程序版本。"""
    if bundle:
        path = Path(bundle)
        if path.is_dir():
            path /= "report.json"
    else:
        path = find_record(folder, options)
        if path is None:
            return None
    report = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(report, dict) or not isinstance(report.get("results"), list)
            or not all(isinstance(row, dict) for row in report["results"])):
        raise ValueError("预录报告中没有可用的 results。")
    recorded = report.get("options", {})
    if (report.get("source") != "live" or not isinstance(recorded, dict)
            or report.get("signature") != signature(folder, recorded)):
        raise ValueError("记录来源、程序、题目或语料不匹配，请用 --run 重跑，或用 --local 看本地演示。")
    rows = report["results"]
    wanted = options.copy()
    if recorded.get("case") == "all" and wanted["case"] != "all":
        rows = [row for row in rows if row.get("case_id") == wanted["case"]]
        wanted["case"] = "all"
    if (recorded.get("command") == "compare" and recorded.get("mode") == "compare"
            and wanted.get("mode") in ("single", "minimal", "full")):
        rows = [row for row in rows if row.get("mode") == wanted["mode"]]
        wanted["mode"] = "compare"
    if not rows or wanted != recorded:
        raise ValueError("预录题目或参数不匹配，请用 --run 重跑，或用 --local 看本地演示。")
    for row in rows:
        row["source"] = "recorded"
    return rows


def report_dir(folder, output):
    path = output or folder / "results" / (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6])
    path = path.resolve()
    if path.is_relative_to(RESOURCES.resolve()):
        raise ValueError("请将新结果保存在预录资源目录之外。")
    path.mkdir(parents=True, exist_ok=False)
    return path


def save_report(path, folder, options, results, source):
    report = dict(source=source, options=options, signature=signature(folder, options), results=results)
    content = json.dumps(report, ensure_ascii=False, indent=2, default=str)
    key = os.getenv("LLM_API_KEY")
    if key:
        content = content.replace(json.dumps(key, ensure_ascii=False)[1:-1], "[REDACTED]")
    (path / "report.json").write_text(content, encoding="utf-8")


def present(results):
    for row in results:
        title = row.get("title") or row.get("question", "")
        print(f"\n[{row.get('case_id', '')} · {row.get('mode', '本地检查')}] {title}")
        if row.get("summary"):
            print(row["summary"])
        for step in row.get("steps", []):
            calls = [call["name"] + " " + json.dumps(call["arguments"], ensure_ascii=False)
                     for call in step["calls"]]
            print(f"  第 {step['round']} 轮  {' + '.join(calls) or '拦截重复查询'}"
                  f"  卡片变更 {step.get('changed_cards', '—')}  缺口 {', '.join(step.get('open_gaps', [])) or '—'}")
            for call in step["calls"]:
                if call.get("error"):
                    print(f"  {call['name']} · {call['error']}")
            if step.get("verdict") == "navigation":
                print(f"  目录导航 · 未调用建卡模型，连续无增量计数保持 {step['stagnant_steps']}")
            if step.get("removed") or step.get("rejected"):
                print("  移除", step.get("removed", []), "过滤", step.get("rejected", []))
        if "answer" in row:
            print(row["answer"])
        if "usage" in row:
            usage = row["usage"]
            print(f"{row.get('stop_reason')} · {row['elapsed_ms']:.1f} ms · "
                  f"模型调用 {usage['calls']} · 模拟调用 {usage['simulated_calls']} · "
                  f"服务报告 {usage['input_tokens']} + {usage['output_tokens']} tokens，未知 {usage['unknown']} 次")
        if row.get("metrics"):
            metrics = row["metrics"]
            if row["mode"] != "replay":
                print(f"标准依据召回 {metrics['recalled']}/{metrics['expected']}")
            if row["mode"] not in ("single", "minimal"):
                print(f"标准依据入卡 {metrics['covered']}/{metrics['expected']}，缺少 {metrics['missing']}")


def lesson_cli(filename, configure, run):
    folder = Path(filename).resolve().parent
    parser = argparse.ArgumentParser(description=folder.name + " · 默认离线，--run 才联网调用模型")
    parser.add_argument("--run", action="store_true", help="使用已配置的真实模型，可能产生费用")
    parser.add_argument("--local", action="store_true", help="跳过预录记录，执行本地规则演示")
    parser.add_argument("--lexical-only", action="store_true", help="实时运行时也只使用本地 BM25")
    parser.add_argument("--output", type=Path, help="新建结果目录")
    parser.add_argument("--bundle", type=Path, help="显式指定历史 report.json 或所在目录")
    parser.add_argument("--case", default="all")
    configure(parser)
    args = parser.parse_args()
    if sum(map(bool, (args.bundle, args.run, args.local))) > 1 or (args.bundle and getattr(args, "baseline", None)):
        parser.error("--bundle、--run、--local 互斥，比较基线时须重新运行。")
    options = {k: v for k, v in vars(args).items() if k not in ("bundle", "run", "local", "output", "baseline")}
    args.hybrid = args.run and not args.lexical_only
    try:
        fresh = args.run or args.local or getattr(args, "baseline", None)
        records = None if fresh else load_record(folder, options, args.bundle)
        source = "recorded" if records is not None else ("live" if args.run else "demo")
        print({"demo": "本地演示 · 真实语料与词项检索，规划/生成使用教学规则，不代表模型实测。",
               "recorded": "预录复盘 · 显示历史运行的账单，本次没有调用模型。",
               "live": "实时运行 · 使用模型接口。"}[source])
        path = report_dir(folder, args.output)
        results = records if records is not None else run(args)
        save_report(path, folder, options, results, source)
        present(results)
        print("\n完整轨迹", path / "report.json")
    except (ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))
