"""共享实验命令行入口：默认使用本地检索与教学规则演示，传入 --run 调用真实语言模型。"""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import uuid

ROOT = Path(__file__).resolve().parents[1]


def select(case, ids):
    if case == "all":
        return list(ids)
    if case not in ids:
        raise ValueError("当前实验可选 --case " + " / ".join(ids))
    return [case]


def load_bundle(bundle, case="all"):
    """读取已保存的 report.json 或结果目录，支持按 --case 过滤单题。"""
    path = Path(bundle)
    if path.is_dir():
        path /= "report.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    rows = report.get("results") if isinstance(report, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError("轨迹文件中没有可用的 results 记录。")
    if case != "all":
        rows = [row for row in rows if row.get("case_id") == case]
        if not rows:
            raise ValueError(f"指定的轨迹文件中未包含题号 {case}。")
    return rows, report.get("source", "recorded")


def report_dir(folder, output):
    path = output or folder / "results" / (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6])
    path = Path(path).resolve()
    path.mkdir(parents=True, exist_ok=False)
    return path


def save_report(path, options, results, source):
    content = json.dumps(dict(source=source, options=options, results=results), ensure_ascii=False, indent=2, default=str)
    key = os.getenv("LLM_API_KEY", "").strip()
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
            calls = [c["name"] + " " + json.dumps(c["arguments"], ensure_ascii=False) for c in step["calls"]]
            print(
                f"  第 {step['round']} 轮  {' + '.join(calls) or '拦截重复查询'}"
                f"  卡片变更 {step.get('changed_cards', '—')}  缺口 {', '.join(step.get('open_gaps', [])) or '—'}"
            )
            for call in step["calls"]:
                if call.get("error"):
                    print(f"  {call['name']} · {call['error']}")
            if step.get("verdict") == "navigation":
                print(f"  目录导航 · 跳过建卡模型调用，无增量计数保持 {step['stagnant_steps']}")
            if step.get("removed") or step.get("rejected"):
                print("  移除", step.get("removed", []), "过滤", step.get("rejected", []))
        if "answer" in row:
            print(row["answer"])
        if usage := row.get("usage"):
            print(
                f"{row.get('stop_reason')} · {row['elapsed_ms']:.1f} ms · "
                f"模型调用 {usage['calls']} · 模拟调用 {usage['simulated_calls']} · "
                f"Tokens {usage['input_tokens']} + {usage['output_tokens']}"
            )
        if metrics := row.get("metrics"):
            if row["mode"] != "replay":
                print(f"标准依据召回 {metrics['recalled']}/{metrics['expected']}")
            if row["mode"] not in ("single", "minimal"):
                print(f"标准依据入卡 {metrics['covered']}/{metrics['expected']}，缺失 {metrics['missing']}")


def lesson_cli(filename, configure, run):
    folder = Path(filename).resolve().parent
    parser = argparse.ArgumentParser(description=folder.name + " · 默认离线演示，传入 --run 调用实时模型")
    parser.add_argument("--run", action="store_true", help="调用已配置的实时语言模型")
    parser.add_argument("--local", action="store_true", help="执行本地检索与教学规则演示（默认）")
    parser.add_argument("--lexical-only", action="store_true", help="仅使用本地 BM25，跳过向量嵌入与重排模型")
    parser.add_argument("--output", type=Path, help="指定输出目录保存 report.json")
    parser.add_argument("--bundle", type=Path, help="读取已保存的 report.json 或其所在目录复盘")
    parser.add_argument("--case", default="all")
    configure(parser)
    args = parser.parse_args()
    if args.bundle and (args.run or args.local or getattr(args, "baseline", None)):
        parser.error("--bundle 仅用于读取已有结果，不能与 --run、--local 或 --baseline 同时使用。")
    options = {k: v for k, v in vars(args).items() if k not in ("bundle", "run", "local", "output", "baseline")}
    args.hybrid = args.run and not args.lexical_only
    try:
        if args.bundle:
            results, source = load_bundle(args.bundle, args.case)
            print("历史轨迹复盘 · 本次未发起模型请求。")
            present(results)
            return
        source = "live" if args.run else "demo"
        print("实时模型运行 · 正在调用配置的模型接口…" if args.run else "本地离线演示 · 真实语料检索 + 教学规则模拟决策。")
        path = report_dir(folder, args.output)
        results = run(args)
        save_report(path, options, results, source)
        present(results)
        print("\n完整轨迹已保存至", path / "report.json")
    except (ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))
