"""无密钥时演示工具和工作区。脚本只覆盖课堂场景，不是模型预录或效果评测。
实时路径不会读取此处的查询策略、原文选择规则或模板。
"""
import re

from shared.model_client import compact


def search(query, **kw):
    return dict(name="search_campus", arguments=dict(query=query, **kw))


def lookup(code, **kw):
    return dict(name="lookup_identifier", arguments=dict(code=code, **kw))


def plan(q, pad, tried, parallel=False):
    if "奖学金" in q:
        queries = ["成绩评定 五分制学分绩点折算 缓考成绩记载表", "国家奖学金 缓考资格", "评优 缓考成绩",
                   "学生工作 奖学金资格", "学校奖学金评审条件", "参评奖学金 缓考"]
        return [search(queries[len(tried)])] if len(tried) < len(queries) else []
    if "晚归" in q or "宿舍" in q:
        if not tried:
            return [search("晚归门禁延时报备", top_k=1)]
        if len(tried) == 1:
            return [dict(name="read_section", arguments={"doc_id": "dormitory_guide", "section_id": "3.2"})]
        return []
    if "导论" in q or "发烧" in q:
        rule = search("期末考试因病缺考 缓考申请时限与审批", source_type="handbook")
        if parallel:
            return [rule, search("人工智能导论", top_k=3)]
        table = search("人工智能导论 课程总表 默认类别", source_type="handbook")
        if rule not in tried and not any(c.section_id == "4.3" for c in pad.cards):
            return [rule]
        codes = [m[0] for c in pad.cards if c.role == "bridge_fact"
                 for m in re.finditer(r"[A-Z]+-\d+", c.excerpt)]
        if not codes and table not in tried:
            return [table]
        checks = [lookup(code, source_type="term_notice") for code in dict.fromkeys(codes)]
        return [call for call in checks if call not in tried]
    if tried:
        return []
    if "挂失" in q:
        return [search("校园一卡通遗失 挂失与余额冻结流程"), lookup("JW-03")]
    if "JW-03" in q:
        return [lookup("JW-03")]
    if "绩点" in q:
        return [dict(name="search_wiki", arguments={"concept": "学分绩点"}),
                search("本科生学分绩点折算标准 85 分")]
    return [search(q)]


def minimal_reply(q, step, steps):
    queries = [q]
    if "奖学金" in q:
        queries = ["缓考成绩记载", "国家奖学金 缓考资格", "评优 成绩", "申请条件 缓考",
                   "缓考 奖学金参评标准", "缓考成绩 评奖规定"]
    elif "晚归" in q:
        # 短查询能命中 3.2，却省掉了时段线索。换回原问 q 可观察另一切片是否补回章首。
        queries = ["宿舍门禁延时通行申请"]
    elif "导论" in q:
        queries = ["因病缺考 期末审批", "人工智能导论 课程总表"]
        if any("AI-101" in h["text"] for s in steps for c in s["calls"] for h in c["hits"]):
            queries.append("AI-101 人工智能导论的期末考试因病无法到场 怎么申请缓考 找谁审批")
    if step >= len(queries):
        return dict(role="assistant", content=raw_answer(steps))
    args = compact({"query": queries[step]})
    return dict(role="assistant", content="", tool_calls=[dict(id=f"step-{step}", type="function",
                function=dict(name="search_campus", arguments=args))])


def raw_answer(steps):
    # 用可核查的直摘替代虚构的模型回答，让读者直接检视基线看见了什么。
    samples = []
    for step in steps:
        for call in step["calls"]:
            for hit in call["hits"][:2]:
                sample = hit["text"].strip().replace("\n", " ")[:108]
                samples.append(f"〔{hit['doc_id']}〕{sample}…")
    return "本地基线展示候选摘录，未生成模型答复。\n" + "\n".join(samples)


