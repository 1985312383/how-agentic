"""从本章目录运行 python -B -m unittest test_lessons。只使用本机语料和内存库。"""
import argparse
from copy import deepcopy
import io
import json
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import urllib.error

from campus_pilot.harness import LoopState, advance, parse_calls, route_query_complexity, run_agentic_rag_loop, run_question
from campus_pilot.index_store import upsert_document
from campus_pilot.inspector import execute, list_cases
from campus_pilot.scratchpad import (
    EvidenceCard,
    EvidenceScratchpad,
    evaluate_and_correct_hits,
    internal_retry,
    uncited_claims,
)
from campus_pilot.tools import _TOOLS, ToolError, Tools
from shared.lesson import load_bundle, save_report
from shared.model_client import configuration, parse_json_object
from shared.scenarios import build_store, import_autumn


def lesson(number, *flags):
    """调用实验自身的参数定义和运行函数，跳过报告落盘。"""
    entry = next(Path(__file__).parent.glob(f"X-{number}_*/run.py"))
    with patch.object(sys, "path", sys.path.copy()):
        script = runpy.run_path(str(entry))
    parser = argparse.ArgumentParser()
    parser.set_defaults(run=False, hybrid=False)
    parser.add_argument("--case", default="all")
    script["configure"](parser)
    return script["run"](parser.parse_args(flags))


