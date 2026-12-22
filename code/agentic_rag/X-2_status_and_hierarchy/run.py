"""实验 X-2。在同一个进程中更新通知，再沿目录树回读宿舍指南。"""
from contextlib import closing
from pathlib import Path
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from campus_pilot.harness import run_question
from campus_pilot.tools import Tools
from shared.lesson import lesson_cli, select
from shared.scenarios import build_store, import_autumn


def configure(parser):
    parser.epilog = "可选 --case status（无需模型）/ dorm"


def switch_snapshot(store):
    started = perf_counter()
    spring, autumn = "notice_2026_spring", "notice_2026_autumn"
    question = "本学期跨院选课最多能选多少学分？"
    tools = Tools(store)
    arguments = {"query": question, "source_type": "term_notice"}
    steps = []

    def inspect():
        begin = perf_counter()
        hits = tools.call("search_campus", arguments)
        call = {"name": "search_campus", "arguments": arguments, "hits": hits,
                "elapsed_ms": round((perf_counter() - begin) * 1000, 3)}
        steps.append({"round": len(steps) + 1, "calls": [call]})
        return {"spring_active_in_db": store.is_active(spring),
                "autumn_active_in_db": store.is_active(autumn),
                "sources": sorted({h["doc_id"] for h in hits}), "hits": hits}

    before = inspect()
    import_autumn(store, refresh=False)  # 故意漏掉最后一步，数据库与检索快照暂时不一致。
    stale = inspect()
    store.refresh_active_snapshot()
    after = inspect()

    # 秋季通知本身也提到旧上限。只能按来源和状态检查，不能搜索「4 学分」判定。
    if not before["spring_active_in_db"] or spring not in before["sources"]:
        raise ValueError("初始状态没有检出春季通知。")
    if stale["spring_active_in_db"] or not stale["autumn_active_in_db"] or spring not in stale["sources"]:
        raise ValueError("未能复现数据库已更新、内存仍保留春季通知的状态。")
    if (not any(h["doc_id"] == autumn and "6 学分" in h["text"] for h in after["hits"])
            or any(h["doc_id"] == spring or h["status"] != "active"
                   or not store.is_active(h["doc_id"], h["version"]) for h in after["hits"])):
        raise ValueError("刷新后仍混入失效文件，或未命中秋季新上限。")

    return {"case_id": "status", "question": question, "mode": "snapshot",
            "stop_reason": "snapshot", "steps": steps,
            "elapsed_ms": round((perf_counter() - started) * 1000, 3),
            "answer": "导入前命中春季通知。只更新数据库后，旧快照仍返回春季通知。"
                      "刷新后命中秋季 6 学分条款，所有候选均为有效版本。",
            "before": before, "stale": stale, "after": after}


def run(args):
    ids = select(args.case, ["status", "dorm"])
    results = []
    if "status" in ids:
        with closing(build_store("spring_only", hybrid=args.hybrid)) as store:
            results.append(switch_snapshot(store))
    if "dorm" in ids:
        question = "平时教学周周三晚上自习到十二点回宿舍，能在宿管小程序报备晚归延时吗？"
        with closing(build_store(hybrid=args.hybrid)) as store:
            tools = Tools(store)
            for mode in ("path_only", "tools"):
                trace = run_question(question, tools, mode=mode, live=args.run)
                trace["case_id"] = "dorm"
                hits = [h for step in trace["steps"] for call in step["calls"] for h in call["hits"]]
                path = next((h["section_path"] for h in hits
                             if h["doc_id"] == "dormitory_guide" and h["section_id"] == "3.2"), "未召回")
                # 直接点读第 3 章和沿第 3.2 节带回章首，都能取得同一段前提，按原文去重。
                guards = list(dict.fromkeys(h["text"] for h in hits
                    if h["doc_id"] == "dormitory_guide" and h["section_id"] == "3"
                    and h["kind"] in ("section", "parent_guard")))
                trace["summary"] = f"第 3.2 节路径为 {path}。读回 {len(guards)} 段父章前提。\n" + "\n".join(guards)
                results.append(trace)
    return results


if __name__ == "__main__":
    lesson_cli(__file__, configure, run)