def grade(q, hits, pad, tried):
    rows, gaps, rejected, obsolete = [], [], [], []
    fallback = None
    for i, h in enumerate(hits):
        doc, sec, text = h["doc_id"], h["section_id"], h["text"]

        def add(quote, role="primary_rule", scope="本校本科生"):
            if quote:
                rows.append(dict(index=i, quote=quote, role=role, scope=scope))

        if doc == "staff_attendance_rules":
            rejected.append("教职工请假规定不适用于学生")
        elif "导论" in q or "发烧" in q:
            if doc == "academic_handbook" and sec == "4.3":
                add(text.strip())
            if doc == "academic_handbook" and sec == "5":
                for line in text.splitlines():
                    if "| AI-" not in line or ("人工智能导论" not in line and not (
                            "那门" in q and "人工智能通识导论" in line)):
                        continue
                    add(line.rsplit(" | ", 3)[0], "bridge_fact", "课程名称与代码")
                    add(line, scope="待核默认分类")
            if doc == "notice_2026_autumn" and sec in ("2", "3"):
                add(text, "amendment", "当学期调整" if sec == "2" else "传染病隔离或集中健康观察")
        elif "晚归" in q or "宿舍" in q:
            if doc == "dormitory_guide" and sec == "3" and "本章适用" in text:
                add(text, scope="寒暑假与平时教学周的界限")
            elif sec == "3.2":
                rejected.append("第 3.2 节只适用于留校生，须读父章")
        elif "JW-03" in q:
            for line in text.splitlines():
                if line.startswith("| JW-03") or ("挂失" in q and "即时挂失" in line):
                    add(line)
        elif "跨院" in q:
            if (doc == "college_elective_rules" and sec == "2") or (doc.startswith("notice_") and sec == "1"):
                add(text, "conflict_peer" if any(x["doc_id"] == "college_elective_rules" for x in hits)
                    else "primary_rule", h["title"])
        elif "绩点" in q or "奖学金" in q:
            if doc == "wiki_concepts" and "frac" in text:
                add(text.strip(), scope="通用概念，仅解释加权算法")
            if doc == "academic_handbook" and sec == "4.4":
                line = next((s for s in text.splitlines() if s.startswith(
                    "| 90～100" if "奖学金" in q else "| 85～89")), "")
                add(line)
    present = [(c.role, c.excerpt) for c in pad.cards] + [(c["role"], c["quote"]) for c in rows]
    if "导论" in q or "发烧" in q:
        if not any("两级核准" in s for _, s in present):
            gaps.append("缺少缓考分档审批规定")
        if not any(r == "bridge_fact" for r, _ in present):
            gaps.append("待查课名对应的课程代码")
        if not any(r == "amendment" and "调整名单" in s for r, s in present):
            gaps.append("按代码核查课程当学期类别")
        else:
            obsolete = [c.card_id for c in pad.cards if c.applicability == "待核默认分类"
                        and any(code in c.excerpt for r, s in present if r == "amendment"
                                for code in re.findall(r"[A-Z]+-\d+", s))]
            rows = [row for row in rows if row["scope"] != "待核默认分类"]
        if not any(r == "amendment" and "电子备案" in s for r, s in present):
            gaps.append("核实线上备案补充细则")
        if hits and all(h["doc_id"] == "staff_attendance_rules" for h in hits):
            fallback = search("本科生期末考试因病缺考 缓考申请与审批规定")
    elif "奖学金" in q:
        gaps.append("国家奖学金参评资格")
    elif ("晚归" in q or "宿舍" in q) and not rows:
        gaps.append("核实第 3 章适用时段")
    elif not present:
        gaps.append("未取得适用的校内依据")
    verdict = "incorrect" if not rows else ("ambiguous" if gaps else "correct")
    return dict(verdict=verdict, cards=rows, gaps=gaps, obsolete=obsolete, rejected=rejected, fallback=fallback)


