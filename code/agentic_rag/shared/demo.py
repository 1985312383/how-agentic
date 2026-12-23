"""离线教学规则演示：无 API 密钥时驱动真实语料检索、工作区建卡与基线故障对比。
开启实时模型（--run 或 Web 界面「实时模型」）时，系统完全走大模型调用，不读取本文件任何规则。
"""
import re

from shared.model_client import compact

_COURSE_NAMES = (
    "人工智能导论", "人工智能通识导论", "计算思维与程序设计导论", "操作系统原理",
    "嵌入式系统设计基础", "高等数学", "科技史与现代文明", "宏观经济学基础",
    "现代生命科学与伦理", "大学物理实验",
)


def search(query, **kw):
    return dict(name="search_campus", arguments=dict(query=query, **kw))


def lookup(code, **kw):
    return dict(name="lookup_identifier", arguments=dict(code=code, **kw))


def _target_course(q):
    booked = re.search(r"《([^》]+)》", q)
    if booked:
        return booked.group(1)
    for name in _COURSE_NAMES:
        if name in q:
            return name
    if "人工智能" in q and "导论" in q:
        return "人工智能"
    return ""


def plan(q, pad, tried, parallel=False):
    if "奖学金" in q:
        queries = [
            "成绩评定 五分制学分绩点折算 缓考成绩记载表",
            "国家奖学金 缓考资格",
            "评优 缓考成绩",
            "学生工作 奖学金资格",
            "学校奖学金评审条件",
            "参评奖学金 缓考",
        ]
        return [search(queries[len(tried)])] if len(tried) < len(queries) else []
    if "晚归" in q or "宿舍" in q:
        if not tried:
            return [search("晚归门禁延时报备", top_k=1)]
        if len(tried) == 1:
            return [dict(name="read_section", arguments={"doc_id": "dormitory_guide", "section_id": "3.2"})]
        return []
    course = _target_course(q)
    if course or "发烧" in q or "生病" in q or "缺考" in q:
        target = course or "人工智能导论"
        rule = search("期末考试因病缺考 缓考申请时限与审批", source_type="handbook")
        if parallel:
            return [rule, search(target, top_k=3)]
        table = search(f"{target} 课程总表 默认类别", source_type="handbook")
        if rule not in tried and not any(c.section_id == "4.3" for c in pad.cards):
            return [rule]
        codes = [m[0] for c in pad.cards if c.role == "bridge_fact" for m in re.finditer(r"[A-Z]+-\d+", c.excerpt)]
        if not codes and table not in tried:
            return [table]
        checks = [lookup(code, source_type="term_notice") for code in dict.fromkeys(codes)]
        return [call for call in checks if call not in tried]
    if tried:
        return []
    if "挂失" in q or "跑丢" in q:
        calls = [search("校园一卡通遗失 挂失与余额冻结流程")]
        if m := re.search(r"\b[A-Za-z]{2,8}-\d+\b", q):
            calls.append(lookup(m[0].upper()))
        return calls
    if m := re.search(r"\b[A-Za-z]{2,8}-\d+\b", q):
        return [lookup(m[0].upper())]
    if "绩点" in q or "GPA" in q.upper():
        return [dict(name="search_wiki", arguments={"concept": "学分绩点"}), search("本科生学分绩点折算标准 85 分")]
    return [search(q)]


def minimal_reply(q, step, steps):
    queries = [q]
    if "奖学金" in q:
        queries = ["缓考成绩记载", "国家奖学金 缓考资格", "评优 成绩", "申请条件 缓考", "缓考 奖学金参评标准", "缓考成绩 评奖规定"]
    elif "晚归" in q:
        queries = ["宿舍门禁延时通行申请"]
    elif _target_course(q) or "发烧" in q:
        target = _target_course(q) or "人工智能导论"
        queries = ["因病缺考 期末审批", f"{target} 课程总表"]
        if any(re.search(r"\b[A-Z]{2,4}-\d{3}\b", h["text"]) for s in steps for c in s["calls"] for h in c["hits"]):
            queries.append(f"AI-101 {target}的期末考试因病无法到场 怎么申请缓考 找谁审批")
    if step >= len(queries):
        return dict(role="assistant", content=baseline_answer(q, steps, mode="minimal"))
    args = compact({"query": queries[step]})
    return dict(
        role="assistant",
        content="",
        tool_calls=[dict(id=f"step-{step}", type="function", function=dict(name="search_campus", arguments=args))],
    )


