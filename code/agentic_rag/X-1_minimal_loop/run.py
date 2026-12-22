"""实验 X-1。在未经状态筛选的 420 字符切片上运行最小循环。"""
from contextlib import closing
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from campus_pilot.harness import run_question
from campus_pilot.tools import Tools
from shared.lesson import lesson_cli, select
from shared.scenarios import build_store


QUESTIONS = {
    "credits": "本学期跨院选课最多能选多少学分？",
    "dorm": "平时教学周周三晚上自习到十二点回宿舍，能在宿管小程序报备晚归延时吗？",
    "ai101": "我这学期选的《人工智能导论》，期末万一发烧去不了考场，最晚提前多久申请、找谁审批？",
    "scholarship": "我上学期缓考获批，这学期缓考考了 90 分记多少分？还能不能参评国家奖学金？",
}


def configure(parser):
    parser.epilog = "可选 --case " + " / ".join(QUESTIONS)


def inspect_window(store, steps):
    """直接查索引里的切片。文本中另有其他线索，丢了章首也可能答对。"""
    doc_id = "dormitory_guide"
    body = store.get_text(doc_id)
    guard = body.index("**本章适用前提说明**")
    guard_end = body.index("\n", guard)
    start = body.index("### 3.2 ")
    end = len(body[:body.index("### 3.3 ", start)].rstrip())
    windows = [[hit["start"], hit["end"]] for hit in store.chunks()
               if hit["doc_id"] == doc_id and hit["start"] <= start and hit["end"] >= end]
    recalled = any(h["doc_id"] == doc_id and h["start"] <= guard and h["end"] >= guard_end
                   for step in steps for call in step["calls"] for h in call["hits"])
    return {"distance": start - guard_end, "guard": [guard, guard_end],
            "section": [start, end], "complete_windows": windows, "guard_recalled": recalled}


def run(args):
    ids = select(args.case, QUESTIONS)
    results = []
    with closing(build_store("all_raw_unfiltered", hybrid=args.hybrid)) as store:
        for case_id in ids:
            trace = run_question(QUESTIONS[case_id], Tools(store), live=args.run, mode="minimal")
            trace["case_id"] = case_id
            if case_id == "dorm":
                window = inspect_window(store, trace["steps"])
                trace["window"] = window
                trace["summary"] = (f"章首前提末尾到 3.2 节相隔 {window['distance']} 字符，"
                                    f"完整覆盖该节的切片为 {window['complete_windows']}。"
                                    f"本次{'另有' if window['guard_recalled'] else '没有'}切片召回完整章首说明。")
            results.append(trace)
    return results


if __name__ == "__main__":
    lesson_cli(__file__, configure, run)
