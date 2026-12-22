"""X.2 四个工具共享活动快照，外部百科只有独立的检索入口。"""
import json
from math import isfinite
import re

from campus_pilot.index_store import normalize_hyphen_code, prefix_span, table_context

CAMPUS = ("handbook", "term_notice")


class ToolError(ValueError):
    """可由规划器修正的参数或目录定位错误。"""


def _sources(source_type):
    if source_type is None:
        return CAMPUS
    if source_type not in CAMPUS:
        raise ToolError("校内检索只接受 handbook 或 term_notice")
    return (source_type,)


def search_campus(kb_store, query, source_type=None, top_k=4):
    snap = kb_store.snapshot
    return snap.search(query, _sources(source_type), top_k)


def search_wiki(kb_store, concept, top_k=4):
    return kb_store.snapshot.search(concept, ("external_wiki",), top_k)


def lookup_identifier(kb_store, code, source_type=None, top_k=4):
    """匹配独立编号。表内返回目标行及表头，通知中保留整条适用条件。"""
    snap = kb_store.snapshot
    sources = _sources(source_type)
    norm_code = normalize_hyphen_code(code).strip()
    if not norm_code:
        return []
    token = re.escape(norm_code).replace(r"\ ", r"\s*")
    pattern = re.compile(r"(?<![A-Z0-9-])" + token + r"(?![A-Z0-9-])")
    hits = []
    for sections in snap.sections.values():
        for sec in sections.values():
            if sec["source_type"] not in sources:
                continue
            if not pattern.search(normalize_hyphen_code(sec["text"])):
                continue
            hit = dict(sec, kind="identifier", prefix=f"[{sec['section_path']}]")
            table, note = table_context(sec)
            matched_rows = []
            if table:
                spans = [prefix_span(sec, table, "table_header")]
                if note:
                    spans.append(prefix_span(sec, note, "table_note"))
                for row in re.finditer(r"(?m)^\|[^\n]+\|", sec["text"]):
                    if row.start() > table.end() and pattern.search(normalize_hyphen_code(row.group())):
                        start = sec["start"] + row.start()
                        end = sec["start"] + row.end()
                        matched_rows.append(dict(hit, text=row.group(), start=start, end=end,
                            prefix="\n".join([hit["prefix"]] + [s["text"] for s in spans]),
                            prefix_spans=spans,
                            chunk_id=f"{hit['doc_id']}:{start}-{end}"))
            hits.extend(matched_rows or [hit])
    # 查课程代码时先看当学期修订；查表号时先看表格行，再看引用它的流程。
    hits.sort(key=lambda h: (h["source_type"] != "term_notice", not h["text"].startswith("|")))
    return hits[:top_k]


def read_section(kb_store, doc_id, section_id=None, outline_only=False):
    """按目录展开，不把父章节全文及所有兄弟节点混入模型输入。"""
    sections = kb_store.snapshot.sections.get(doc_id)
    if not sections:
        return {"error": "目标文档不存在或已停用，请重新检索现行资料"}
    entry = next(iter(sections.values()))
    if entry["source_type"] not in CAMPUS or not kb_store.is_active(doc_id, entry["version"]):
        return {"error": "目标文档不在当前校内活动索引中"}
    if outline_only:
        outline = [{k: s[k] for k in ("section_id", "section_path")} for s in sections.values()]
        return {"doc_id": doc_id, "outline": outline,
                "hits": [dict(entry, kind="outline", start=0, end=0, text="",
                               chunk_id=f"{doc_id}:outline", outline=outline)]}
    sec = sections.get(str(section_id))
    if not sec:
        return {"error": "小节不存在，请用 outline_only 查看目录"}
    hits = [dict(sec)]
    # 只沿当前分支向上读导语，跳过仅有标题的节点和文档根节点。
    seen = {sec["section_id"], "0", None}
    parent_id = sec["parent_id"]
    while parent_id not in seen:
        seen.add(parent_id)
        parent = sections.get(parent_id)
        if not parent:
            break
        if "\n" in parent["text"]:
            hits.append(dict(parent, kind="parent_guard"))
        parent_id = parent["parent_id"]
    return {"doc_id": doc_id, "section_path": sec["section_path"], "content": sec["text"],
            "parent_guard": "\n\n".join(h["text"] for h in hits[1:]), "hits": hits}