def baseline_answer(q, steps, mode="single"):
    """根据基线实际检出的原始切片，直观展示未加三层控制时的典型答复与成因。"""
    hits = [h for step in steps for call in step["calls"] for h in call["hits"]]
    docs = {h["doc_id"] for h in hits}
    texts = "\n".join(h["text"] for h in hits)
    prefixes = "\n".join(h.get("prefix", "") for h in hits)

    if "跨院" in q:
        if "notice_2026_spring" in docs and "notice_2026_autumn" in docs:
            return "检索同时返回了春季临时通知（上限 4 学分）与秋季补充通知（上限 6 学分）。因未过滤已废止文档状态，两份新旧标准混在同一输入中，难以唯一判定现行上限。"
        if "6 学分" in texts:
            return "根据检索到的秋季补充通知，本学期跨院选课总学分上限为 6 学分。"
        return "根据检索到的通知，跨院选课总学分上限为 4 学分。"

    if "晚归" in q or "宿舍" in q:
        has_guard = "仅限学校正式公布" in texts
        if mode == "path_only" and "寒暑假集中留校住宿管理" in prefixes:
            return "命中片段带有路径提示 [第 3 章 寒暑假集中留校住宿管理 > 3.2 晚归门禁延时报备]，暗示第 3.2 节可能仅限假期留校生效，但单次检索尚未调阅第 3 章开头的完整适用前提条款。"
        if not has_guard and "22:00 前" in texts and "00:30" in texts:
            return "根据检出的《学生宿舍与公共空间管理指南》第 3.2 节，可于当日 22:00 前在“青禾宿管”小程序提交晚归延时报备，门禁权限顺延至次日凌晨 00:30。（注：基线因切片丢失或未回读第 3 章章首“仅限寒暑假留校期间”前提而误判平时周三也可报备。）"
        return "平时教学周宿舍每日 23:00 准时锁门，不开放小程序晚归延时报备；第 3.2 节延时报备仅限寒暑假集中留校期间生效。"

    if _target_course(q) or "发烧" in q:
        has_autumn = "notice_2026_autumn" in docs and "专业核心课" in texts
        has_staff = "staff_attendance_rules" in docs
        if not has_autumn:
            if has_staff and mode == "minimal":
                return "多轮历史中混入了《教职工因病请假规定》（连续病假 3 天以上报人事处审批）与手册课程总表原分类“通识选修课（开考前 24 小时向任课教师备案）”，且长句搜索未能命中仅按代码 AI-101 登记的秋季补充通知，导致答复混淆适用对象与过期课程类别。"
            return "仅检出手册缓考通用条款（或原表默认“通识选修课”），未通过课程代码桥接查到《2026 秋季补充通知》，故误按默认通识选修课答复“开考前 24 小时向任课教师提交备案”，漏掉了本学期调整为专业核心课后的 48 小时两级审批及传染病线上备案细则。"

    if "JW-03" in q.upper():
        if "3 号窗口" in texts:
            return "校园一卡通遗失可在“青禾微校园”小程序或拨打专线紧急挂失（10 秒内锁定余额）；补办实体卡需填写 JW-03 表，交至行政楼一楼师生综合服务中心 3 号窗口办理。"
        return "检出了一卡通遗失挂失流程，但通用长句搜索将表格编号 JW-03 淹没在普通词项中，未能召回第 6 章表格索引中的具体提交窗口。"

    if "绩点" in q or "GPA" in q.upper():
        if "wiki_concepts" not in docs:
            return "根据学业手册，青禾大学实行五分制绩点，85～89 分折算为 4.5；但校内规章库未收录通用 GPA 加权平均计算公式。"
        return "GPA 按各门课程学分加权平均计算；在青禾大学五分制标准下，85～89 分折算绩点为 4.5。"

    if "奖学金" in q:
        return f"经过 {len(steps)} 轮检索，查到学业手册规定缓考按卷面实得成绩记 90 分（五分制绩点 5.0）；但资料库未收录国家奖学金评选细则（无控循环因缺乏无增量停机护栏一路换词空转至第 {len(steps)} 轮上限）。"

    samples = [f"〔{h['doc_id']}〕{h['text'].strip().replace(chr(10), ' ')[:96]}…" for h in hits[:3]]
    return "基于当前检出片段汇总：\n" + ("\n".join(samples) if samples else "未检出匹配片段。")


