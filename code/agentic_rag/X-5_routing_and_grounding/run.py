"""实验 X-5。控制路由、停止阈值与回答核验，逐题比较开销。"""
from contextlib import closing
from dataclasses import asdict
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from campus_pilot.harness import run_question, verify_draft
from campus_pilot.inspector import list_cases
from campus_pilot.scratchpad import EvidenceCard
from campus_pilot.tools import Tools
from shared.lesson import lesson_cli, select
from shared.scenarios import build_store


POLICIES = ("literal", "always", "on_demand")


def configure(parser):
    parser.add_argument("--part", choices=("routing", "grounding", "stopping"),
                        help="入口路由、停止与核验，或只比较停止阈值")
    parser.add_argument("--force-route", choices=("single_step", "multi_step"),
                        help="只运行指定首轮入口，单步仍可携带已有状态升级")
    parser.add_argument("--empty-first", action="store_true",
                        help="配合 --case ai101 --force-route single_step，模拟首轮检索无命中")
    parser.add_argument("--verification", choices=POLICIES, help="只运行一种草稿核验策略")
    parser.add_argument("--stagnant-limit", choices=range(1, 7), type=int,
                        help="指定连续无增量停止阈值，默认对比 2 与 4")
    parser.epilog = "可选 --case hello / jw03 / ai101 / scholarship / interval / unsupported / uncited / bound"


class EmptyFirstSearch(Tools):
    """仅用于演示单步零命中后的状态继承。后续检索全部走原工具。"""
    empty = True

    def call(self, name, args):
        if self.empty and name == "search_campus":
            self.empty = False
            return []
        return super().call(name, args)


def compare_routes(case_id, question, tools, args):
    policies = [("full", args.force_route)] if args.force_route else [
        ("full", "multi_step"), ("locked", "single_step"), ("full", None)]
    # 自动路由通常直接把缓考题分到多步。额外模拟一次入口误判，观察单步怎样复用已有状态。
    if case_id == "ai101" and not args.force_route:
        policies.append(("full", "single_step"))
    for mode, route in policies:
        trace = run_question(question, tools, mode=mode, force_route=route, live=args.run)
        trace.update(forced_route=route, empty_first=args.empty_first)
        if upgrade := trace.get("route_upgrade"):
            trace["summary"] = (f"升级时复用 {len(upgrade['cards'])} 张卡、{len(upgrade['tried'])} 条已查记录，"
                                f"剩余缺口 {upgrade['open_gaps']}，无增量计数 "
                                f"{upgrade['stagnant_before']} → {upgrade['stagnant_after']}。")
        else:
            trace["summary"] = "本次没有从单步升级到多步。"
        condition = "模拟首轮无命中" if args.empty_first else ("锁定单步" if mode == "locked" else route or "自动")
        trace["summary"] = f"{condition} · 入口 {trace['route']}。{trace['summary']}"
        yield trace


def compare_stops(question, tools, args):
    limits = (args.stagnant_limit,) if args.stagnant_limit else (2, 4)
    for limit in limits:
        trace = run_question(question, tools, force_route="multi_step", live=args.run,
                             stagnant_limit=limit)
        trace["stagnant_limit"] = limit
        changes = [step["changed_cards"] for step in trace["steps"]]
        trace["summary"] = f"停止阈值 {limit}，逐轮卡片变更数 {changes}。"
        yield trace


def compare_verifiers(case, tools, args):
    # 原文按版本定位，三种核验方式拿到相同的一张卡和同一份草稿。
    ref = {"doc_id": "academic_handbook", "section_id": case["section_id"]}
    section = next(h for h in tools.call("read_section", ref) if h["kind"] == "section")
    card = EvidenceCard.from_hit(section, case["excerpt"], "primary_rule", "青禾大学本科生")
    card.card_id = "C1"
    for policy in (args.verification,) if args.verification else POLICIES:
        trace = verify_draft(case["question"], [asdict(card)], case["draft"], list(case["open_gaps"]),
                             verification=policy, live=args.run)
        check = trace["verification"]
        reasons = "、".join(check["reasons"]) or ("草稿数字均可找到" if policy == "literal" else "无风险信号")
        trace.update(policy=policy, summary=(f"{policy} · {case['observe']}\n草稿为 {case['draft']}\n"
                                            f"二次核验{'触发' if check['triggered'] else '未触发'}，{reasons}。"))
        yield trace


def run(args):
    if args.empty_first and (args.case != "ai101" or args.force_route != "single_step"):
        raise ValueError("--empty-first 请配合 --case ai101 --force-route single_step 使用。")
    data = Path(__file__).with_name("verification_cases.json")
    drafts = json.loads(data.read_text(encoding="utf-8"))
    questions = {c["id"]: c["question"] for c in list_cases()}
    questions["hello"] = "你好，请问你能帮我查哪些学校资料？"
    ids = []
    if args.part in (None, "routing") and not (args.verification or args.stagnant_limit):
        ids.extend(["hello", "jw03", "ai101"])
    if args.part in (None, "grounding", "stopping") and not (args.force_route or args.verification):
        ids.append("scholarship")
    if args.part in (None, "grounding") and not (args.force_route or args.stagnant_limit):
        ids.extend(drafts)
    if not ids:
        raise ValueError("请分别运行路由、停止阈值或核验策略实验，避免混用不同组的参数。")
    selected = select(args.case, ids)
    results = []
    with closing(build_store(hybrid=args.hybrid and any(k not in drafts for k in selected))) as store:
        tools = EmptyFirstSearch(store) if args.empty_first else Tools(store)
        for case_id in selected:
            if case_id in drafts:
                rows = compare_verifiers(drafts[case_id], tools, args)
            elif case_id == "scholarship":
                rows = compare_stops(questions[case_id], tools, args)
            else:
                rows = compare_routes(case_id, questions[case_id], tools, args)
            for trace in rows:
                trace["case_id"] = case_id
                results.append(trace)
    return results


if __name__ == "__main__":
    lesson_cli(__file__, configure, run)