_STRING = {"type": "string"}
_SOURCE = {"type": "string", "enum": list(CAMPUS)}
_LIMIT = {"type": "integer", "minimum": 1, "maximum": 10}
_TOOLS = {
    "search_campus": (search_campus, "查本校现行条文。先把口语改写为规范业务词，多跳题先查上位规则。",
                      {"query": _STRING, "source_type": _SOURCE, "top_k": _LIMIT}, ["query"]),
    "lookup_identifier": (lookup_identifier, "精确查询课程代码、表格编号或文号。code 只填完整编号。",
                          {"code": _STRING, "source_type": _SOURCE, "top_k": _LIMIT}, ["code"]),
    "read_section": (read_section, "用 outline_only=true 查看校内目录，或用目录中的 section_id（如 3.2）"
                     "回读正文和上级章首前提。路径提示适用时间或对象时须核实章首说明。",
                     {"doc_id": _STRING, "section_id": _STRING, "outline_only": {"type": "boolean"}},
                     ["doc_id"]),
    "search_wiki": (search_wiki, "只查通用概念及公式，不能据此补全校内规定。",
                    {"concept": _STRING, "top_k": _LIMIT}, ["concept"]),
}


def validate_arguments(name, args):
    """按工具自己的参数声明校验。可选项的 null 相当于省略，未知字段仍须拒绝。"""
    if not isinstance(name, str) or name not in _TOOLS or not isinstance(args, dict):
        raise ToolError("无效的检索工具或参数")
    _, _, properties, required = _TOOLS[name]
    if args.keys() - properties.keys():
        raise ToolError(f"{name} 包含未知字段，可用参数为 {', '.join(properties)}")
    clean = {k: v for k, v in args.items() if v is not None}
    for key in required:
        if key not in clean:
            raise ToolError(f"{name} 缺少必填参数 {key}")
    for key, value in clean.items():
        spec = properties[key]
        kind = spec["type"]
        if kind == "string":
            if not isinstance(value, str) or not value.strip() or len(value) > 512:
                raise ToolError(f"{key} 需要 1～512 字符的文本")
        elif kind == "boolean":
            if type(value) is not bool:
                raise ToolError(f"{key} 需要布尔值")
        elif kind in ("integer", "number"):
            # Python 的 bool 是 int 的子类，不能把 true 当成 1 分。
            if type(value) is not int and not (kind == "number" and type(value) is float and isfinite(value)):
                raise ToolError(f"{key} 需要整数" if kind == "integer" else f"{key} 需要有限数值")
            if "minimum" in spec and value < spec["minimum"]:
                raise ToolError(f"{key} 不得小于 {spec['minimum']}")
            if "maximum" in spec and value > spec["maximum"]:
                raise ToolError(f"{key} 不得大于 {spec['maximum']}")
        else:
            raise ToolError(f"{key} 不支持参数类型 {kind}")
        if "enum" in spec and value not in spec["enum"]:
            raise ToolError(f"{key} 必须取以下值之一 {spec['enum']}")
    if name == "read_section":
        if clean.get("outline_only"):
            clean.pop("section_id", None)
        elif "section_id" not in clean:
            raise ToolError("请提供 section_id，或用 outline_only=true 查看目录")
    return clean


def fingerprint(call):
    """规划器与回退建议共用同一组去重规则。"""
    name = call["name"]
    args = {k: " ".join(v.casefold().split()) if isinstance(v, str) else v
            for k, v in call["arguments"].items() if v is not None}
    if name in ("search_campus", "search_wiki", "lookup_identifier"):
        args.setdefault("top_k", 4)
    if name == "lookup_identifier" and isinstance(args.get("code"), str):
        args["code"] = normalize_hyphen_code(args["code"])
    if name == "read_section" and args.setdefault("outline_only", False):
        args.pop("section_id", None)
    return name, json.dumps(args, sort_keys=True, ensure_ascii=False)


class Tools:
    def __init__(self, store):
        self.store = store

    def schemas(self):
        return [{"type": "function", "function": {
            "name": name, "description": description,
            "parameters": {"type": "object", "properties": properties,
                           "required": required, "additionalProperties": False}
        }} for name, (_, description, properties, required) in _TOOLS.items()]

    def call(self, name, args):
        args = validate_arguments(name, args)
        function = _TOOLS[name][0]
        result = function(self.store, **args)
        if name == "read_section":
            if "error" in result:
                raise ToolError(result["error"])
            return result["hits"]
        return result