def grade(q, hits, pad, tried):
    rows, gaps, rejected, obsolete = [], [], [], []
    fallback = None
    course = _target_course(q)
    for i, h in enumerate(hits):
        doc, sec, text = h["doc_id"], h["section_id"], h["text"]

        def add(quote, role="primary_rule", scope="本校本科生"):
            if quote:
                rows.append(dict(index=i, quote=quote, role=role, scope=scope))

        if doc == "staff_attendance_rules":
            rejected.append("教职工请假考勤规定不适用于本科生")
        elif course or "发烧" in q or "生病" in q:
            if doc == "academic_handbook" and sec == "4.3":
                add(text.strip())
            if doc == "academic_handbook" and sec == "5":
                for line in text.splitlines():
                    if not line.startswith("| ") or "课程代码" in line:
                        continue
                    ambiguous_hit = "那门" in q and ("人工智能导论" in line or "人工智能通识导论" in line)
                    exact_hit = course and course != "人工智能" and course in line
                    default_hit = not course and "人工智能导论" in line
                    if exact_hit or ambiguous_hit or default_hit:
                        add(line.rsplit(" | ", 3)[0], "bridge_fact", "课程名称与代码桥接")
                        add(line, scope="待核默认分类")
            if doc == "notice_2026_autumn" and sec in ("2", "3"):
                add(text, "amendment", "当学期课程类别调整" if sec == "2" else "传染病隔离线上电子备案")
        elif "晚归" in q or "宿舍" in q:
            if doc == "dormitory_guide" and sec == "3" and "本章适用" in text:
                add(text, scope="寒暑假与平时教学周的适用界限")
            elif sec == "3.2":
                rejected.append("第 3.2 节位于第 3 章寒暑假留校管理下，须先读回父章适用前提")
        elif "JW-03" in q.upper():
            for line in text.splitlines():
                if line.startswith("| JW-03") or ("挂失" in q and "即时挂失" in line):
                    add(line)
        elif "跨院" in q:
            if (doc == "college_elective_rules" and sec == "2") or (doc.startswith("notice_") and sec == "1"):
                role = "conflict_peer" if any(x["doc_id"] == "college_elective_rules" for x in hits) else "primary_rule"
                add(text, role, h["title"])
        elif "绩点" in q or "奖学金" in q or "GPA" in q.upper():
            if doc == "wiki_concepts" and "frac" in text:
                add(text.strip(), scope="通用百科概念，仅解释加权公式")
            if doc == "academic_handbook" and sec == "4.4":
                prefix_row = "| 90～100" if "奖学金" in q else "| 85～89"
                line = next((s for s in text.splitlines() if s.startswith(prefix_row)), "")
                add(line)

    present = [(c.role, c.excerpt) for c in pad.cards] + [(c["role"], c["quote"]) for c in rows]
    if course or "发烧" in q or "生病" in q:
        if not any("两级核准" in s for _, s in present):
            gaps.append("缺少缓考分档审批规定")
        if not any(r == "bridge_fact" for r, _ in present):
            gaps.append("待查课名对应的课程代码")
        if not any(r == "amendment" and "调整名单" in s for r, s in present):
            gaps.append("按代码核查课程当学期类别")
        else:
            obsolete = [
                c.card_id for c in pad.cards
                if c.applicability == "待核默认分类"
                and any(code in c.excerpt for r, s in present if r == "amendment" for code in re.findall(r"[A-Z]+-\d+", s))
            ]
            rows = [row for row in rows if row["scope"] != "待核默认分类"]
        if not any(r == "amendment" and "电子备案" in s for r, s in present):
            gaps.append("核实传染病线上备案补充细则")
        if hits and all(h["doc_id"] == "staff_attendance_rules" for h in hits):
            fallback = search("本科生期末考试因病缺考 缓考申请与审批规定")
    elif "奖学金" in q:
        gaps.append("国家奖学金参评资格")
    elif ("晚归" in q or "宿舍" in q) and not rows:
        gaps.append("调用 read_section 核实第 3 章章首适用时段")
    elif not present:
        gaps.append("未取得适用的校内依据")
    verdict = "incorrect" if not rows else ("ambiguous" if gaps else "correct")
    return dict(verdict=verdict, cards=rows, gaps=gaps, obsolete=obsolete, rejected=rejected, fallback=fallback)