def _course_answer(cards):
    """演示用的摘录模板。仅在实际取得类别、课号及对应审批条款时拼装。"""
    rule = next((c for c in cards if c.section_id == "4.3"), None)
    notice = next((c for c in cards if c.role == "amendment" and c.section_id == "2"), None)
    extra = next((c for c in cards if c.role == "amendment" and c.section_id == "3"), None)
    bridges = [c for c in cards if c.role == "bridge_fact"]
    if not rule or not notice or not extra or not bridges:
        return []
    change = re.search("统一调整为(.*?)：", notice.excerpt.replace("**", ""))
    if not change:
        return []
    lines = []
    for card in bridges:
        code, name = [s.strip() for s in card.excerpt.strip("|").split("|")][:2]
        if code in notice.excerpt:
            category, source = change[1], notice
        else:
            source = next((c for c in cards if c.applicability == "待核默认分类" and code in c.excerpt), None)
            if not source:
                continue
            category = source.excerpt.strip("|").split("|")[-1].strip()
        line = next((s for s in rule.excerpt.splitlines() if category in s and "最晚" in s), "")
        if not line:
            continue
        requirement = line.split("：", 1)[-1].replace("**", "").rstrip("。")
        lines.append(f"《{name}》（{code}）本学期按{category}办理[{card.card_id}][{source.card_id}]。"
                     f"{requirement}[{rule.card_id}]。")
    if lines and "线上电子诊断证明" in extra.excerpt:
        paragraph = next(s for s in extra.excerpt.splitlines() if "线上电子诊断证明" in s)
        first = paragraph.split("，在申请")[0].removeprefix("为便利秋冬季突发流感、水痘等传染病学生的考务办理，")
        tail = paragraph.split("如不便", 1)[-1].split("，由任课教师")[0]
        lines.append((f"专业核心课补充规定：{first}，如不便{tail}[{extra.card_id}]。").replace("**", ""))
    return lines


def answer(q, pad):
    """只摘录这次工作区里真实存在的文字。"""
    if not pad.open_gaps and "导论" in q:
        lines = _course_answer(pad.cards)
        if lines:
            return "\n".join(lines)
    lines = []
    for c in pad.cards:
        text = c.excerpt.replace("**", "").replace("\x60", "")
        body = text.split("\n\n")[-1].strip()
        if c.role == "bridge_fact":
            body = "课程代码与名称为" + text.replace("|", " ").strip()
        elif c.section_id == "4.3":
            body = next((s[3:] for s in text.splitlines() if s.startswith("2. ")), text)
            if "那门" in q:
                body = body.rstrip("。") + "，" + next((s[3:] for s in text.splitlines() if s.startswith("1. ")), "")
        elif c.role == "amendment" and c.section_id == "3":
            body = next((p for p in text.split("\n\n") if "线上电子诊断证明" in p), text)
        elif c.role == "amendment" and c.section_id == "2":
            body = text[text.find("经校"):].split("\n\n上述")[0].replace("\n", " ")
        elif c.section_id == "4.4":
            fields = [s.strip() for s in text.strip("|").split("|")]
            if len(fields) >= 3:
                body = f"{fields[0]} 分折算绩点 {fields[2]}"
                if "缓考" in q and len(fields) == 4:
                    body += "，" + fields[3].split("；")[0]
                    score = re.search(r"(\d+)\s*分", q)
                    if score and "实得" in fields[3]:
                        body += "，记 " + score[1] + " 分"
        elif c.source_type == "external_wiki":
            body = "按学分加权，将各门课的绩点与学分乘积相加，再除以总学分"
        elif c.role == "conflict_peer":
            body = c.applicability + "规定，" + body
        elif c.section_id == "3" and c.doc_id == "dormitory_guide":
            body = text.split("规定。")[0].split("；")[-1] + "规定"
        elif c.section_id == "6":
            body = text.strip("|").replace("|", "，").strip()
        lines.append(body.rstrip("。") + f"[{c.card_id}]。")
    if any(c.role == "conflict_peer" for c in pad.cards):
        lines.append("两份现行文件存在分歧，请向学院教务办与学校教务处核实。")
    if pad.open_gaps:
        lines.append("资料未能确认以下事项：" + "、".join(pad.open_gaps) + "。")
    return "\n".join(lines)


def verify(question, pad, draft):
    if pad.open_gaps and "奖学金" in question:
        supported = re.split(r"[；。]", draft)[0]
        return supported + "。现有资料未收录国家奖学金评选细则，无法判断。"
    if not pad.open_gaps and len(pad.cards) == 1 and not pad.all_hard_claims_cited(draft):
        return draft.rstrip("。") + f"[{pad.cards[0].card_id}]。"
    return draft