class TestLessons(unittest.TestCase):
    def store(self, scenario="cond_b_code_only"):
        store = build_store(scenario)
        self.addCleanup(store.close)
        return store

    def test_minimal_loop_final_generation(self):
        row, = lesson(1, "--case", "scholarship")
        self.assertEqual(row["stop_reason"], "step_limit")
        self.assertEqual(len(row["steps"]), 6)
        self.assertEqual(row["events"][-1]["stage"], "无工具收尾")
        self.assertEqual(row["usage"]["simulated_calls"], 7)

    def test_minimal_top_four(self):
        credit, dorm, course, _ = lesson(1)
        notices = credit["steps"][0]["calls"][0]["hits"][:2]
        self.assertEqual({h["doc_id"] for h in notices}, {"notice_2026_spring", "notice_2026_autumn"})
        hits = dorm["steps"][0]["calls"][0]["hits"]
        self.assertTrue(any("### 3.2 " in h["text"] and "00:30" in h["text"] for h in hits))
        self.assertFalse(dorm["window"]["guard_recalled"])
        self.assertGreater(dorm["window"]["distance"], 2000)
        self.assertTrue(any(h["doc_id"] == "staff_attendance_rules" for h in course["steps"][0]["calls"][0]["hits"]))
        self.assertEqual(course["steps"][-1]["calls"][0]["hits"][0]["doc_id"], "academic_handbook")

    def test_model_request_without_tools_after_six_rounds_and_http_fallback(self):
        requests = []

        def respond(request, timeout):
            self.assertEqual(request.get_header("User-agent"), "CampusPilot/1.0")
            body = json.loads(request.data)
            requests.append(body)
            call = {"id": f"step-{len(requests)}", "function": {"name": "search_campus", "arguments": json.dumps({"query": "缓考"})}}
            if "tools" in body:
                message, reason = {"tool_calls": [call]}, "tool_calls"
            else:
                message, reason = {"content": "<think>先核对历史</think>无法确认评奖资格。"}, "stop"
            data = {"choices": [{"finish_reason": reason, "message": message}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
            return io.BytesIO(json.dumps(data).encode())

        # 支持局域网 HTTP 网关地址与自动剥离末尾 /chat/completions
        base, model, _ = configuration({"base_url": "http://192.168.1.20:11434/v1/chat/completions", "model": "qwen", "api_key": "test-key"})
        self.assertEqual(base, "http://192.168.1.20:11434/v1")
        self.assertEqual(model, "qwen")

        settings = {"model": "test", "base_url": "http://192.168.1.20:11434/v1", "api_key": "test-key"}
        with patch("shared.model_client.urllib.request.build_opener") as opener:
            opener.return_value.open.side_effect = respond
            row = run_question("缓考影响评奖吗？", Tools(self.store("all_raw_unfiltered")), mode="minimal", live=True, settings=settings)
        self.assertEqual([bool(req.get("tools")) for req in requests], [True] * 6 + [False])
        self.assertEqual(sum(m["role"] == "tool" for m in requests[-1]["messages"]), 6)
        self.assertEqual(row["answer"], "无法确认评奖资格。")
        self.assertEqual(row["usage"]["input_tokens"], 70)
        self.assertNotIn("test-key", json.dumps(row))

    def test_live_json_extraction_and_fuzzy_verbatim_span(self):
        # 兼容推理模型的 <think> 块与前后说明包裹的 JSON
        wrapped = '<think>思考过程</think>\n好的，结果如下：\n```json\n{"verdict": "correct", "cards": [], "gaps": []}\n```\n请查收。'
        self.assertEqual(parse_json_object(wrapped)["verdict"], "correct")

        # 实时模型漏抄 Markdown 粗体符号或使用段内省略号时，仍可精确定位回原文连续坐标区间
        store = self.store()
        text = store.get_text("academic_handbook")
        sec43 = store.snapshot.sections["academic_handbook"]["4.3"]
        stripped_quote = "专业核心课（含公共必修课与专业选修课）：最晚须于该科开考前 48 小时提交二级甲等及以上医院或校医院出具的正式诊断证明"
        card = EvidenceCard.from_hit(sec43, stripped_quote, "primary_rule", "本科生", allow_fuzzy=True)
        self.assertIn("**48 小时**", card.excerpt)
        self.assertEqual(text[card.start:card.end], card.excerpt)

        ellipsis_quote = "专业核心课（含公共必修课与专业选修课）……两级核准后方可生效。"
        card2 = EvidenceCard.from_hit(sec43, ellipsis_quote, "primary_rule", "本科生", allow_fuzzy=True)
        self.assertEqual(text[card2.start:card2.end], card2.excerpt)
        self.assertTrue(card2.excerpt.endswith("两级核准后方可生效。"))

        # 保存与按题号复盘 bundle
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            save_report(p, {"case": "all"}, [{"case_id": "gpa", "question": "q", "answer": "a"}], "demo")
            rows, src = load_bundle(p, "gpa")
            self.assertEqual((len(rows), src), (1, "demo"))

        # 同一候选小节被模型拆成多条同角色段落时，自动合并为 1 张连续原文卡片，且含缺口时 verdict 归一为 ambiguous
        class SplitSectionLLM:
            live = True

            def complete(self, *args, **kwargs):
                payload = {
                    "verdict": "correct",
                    "cards": [
                        {"index": 0, "quote": "1. **通识选修课**：最晚须于该科开考前 **24 小时**", "role": "primary_rule", "scope": "本科生"},
                        {"index": 0, "quote": "2. **专业核心课（含公共必修课与专业选修课）**：最晚须于该科开考前 **48 小时**", "role": "primary_rule", "scope": "本科生"},
                    ],
                    "gaps": ["待查课程类别"],
                    "rejected": [],
                    "obsolete": [],
                    "fallback": None,
                }
                return {"content": json.dumps(payload, ensure_ascii=False)}

        delta = evaluate_and_correct_hits("缓考", [sec43], [], scratchpad=EvidenceScratchpad(), client=SplitSectionLLM())
        self.assertEqual(len(delta["usable"]), 1)
        self.assertIn("24 小时", delta["usable"][0].excerpt)
        self.assertIn("48 小时", delta["usable"][0].excerpt)
        self.assertEqual(delta["verdict"], "ambiguous")

    def test_old_snapshot_and_online_refresh(self):
        store = self.store("spring_only")
        query = "本学期跨院选课最多能选多少学分？"
        spring, autumn = "notice_2026_spring", "notice_2026_autumn"

        def sources():
            hits = store.search_campus(query, source_type="term_notice")
            return {h["doc_id"] for h in hits}

        self.assertEqual(sources(), {spring})
        import_autumn(store, refresh=False)
        self.assertFalse(store.is_active(spring))
        self.assertEqual(sources(), {spring})
        store.refresh_active_snapshot()
        self.assertEqual(sources(), {autumn})
        self.assertTrue(store.is_active(autumn))
        self.assertIn("4 学分", store.get_text(autumn))

    def test_parent_guard_and_original_offsets(self):
        raw = self.store("all_raw_unfiltered")
        doc = "dormitory_guide"
        text = raw.get_text(doc)
        a, b = text.index("### 3.2 "), text.index("### 3.3 ")
        self.assertTrue(any(h["doc_id"] == doc and h["start"] <= a and b <= h["end"] and "本章适用前提" not in h["text"] for h in raw.chunks()))
        hits = Tools(self.store()).call("read_section", {"doc_id": doc, "section_id": "3.2"})
        guard = next(h for h in hits if h["kind"] == "parent_guard")
        self.assertIn("寒假、暑假", guard["text"])
        for h in hits:
            self.assertEqual(text[h["start"]:h["end"]], h["text"])
            self.assertNotIn("### 3.1 ", h["text"])

    def test_outline_navigation_and_section_path_in_observations(self):
        tools = Tools(self.store())
        doc = "dormitory_guide"
        stages = []

        def call(name, **args):
            return {"tool_calls": [{"function": dict(name=name, arguments=json.dumps(args))}]}

        def respond(stage, messages, **kwargs):
            stages.append(stage)
            data = json.loads(messages[-1]["content"])
            if stage == "规划":
                if not data["tried"]:
                    return call("search_campus", query="晚归门禁延时报备", top_k=1, source_type=None)
                if len(data["tried"]) == 1:
                    # 验证 observations 完整携带了 section_path，让真实规划器能看到第 3 章寒暑假路径提示
                    sec_obs = data["observations"][-1]["sections"][0]
                    self.assertIn("寒暑假集中留校住宿管理", sec_obs["section_path"])
                    return call("read_section", doc_id=doc, outline_only=True)
                if data["evidence"]:
                    return {"content": "STOP"}
                outline = data["observations"][-1]["outline"]
                self.assertIn("3.2", [entry["section_id"] for entry in outline])
                return call("read_section", doc_id=doc, section_id="3.2")
            if stage == "评估建卡":
                self.assertTrue(data["candidates"])
                if len(data["tried"]) == 1:
                    result = dict(verdict="ambiguous", cards=[], gaps=["核实适用前提"], fallback=None)
                else:
                    self.assertEqual(data["gaps"], ["核实适用前提"])
                    self.assertEqual(data["candidates"][1]["section_id"], "3")
                    card = dict(index=1, quote="不开放小程序晚归报备", role="primary_rule")
                    result = dict(verdict="correct", cards=[card], gaps=[])
                return {"content": "```json\n" + json.dumps(result) + "\n```"}
            self.assertEqual(stage, "生成")
            return {"content": "平时不开放小程序晚归报备。[C1]"}

        state = LoopState(Mock(live=True, complete=respond))
        answer = run_agentic_rag_loop("平时能晚归报备吗？", tools, {}, state)
        self.assertEqual(answer, "平时不开放小程序晚归报备[C1]。")
        self.assertEqual([s["stagnant_steps"] for s in state.steps], [1, 1, 0])
        self.assertEqual(state.steps[1]["verdict"], "navigation")
        self.assertEqual(stages, ["规划", "评估建卡", "规划", "规划", "评估建卡", "生成"])

    def test_tool_errors_are_observations_and_repeat_is_bounded(self):
        state = LoopState(Mock(live=True))
        tools = Tools(self.store())
        doc = "dormitory_guide"
        incomplete = dict(name="read_section", arguments=json.dumps(dict(doc_id=doc)))
        failed, = parse_calls({"tool_calls": [{"function": incomplete}]}, tools.schemas())
        self.assertIn("outline_only", failed["error"])
        self.assertEqual(failed["arguments"]["doc_id"], doc)
        bad = dict(name="read_section", arguments=dict(doc_id=doc, section_id="第 3 章"))
        advance("晚归", state, tools, [bad])
        self.assertIn("outline_only", state.observations[-1]["error"])
        outline = dict(name="read_section", arguments=dict(doc_id=doc, outline_only=True))
        advance("晚归", state, tools, [outline])
        self.assertTrue(state.observations[-1]["outline"])
        directory = state.steps[-1]["calls"][0]["hits"]
        delta = evaluate_and_correct_hits("晚归", directory, ["时段"], scratchpad=state.scratchpad, client=state.client)
        self.assertEqual(delta["open_gaps"], ["时段"])
        advance("晚归", state, tools, [outline])
        self.assertEqual(state.steps[-1]["calls"], [])
        self.assertEqual(state.stagnant_steps, 2)
        state.client.complete.assert_not_called()
        with patch.object(tools, "call", side_effect=RuntimeError("索引故障")):
            with self.assertRaisesRegex(RuntimeError, "索引故障"):
                advance("晚归", state, tools, [dict(name="search_campus", arguments=dict(query="晚归"))])

    def test_failed_call_does_not_discard_parallel_hits(self):
        tools = Tools(self.store())
        functions = [
            dict(name="lookup_identifier", arguments='{"query":"JW-03"}'),
            dict(name="search_campus", arguments="{"),
            dict(name="lookup_identifier", arguments='{"code":"JW-03","top_k":null}'),
        ]
        calls = parse_calls({"tool_calls": [{"function": f} for f in functions]}, tools.schemas())
        state = LoopState(Mock(live=False))
        advance("JW-03", state, tools, calls)
        self.assertTrue(all("error" in n for n in state.observations[:2]))
        self.assertEqual(state.observations[2]["arguments"], {"code": "JW-03"})
        self.assertTrue(state.scratchpad.cards)

    def test_fallback_validation_and_deduplication(self):
        tried = [dict(name="lookup_identifier", arguments={"code": "JW-03"})]
        for call in [
            dict(name="lookup_identifier", arguments={"query": "JW-03"}),
            dict(name="lookup_identifier", arguments={"code": "jw-03", "top_k": 4}),
            dict(name="search_wiki", arguments={"concept": "校规"}),
            dict(name="read_section", arguments={"doc_id": "academic_handbook"}),
            dict(name="search_campus", arguments={"query": None}),
        ]:
            rejected = []
            self.assertIsNone(internal_retry(call, tried, rejected))
            self.assertTrue(rejected)
        good = dict(name="search_campus", arguments={"query": "校内规定", "source_type": None})
        self.assertEqual(internal_retry(good, tried, [])["arguments"], {"query": "校内规定"})

    def test_prefix_spans_and_abstention_safe_citations(self):
        store = self.store()
        first = next(h for h in store.chunks() if h["doc_id"] == "academic_handbook" and h["section_id"] == "5" and "AI-101" in h["text"])
        row = Tools(store).call("lookup_identifier", {"code": "JW-03"})[0]
        course = Tools(store).call("lookup_identifier", {"code": "AI-101", "source_type": "handbook"})[0]
        self.assertEqual([s["kind"] for s in course["prefix_spans"]], ["table_header", "table_note"])
        for hit, kind in [(first, "table_note"), (row, "table_header")]:
            span = next(s for s in hit["prefix_spans"] if s["kind"] == kind)
            self.assertNotIn(span["text"], hit["text"])
            card = EvidenceCard.from_hit(hit, "\n" + span["text"] + "\n", "primary_rule", "")
            self.assertEqual(store.get_text(card.doc_id)[card.start:card.end], span["text"])
            for forged in [hit["prefix"], span["text"] + hit["text"]]:
                with self.assertRaises(ValueError):
                    EvidenceCard.from_hit(hit, forged, "primary_rule", "", allow_fuzzy=True)
        ids = {"C1", "C2"}
        self.assertFalse(uncited_claims("1. 缓考按实得记 90 分[C1, C2]。\n2. 现有资料未收录国家奖学金细则，无法确认能否参评国家奖学金。", ids))
        self.assertTrue(uncited_claims("85 分[C1，C9]。", ids))
        self.assertTrue(uncited_claims("85 分。\n[C2]", ids))

    def test_nested_guards_and_general_routing(self):
        store = self.store()
        text = "# 手册\n## 第 3 章 住宿\n限假期\n### 3.2 管理\n仅留校生\n#### 3.2.1 门禁\n先登记\n#### 3.2.2 访客\n另行安排"
        upsert_document(store, "deep", "手册", text, {"source_type": "handbook"})
        hits = Tools(store).call("read_section", dict(doc_id="deep", section_id="3.2.1"))
        self.assertEqual([h["section_id"] for h in hits], ["3.2.1", "3.2", "3"])
        self.assertTrue(all("访客" not in h["text"] for h in hits))

        # 验证路由不仅对示例课名生效，对任意课程名、日常寒暄与单跳查号均准确分流
        self.assertEqual(route_query_complexity("你好呀，请问你是谁？"), "no_retrieval")
        self.assertEqual(route_query_complexity("办事表格 JW-03 对应的申请事项和提交窗口是什么？"), "single_step")
        self.assertEqual(route_query_complexity("《操作系统原理》期末生病去不了考场要提前多久申请？"), "multi_step")

    def test_tool_specific_numeric_limits(self):
        tools = Tools(self.store())
        params = {
            "point_val": {"type": "integer", "minimum": 0, "maximum": 100},
            "min_limit": {"type": "number", "minimum": 0, "maximum": 5},
        }
        tool = (lambda store, **args: args, "参数校验样例", params, ["point_val"])
        with patch.dict(_TOOLS, {"query_structured_table": tool}):
            values = dict(point_val=87, min_limit=4.2)
            self.assertEqual(tools.call("query_structured_table", values), values)
            for key, value in [
                ("point_val", 101),
                ("point_val", 87.5),
                ("point_val", True),
                ("min_limit", float("nan")),
                ("min_limit", -1),
                ("min_limit", "4.2"),
            ]:
                with self.assertRaises(ToolError):
                    tools.call("query_structured_table", {**values, key: value})
        with self.assertRaises(ToolError):
            tools.call("search_campus", dict(query="晚归", top_k=11))

    def test_exact_number_and_source_boundaries(self):
        tools = Tools(self.store())
        hits = tools.call("lookup_identifier", {"code": "jw-03"})
        self.assertTrue(any("3 号窗口" in h["text"] for h in hits))
        self.assertTrue(all("JW-03" in h["text"] and "JW-04" not in h["text"] for h in hits))
        result, = execute("gpa", local=True)["results"]
        calls = result["steps"][0]["calls"]
        self.assertEqual({c["name"] for c in calls}, {"search_wiki", "search_campus"})
        for call in calls:
            self.assertTrue(call["hits"])
            for hit in call["hits"]:
                self.assertEqual(hit["source_type"] == "external_wiki", call["name"] == "search_wiki")
        self.assertIn("4.5", result["answer"])
        self.assertNotIn("3.3", result["answer"])
        _, conflict = lesson(3, "--case", "conflict")
        peers = {c["doc_id"] for c in conflict["cards"] if c["role"] == "conflict_peer"}
        self.assertEqual(peers, {"notice_2026_autumn", "college_elective_rules"})

    def test_fixed_rounds_and_controlled_retry(self):
        fixed, off_topic = lesson(4, "--step", "1")
        self.assertIn("人事处", fixed["raw_input"])
        self.assertNotIn("人事处", fixed["card_input"])
        self.assertTrue(fixed["steps"][-1]["removed"])
        self.assertTrue(any(c["role"] == "bridge_fact" and "AI-101" in c["excerpt"] for c in fixed["cards"]))
        first, retry = off_topic["steps"]
        self.assertEqual(first["verdict"], "incorrect")
        self.assertEqual(first["changed_cards"], 0)
        self.assertEqual(first["fallback"]["name"], "search_campus")
        self.assertGreater(retry["changed_cards"], 0)

    def test_parallel_serial_and_ambiguous_branches(self):
        rows = {(r["case_id"], r["mode"]): r for r in lesson(4, "--step", "2")}
        self.assertFalse(rows["a", "parallel"]["open_gaps"])
        self.assertTrue(rows["b", "parallel"]["open_gaps"])
        self.assertFalse(rows["b", "tools"]["open_gaps"])
        calls = rows["c", "tools"]["steps"][-1]["calls"]
        self.assertEqual({c["arguments"]["code"] for c in calls}, {"AI-101", "AI-001"})
        _, exact = lesson(4, "--case", "c-exact")
        self.assertNotIn("AI-001", exact["answer"])

    def test_single_step_upgrade(self):
        routing = lesson(5, "--part", "routing")
        self.assertTrue(any(r["case_id"] == "ai101" and r["route_upgrade"] for r in routing))
        flags = ("--case", "ai101", "--force-route", "single_step")
        normal, = lesson(5, *flags)
        self.assertTrue(normal["route_upgrade"]["cards"])
        self.assertTrue(normal["route_upgrade"]["open_gaps"])
        first = normal["steps"][0]["calls"][0]["arguments"]
        self.assertNotIn(first, [c["arguments"] for s in normal["steps"][1:] for c in s["calls"]])
        empty, = lesson(5, *flags, "--empty-first")
        upgrade = empty["route_upgrade"]
        self.assertEqual((upgrade["stagnant_before"], upgrade["stagnant_after"]), (1, 0))
        self.assertFalse(empty["open_gaps"])

    def test_stop_threshold_and_verification(self):
        for row in lesson(5, "--part", "stopping"):
            changes = [s["changed_cards"] for s in row["steps"]]
            self.assertEqual(changes, [1] + [0] * row["stagnant_limit"])
            self.assertTrue(row["verification"]["triggered"])
        drafts = {(r["case_id"], r["policy"]): r for r in lesson(5, "--part", "grounding") if "policy" in r}
        self.assertIn("87", drafts["interval", "literal"]["verification"]["missing"])
        self.assertTrue(drafts["interval", "always"]["verification"]["triggered"])
        self.assertIn("4.5", drafts["interval", "on_demand"]["answer"])
        self.assertNotIn("通常不能参评", drafts["unsupported", "on_demand"]["answer"])
        for key in ("interval", "bound", "uncited", "unsupported"):
            check = drafts[key, "on_demand"]["verification"]
            self.assertEqual(check["triggered"], key in {"uncited", "unsupported"})

    def test_inspector_and_gold_replay(self):
        for case in list_cases():
            with self.subTest(case=case["id"]):
                variants = execute(case["id"], mode="compare", local=True)["results"]
                self.assertEqual([r["mode"] for r in variants], ["single", "minimal", "full"])
                replay, = execute(case["id"], mode="replay", local=True)["results"]
                self.assertFalse(replay["steps"])
                for row in (variants[-1], replay):
                    self.assertEqual(row["usage"]["calls"], 0)
                    self.assertGreater(row["metrics"]["expected"], 0)
                    self.assertFalse(row["metrics"]["missing"])
                    self.assertFalse(row["metrics"]["uncited"])

    def test_inspector_progress_and_silent_replay(self):
        snapshots = []

        def capture(row):
            snapshots.append(deepcopy(row))

        baseline, = execute("ai101", local=True)["results"]
        final, = execute("ai101", local=True, progress=capture)["results"]
        self.assertEqual([len(row["steps"]) for row in snapshots], [1, 2, 3])
        for n, row in enumerate(snapshots, 1):
            self.assertEqual(row["stop_reason"], "running")
            self.assertEqual(row["answer"], "")
            self.assertNotIn("metrics", row)
            self.assertEqual(row["steps"], final["steps"][:n])
        self.assertEqual(snapshots[-1]["cards"], final["cards"])
        self.assertEqual(final["cards"], baseline["cards"])
        self.assertEqual(final["usage"], baseline["usage"])
        self.assertEqual(final["usage"]["calls"], 0)
        snapshots.clear()
        execute("ai101", mode="replay", local=True, progress=capture)
        self.assertFalse(snapshots)

    def test_fabricated_quote_cannot_become_evidence_nor_lock_chunk(self):
        class InvalidQuote:
            live = True

            def complete(self, *args, **kwargs):
                card = dict(index=0, role="primary_rule", quote="与任何候选都不符的伪造摘录")
                return {"content": json.dumps(dict(verdict="correct", cards=[card], gaps=[]))}

        store = self.store()
        state = LoopState(InvalidQuote())
        advance("缓考", state, Tools(store), [dict(name="search_campus", arguments={"query": "缓考", "top_k": 2})])
        self.assertFalse(state.scratchpad.cards)
        self.assertTrue(state.steps[-1]["rejected"])
        self.assertTrue(state.scratchpad.open_gaps)
        # index=0 摘录定位失败（未成功入卡）时，该切片不会被锁进 state.seen，下一轮仍可重读修正
        self.assertEqual(len(state.seen), 0)

        # 验证跨轮桥接复查：第 1 轮在未知 AI-101 时提前撞见秋季通知暂未入卡，第 2 轮拿到代码后重查通知仍能正常送审入卡
        autumn2 = store.snapshot.sections["notice_2026_autumn"]["2"]

        class BridgeDelayedLLM:
            live = True
            round_no = 0

            def complete(self, *args, **kwargs):
                self.round_no += 1
                if self.round_no == 1:
                    return {"content": json.dumps({"verdict": "ambiguous", "cards": [], "gaps": ["先查课程代码"], "rejected": ["尚不知 AI-101 对应课名"], "obsolete": [], "fallback": None})}
                card = {"index": 0, "quote": "调整名单（课程代码）：`AI-101`", "role": "amendment", "scope": "当学期调整"}
                return {"content": json.dumps({"verdict": "correct", "cards": [card], "gaps": [], "rejected": [], "obsolete": [], "fallback": None})}

        st2 = LoopState(BridgeDelayedLLM())
        from campus_pilot.harness import assess
        assess("缓考", st2, [{"name": "search_campus", "arguments": {}, "elapsed_ms": 1, "hits": [autumn2]}])
        self.assertEqual(len(st2.scratchpad.cards), 0)
        self.assertNotIn((autumn2["doc_id"], autumn2["version"], autumn2["start"], autumn2["end"]), st2.seen)
        assess("缓考", st2, [{"name": "lookup_identifier", "arguments": {"code": "AI-101"}, "elapsed_ms": 1, "hits": [autumn2]}])
        self.assertEqual(len(st2.scratchpad.cards), 1)
        self.assertEqual(st2.scratchpad.cards[0].role, "amendment")