def _course_answer(cards):
    rule = next((c for c in cards if c.section_id == "4.3"), None)
    notice = next((c for c in cards if c.role == "amendment" and c.section_id == "2"), None)
    extra = next((c for c in cards if c.role == "amendment" and c.section_id == "3"), None)
    bridges = [c for c in cards if c.role == "bridge_fact"]
    if not (rule and notice and extra and bridges):
        return []
    change = re.search(r"统一调整为(.*?)：", notice.excerpt.replace("**", ""))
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
        clause = next((s for s in rule.excerpt.splitlines() if category in s and "最晚" in s), "")
        if not clause:
            continue
        req = clause.split("：", 1)[-1].replace("**", "").rstrip("。")
        lines.append(f"《{name}》（课程代码 {code}）本学期按{category}执行考务管理[{card.card_id}][{source.card_id}]，{req}[{rule.card_id}]。")
    if lines and "线上电子诊断证明" in extra.excerpt:
        lines.append(
            f"补充细则：若已被校医院判定需实施传染病居家隔离或集中健康观察，不便现场递交纸质证明时，"
            f"可凭校医院线上电子诊断证明在开考前 48 小时先行提交线上电子备案，解除隔离后 5 个工作日内补交纸质归档联[{extra.card_id}]。"
        )
    return lines


def answer(q, pad):
    if not pad.open_gaps and (_target_course(q) or "发烧" in q):
        if lines := _course_answer(pad.cards):
            return "\n".join(lines)
    lines = []
    for c in pad.cards:
        text = c.excerpt.replace("**", "").replace("`", "")
        body = text.split("\n\n")[-1].strip()
        if c.role == "bridge_fact":
            parts = [s.strip() for s in text.strip("|").split("|")]
            body = f"《{parts[1]}》的课程代码为 {parts[0]}（{parts[2]}开设）" if len(parts) >= 3 else "课程代码映射：" + text
        elif c.section_id == "4.3":
            body = next((s[3:] for s in text.splitlines() if s.startswith("2. ")), text)
            if "那门" in q:
                body = body.rstrip("。") + "；" + next((s[3:] for s in text.splitlines() if s.startswith("1. ")), "")
        elif c.role == "amendment" and c.section_id == "3":
            body = "传染病居家隔离或集中健康观察学生，可凭校医院线上电子诊断证明在开考前 48 小时先行提交线上电子备案，解除隔离后 5 个工作日内补交纸质归档联"
        elif c.role == "amendment" and c.section_id == "2":
            body = "2026 秋季补充通知将 AI-101、CS-204、EE-208 本学期课程类别统一调整为专业核心课"
        elif c.section_id == "4.4":
            fields = [s.strip() for s in text.strip("|").split("|")]
            if len(fields) >= 3:
                body = f"青禾大学实行五分制绩点，百分制 {fields[0]} 分（等级 {fields[1]}）折算绩点为 {fields[2]}"
                if "缓考" in q and len(fields) == 4:
                    body += "，" + fields[3].split("；")[0]
                    if score := re.search(r"(\d+)\s*分", q):
                        body += f"，成绩单按实得记 {score[1]} 分"
        elif c.source_type == "external_wiki":
            body = "平均学分绩点（GPA）按学分加权计算，即将各门课程的单科绩点与学分乘积之和除以总学分"
        elif c.role == "conflict_peer":
            body = f"《{c.applicability}》规定：{body}"
        elif c.section_id == "3" and c.doc_id == "dormitory_guide":
            body = "宿舍指南第 3 章晚归延时报备仅限寒暑假集中留校期间生效，平时教学周夜间严格执行 23:00 准时锁门且不开放小程序晚归报备"
        elif c.section_id == "6":
            parts = [s.strip() for s in text.strip("|").split("|")]
            body = f"表格 {parts[0]}（{parts[1]}）提交窗口为：{parts[2]}" if len(parts) >= 3 else text.strip("|").replace("|", "，").strip()
        lines.append(body.rstrip("。") + f"[{c.card_id}]。")
    if any(c.role == "conflict_peer" for c in pad.cards):
        lines.append("上述两份现行有效的校内文件对学分上限存在实质分歧且未说明替代关系，请按所属学院向学院教务办与学校教务处核实确认。")
    if pad.open_gaps:
        lines.append("现有资料未收录以下事项的具体规定，无法确认：" + "、".join(pad.open_gaps) + "。")
    return "\n".join(lines)


def verify(question, pad, draft):
    if pad.open_gaps and "奖学金" in question:
        supported = re.split(r"[；。]", draft)[0]
        return supported + "。现有资料未收录国家奖学金评选细则，无法确认是否影响参评资格。"
    if not pad.open_gaps and len(pad.cards) == 1 and not pad.all_hard_claims_cited(draft):
        return draft.rstrip("。") + f"[{pad.cards[0].card_id}]。"
    return draft
