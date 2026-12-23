"""X.5 知禾运行诊断与标准证据注入重放入口。Web 界面、三方案对比与 X-6 回归体检共用本模块。"""
from contextlib import closing
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parent))

from campus_pilot.harness import LoopState, finalize_with_on_demand_check, run_question, trace
from campus_pilot.scratchpad import EvidenceCard, uncited_claims
from campus_pilot.tools import Tools
from shared.lesson import lesson_cli, select
from shared.model_client import ModelClient
from shared.scenarios import build_store


def _cases():
    return json.loads((HERE / "cases.json").read_text(encoding="utf-8"))


def list_cases():
    return [{k: row[k] for k in ("id", "title", "question")} for row in _cases()]


def gold_cards(store, case, *, core_only=False):
    cards = []
    for i, ref in enumerate(case["gold_cards"], 1):
        hit = store.snapshot.sections[ref["doc"]][ref["section"]]
        f_key = ref.get("core_from") if core_only and ref.get("core_from") else ref["from"]
        t_key = ref.get("core_to") if core_only and ref.get("core_to") else ref["to"]
        start = hit["text"].index(f_key)
        end = hit["text"].index(t_key, start) + len(t_key)
        card = EvidenceCard.from_hit(hit, hit["text"][start:end], ref.get("role", "primary_rule"), ref["label"])
        card.card_id = f"C{i}"
        cards.append(card)
    return cards


def replay_with_gold_cards(question, gold_cards_list, config):
    state = LoopState(ModelClient(config.get("live", False), config.get("settings")))
    state.route = "replay"
    state.stop_reason = "gold_evidence"
    for card in gold_cards_list:
        state.scratchpad.add_unique_card(card if isinstance(card, EvidenceCard) else EvidenceCard(**card))
    # 资料库原本未收录的缺口（如国家奖学金资格）在理想检索下依然存在，重放须保留该核验触发信号
    state.scratchpad.open_gaps = list(config.get("open_gaps", []))
    answer = finalize_with_on_demand_check(question, state)
    return trace(question, state, "replay", answer)


def spans_cover(target, spans):
    """按原文字符区间覆盖判定召回，兼容子片段、章节全文与表格前缀区间。"""
    cursor = target.start
    for h in sorted(spans, key=lambda s: s["start"]):
        if h["doc_id"] == target.doc_id and h["version"] == target.version and h["start"] <= cursor < h["end"]:
            cursor = h["end"]
    return cursor >= target.end


def diagnose(result, gold):
    raw = [hit for step in result["steps"] for call in step["calls"] for hit in call["hits"]]
    raw += [dict(span, doc_id=hit["doc_id"], version=hit["version"]) for hit in raw for span in hit.get("prefix_spans", [])]
    cards = result["cards"]
    missing = [c.applicability for c in gold if not spans_cover(c, cards)]
    check = result["mode"] not in ("single", "minimal")
    return dict(
        expected=len(gold),
        covered=len(gold) - len(missing) if check else None,
        missing=missing if check else [],
        recalled=sum(spans_cover(c, raw) for c in gold),
        uncited=uncited_claims(result["answer"], {c["card_id"] for c in cards}) if check else [],
    )


def execute(case_id=None, question=None, mode="full", live=False, hybrid=False, data_dir=None, settings=None, *, local=False, progress=None):
    case = next((c for c in _cases() if c["id"] == case_id), None)
    if case_id and not case:
        raise ValueError("未知的体检题编号。")
    if case and question and question.strip() != case["question"]:
        case = None
    question = (question or (case and case["question"]) or "").strip()
    if not question:
        raise ValueError("请输入校园问题或选择一道预置体检题。")
    if not case and (mode == "replay" or not live):
        raise ValueError("自定义提问与实时推理请先在设置中开启「实时模型」；标准重放仅适用于五道体检题。")
    if mode not in ("single", "minimal", "full", "compare", "replay"):
        raise ValueError("未知的问答方案。")

    modes = ("single", "minimal", "full") if mode == "compare" else [mode]
    results = []
    with closing(build_store(data_dir=data_dir, hybrid=hybrid and mode != "replay")) as store:
        gold_full = gold_cards(store, case) if case else []
        gold_core = gold_cards(store, case, core_only=True) if case else []
        for variant in modes:
            if variant == "replay":
                row = replay_with_gold_cards(question, gold_full, dict(live=live, settings=settings, open_gaps=case.get("open_gaps", [])))
            elif variant == "minimal":
                with closing(build_store("all_raw_unfiltered", hybrid=hybrid)) as raw:
                    row = run_question(question, Tools(raw), mode=variant, live=live, settings=settings, progress=progress)
            else:
                row = run_question(question, Tools(store), mode=variant, live=live, settings=settings, progress=progress)
            row.update(
                case_id=case["id"] if case else None,
                metrics=diagnose(row, gold_core),
                retrieval="none" if variant == "replay" else ("hybrid" if hybrid else "lexical"),
            )
            results.append(row)
    return {"results": results}


def configure(parser):
    parser.add_argument("command", choices=("compare", "replay"))
    parser.add_argument("--mode", choices=("compare", "single", "minimal", "full"), default="compare", help="compare 默认对照三种方案")
    parser.epilog = "五道体检题：" + " / ".join(c["id"] for c in list_cases())


def run(args):
    results = []
    for case_id in select(args.case, [c["id"] for c in list_cases()]):
        mode = "replay" if args.command == "replay" else args.mode
        results.extend(execute(case_id=case_id, mode=mode, live=args.run, hybrid=args.hybrid, local=True)["results"])
    return results


if __name__ == "__main__":
    lesson_cli(__file__, configure, run)
