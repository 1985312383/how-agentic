"""从本章目录运行 python -B -m unittest test_lessons。只使用本机语料和内存库。"""
import argparse
from copy import deepcopy
import io
import json
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import Mock, patch

from campus_pilot.harness import LoopState, advance, parse_calls, run_agentic_rag_loop, run_question
from campus_pilot.index_store import upsert_document
from campus_pilot.inspector import execute, list_cases
from campus_pilot.scratchpad import (
    EvidenceCard, EvidenceScratchpad, evaluate_and_correct_hits, internal_retry, uncited_claims)
from campus_pilot.tools import _TOOLS, ToolError, Tools
from shared.lesson import ROOT, load_record, signature
from shared.scenarios import build_store, import_autumn


def lesson(number, *flags):
    """调用实验自身的参数定义和运行函数，跳过录制文件和报告写入。"""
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
        self.assertTrue(any(h["doc_id"] == "staff_attendance_rules"
                            for h in course["steps"][0]["calls"][0]["hits"]))
        self.assertEqual(course["steps"][-1]["calls"][0]["hits"][0]["doc_id"], "academic_handbook")

    def test_model_request_without_tools_after_six_rounds(self):
        requests = []

        def respond(request, timeout):
            self.assertEqual(request.get_header("User-agent"), "CampusPilot/1.0")
            body = json.loads(request.data)
            requests.append(body)
            call = {"id": f"step-{len(requests)}", "function": {
                "name": "search_campus", "arguments": json.dumps({"query": "缓考"})}}
            if "tools" in body:
                message, reason = {"tool_calls": [call]}, "tool_calls"
            else:
                message, reason = {"content": "无法确认评奖资格。"}, "stop"
            data = {"choices": [{"finish_reason": reason, "message": message}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
            return io.BytesIO(json.dumps(data).encode())

        settings = {"model": "test", "base_url": "http://localhost", "api_key": "test-key"}
        with patch("shared.model_client.urllib.request.build_opener") as opener:
            opener.return_value.open.side_effect = respond
            row = run_question("缓考影响评奖吗？", Tools(self.store("all_raw_unfiltered")),
                               mode="minimal", live=True, settings=settings)
        self.assertEqual([bool(req.get("tools")) for req in requests], [True] * 6 + [False])
        self.assertEqual(sum(m["role"] == "tool" for m in requests[-1]["messages"]), 6)
        self.assertEqual(row["answer"], "无法确认评奖资格。")
        self.assertEqual(row["usage"]["input_tokens"], 70)
        self.assertNotIn("test-key", json.dumps(row))

    def test_recorded_batch_and_input_changes(self):
        folder = ROOT / "campus_pilot"
        options = dict(command="compare", case="all", mode="compare", lexical_only=True)
        wanted = dict(options, case="gpa", mode="full")
        rows = [dict(case_id=key, mode=mode) for key in ("dorm", "gpa") for mode in ("single", "full")]
        report = dict(source="live", signature=signature(folder, options), options=options, results=rows)
        # 只模拟这份预录文件，程序和语料的指纹仍然取自当前源码。
        path = ROOT / "mock" / folder.name / "recorded_cases" / (report["signature"] + ".json")
        read, is_dir, is_file = Path.read_text, Path.is_dir, Path.is_file

        def read_fixture(file, **kwargs):
            return json.dumps(report) if file == path else read(file, **kwargs)

        with (patch("shared.lesson.RESOURCES", ROOT / "mock"),
              patch.object(Path, "is_dir", lambda file: file == path.parent or is_dir(file)),
              patch.object(Path, "is_file", lambda file: file == path or is_file(file)),
              patch.object(Path, "read_text", read_fixture)):
            row, = load_record(folder, wanted)
            self.assertEqual(row, dict(case_id="gpa", mode="full", source="recorded"))
            with self.assertRaisesRegex(ValueError, "不匹配"):
                load_record(folder, dict(wanted, lexical_only=False), path)
            for changed in (dict(source="demo"), dict(source="live", signature="old")):
                report.update(changed)
                with self.assertRaisesRegex(ValueError, "不匹配"):
                    load_record(folder, wanted)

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
        self.assertIn("4 学分", store.get_text(autumn))  # 新文件也会提到旧数字

    def test_parent_guard_and_original_offsets(self):
        raw = self.store("all_raw_unfiltered")
        doc = "dormitory_guide"
        text = raw.get_text(doc)
        a, b = text.index("### 3.2 "), text.index("### 3.3 ")
        self.assertTrue(any(h["doc_id"] == doc and h["start"] <= a and b <= h["end"]
                            and "本章适用前提" not in h["text"] for h in raw.chunks()))
        hits = Tools(self.store()).call("read_section", {"doc_id": doc, "section_id": "3.2"})
        guard = next(h for h in hits if h["kind"] == "parent_guard")
        self.assertIn("寒假、暑假", guard["text"])
        for h in hits:
            self.assertEqual(text[h["start"]:h["end"]], h["text"])
            self.assertNotIn("### 3.1 ", h["text"])

    def test_outline_navigation_after_an_incorrect_round(self):
        """模拟规划和建卡响应，其余步骤走实际工具与循环。"""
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
                    return call("search_campus", query="人事处 请假", top_k=1, source_type=None)
                if data["evidence"]:
                    return {"content": "STOP"}
                outline = data["observations"][-1]["outline"]
                self.assertIn("3.2", [entry["section_id"] for entry in outline])
                return call("read_section", doc_id=doc, section_id="3.2")
            if stage == "评估建卡":
                self.assertTrue(data["candidates"])
                if len(data["tried"]) == 1:
                    retry = dict(name="read_section", arguments=dict(doc_id=doc, section_id=None, outline_only=True))
                    result = dict(verdict="incorrect", cards=[], gaps=["核实适用前提"], fallback=retry)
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
        self.assertEqual(stages, ["规划", "评估建卡", "规划", "评估建卡", "规划", "生成"])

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
        delta = evaluate_and_correct_hits("晚归", directory, ["时段"], scratchpad=state.scratchpad,
                                          client=state.client)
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
        functions = [dict(name="lookup_identifier", arguments='{"query":"JW-03"}'),
                     dict(name="search_campus", arguments="{"),
                     dict(name="lookup_identifier", arguments='{"code":"JW-03","top_k":null}')]
        calls = parse_calls({"tool_calls": [{"function": f} for f in functions]}, tools.schemas())
        state = LoopState(Mock(live=False))
        advance("JW-03", state, tools, calls)
        self.assertTrue(all("error" in n for n in state.observations[:2]))
        self.assertEqual(state.observations[2]["arguments"], {"code": "JW-03"})
        self.assertTrue(state.scratchpad.cards)

    def test_fallback_validation_and_deduplication(self):
        tried = [dict(name="lookup_identifier", arguments={"code": "JW-03"})]
        for call in [dict(name="lookup_identifier", arguments={"query": "JW-03"}),
                     dict(name="lookup_identifier", arguments={"code": "jw-03", "top_k": 4}),
                     dict(name="search_wiki", arguments={"concept": "校规"}),
                     dict(name="read_section", arguments={"doc_id": "academic_handbook"}),
                     dict(name="search_campus", arguments={"query": None})]:
            rejected = []
            self.assertIsNone(internal_retry(call, tried, rejected))
            self.assertTrue(rejected)
        good = dict(name="search_campus", arguments={"query": "校内规定", "source_type": None})
        self.assertEqual(internal_retry(good, tried, [])["arguments"], {"query": "校内规定"})

    def test_prefix_spans_and_citation_formats(self):
        store = self.store()
        first = next(h for h in store.chunks() if h["doc_id"] == "academic_handbook"
                     and h["section_id"] == "5" and "AI-101" in h["text"])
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
                    EvidenceCard.from_hit(hit, forged, "primary_rule", "")
        ids = {"C1", "C2"}
        self.assertFalse(uncited_claims("85 分[C1, C2]。3 号窗口。[C1]", ids))
        self.assertTrue(uncited_claims("85 分[C1，C9]。", ids))
        self.assertTrue(uncited_claims("85 分。\n[C2]", ids))

    def test_nested_guards(self):
        store = self.store()
        text = "# 手册\n## 第 3 章 住宿\n限假期\n### 3.2 管理\n仅留校生\n#### 3.2.1 门禁\n先登记\n#### 3.2.2 访客\n另行安排"
        upsert_document(store, "deep", "手册", text, {"source_type": "handbook"})
        hits = Tools(store).call("read_section", dict(doc_id="deep", section_id="3.2.1"))
        self.assertEqual([h["section_id"] for h in hits], ["3.2.1", "3.2", "3"])
        self.assertTrue(all("访客" not in h["text"] for h in hits))

    def test_tool_specific_numeric_limits(self):
        tools = Tools(self.store())
        params = {"point_val": {"type": "integer", "minimum": 0, "maximum": 100},
                  "min_limit": {"type": "number", "minimum": 0, "maximum": 5}}
        tool = (lambda store, **args: args, "参数校验样例", params, ["point_val"])
        with patch.dict(_TOOLS, {"query_structured_table": tool}):
            values = dict(point_val=87, min_limit=4.2)
            self.assertEqual(tools.call("query_structured_table", values), values)
            for key, value in [("point_val", 101), ("point_val", 87.5), ("point_val", True),
                               ("min_limit", float("nan")), ("min_limit", -1), ("min_limit", "4.2")]:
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

    def test_fabricated_quote_cannot_become_evidence(self):
        class InvalidQuote:
            live = True

            def complete(self, *args, **kwargs):
                card = dict(index=0, role="primary_rule", quote="与任何候选都不符的伪造摘录")
                return {"content": json.dumps(dict(verdict="correct", cards=[card], gaps=[]))}

        hits = self.store().search_campus("缓考")
        delta = evaluate_and_correct_hits("缓考", hits, [], scratchpad=EvidenceScratchpad(), client=InvalidQuote())
        self.assertFalse(delta["usable"])
        self.assertTrue(delta["rejected"])
        self.assertTrue(delta["open_gaps"])
