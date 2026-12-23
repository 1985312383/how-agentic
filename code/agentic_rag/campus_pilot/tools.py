"""X.2 四个互补检索与阅读工具：共享活动快照，严守校内规章与外部百科来源边界。"""
from copy import deepcopy
import json
from math import isfinite
import re

from campus_pilot.index_store import normalize_hyphen_code, prefix_span, table_context

CAMPUS = ("handbook", "term_notice")


class ToolError(ValueError):
    """可由规划器观察并在下一轮修正的参数或章节定位错误。"""


def _sources(source_type):
    if source_type is None:
        return CAMPUS
    if source_type not in CAMPUS:
        raise ToolError("校内检索 source_type 仅接受 handbook 或 term_notice")
    return (source_type,)


def search_campus(kb_store, query, source_type=None, top_k=4):
    return kb_store.snapshot.search(query, _sources(source_type), top_k)


def search_wiki(kb_store, concept, top_k=4):
    return kb_store.snapshot.search(concept, ("external_wiki",), top_k)


def lookup_identifier(kb_store, code, source_type=None, top_k=4):
    """精确匹配独立课程代码、表格编号或文号：表内自动附带表头与附注，通知保留完整条款。"""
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
            if sec["source_type"] not in sources or not pattern.search(normalize_hyphen_code(sec["text"])):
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
                        start, end = sec["start"] + row.start(), sec["start"] + row.end()
                        matched_rows.append(dict(
                            hit,
                            text=row.group(),
                            start=start,
                            end=end,
                            prefix="\n".join([hit["prefix"], *(s["text"] for s in spans)]),
                            prefix_spans=spans,
                            chunk_id=f"{hit['doc_id']}:{start}-{end}",
                        ))
            hits.extend(matched_rows or [hit])
    hits.sort(key=lambda h: (h["source_type"] != "term_notice", not h["text"].startswith("|")))
    return hits[:top_k]


def read_section(kb_store, doc_id, section_id=None, outline_only=False):
    """按目录树查看文档大纲，或展开目标小节并沿父节点链自动带回上级章首适用前提。"""
    sections = kb_store.snapshot.sections.get(doc_id)
    if not sections:
        return {"error": "目标文档不存在或已停用，请重新检索现行资料"}
    entry = next(iter(sections.values()))
    if entry["source_type"] not in CAMPUS or not kb_store.is_active(doc_id, entry["version"]):
        return {"error": "目标文档不在当前校内活动索引中"}
    if outline_only:
        outline = [{k: s[k] for k in ("section_id", "section_path")} for s in sections.values()]
        return {
            "doc_id": doc_id,
            "outline": outline,
            "hits": [dict(entry, kind="outline", start=0, end=0, text="", chunk_id=f"{doc_id}:outline", outline=outline)],
        }
    sec = sections.get(str(section_id))
    if not sec:
        return {"error": "小节不存在，请先用 outline_only=true 查看该文档目录"}
    hits = [dict(sec)]
    seen, parent_id = {sec["section_id"], "0", None}, sec["parent_id"]
    while parent_id not in seen:
        seen.add(parent_id)
        parent = sections.get(parent_id)
        if not parent:
            break
        if "\n" in parent["text"]:
            hits.append(dict(parent, kind="parent_guard"))
        parent_id = parent["parent_id"]
    return {
        "doc_id": doc_id,
        "section_path": sec["section_path"],
        "content": sec["text"],
        "parent_guard": "\n\n".join(h["text"] for h in hits[1:]),
        "hits": hits,
    }


_STRING = {"type": "string"}
_SOURCE = {"type": "string", "enum": list(CAMPUS)}
_LIMIT = {"type": "integer", "minimum": 1, "maximum": 10}
_TOOLS = {
    "search_campus": (
        search_campus,
        "检索本校现行规章与通知（词项+向量混合重排）。口语提问请先改写为规范业务词；多跳题先查上位规则。",
        {"query": _STRING, "source_type": _SOURCE, "top_k": _LIMIT},
        ["query"],
    ),
    "lookup_identifier": (
        lookup_identifier,
        "按精确课程代码、表格编号或文号定位（如 AI-101、CS-204、JW-03）。code 参数只填剥离修饰词后的纯编号。",
        {"code": _STRING, "source_type": _SOURCE, "top_k": _LIMIT},
        ["code"],
    ),
    "read_section": (
        read_section,
        "查看校内文档目录大纲（outline_only=true），或按 section_id（如 '3.2'）展开正文并自动带回上级章首适用前提 parent_guard。",
        {"doc_id": _STRING, "section_id": _STRING, "outline_only": {"type": "boolean"}},
        ["doc_id"],
    ),
    "search_wiki": (
        search_wiki,
        "检索通用学科概念与计算公式百科（如学分绩点加权公式）。严禁将其中的示例数值当作本校规章依据。",
        {"concept": _STRING, "top_k": _LIMIT},
        ["concept"],
    ),
}


def validate_arguments(name, args):
    if not isinstance(name, str) or name not in _TOOLS or not isinstance(args, dict):
        raise ToolError("无效的检索工具或参数对象")
    _, _, properties, required = _TOOLS[name]
    if args.keys() - properties.keys():
        raise ToolError(f"{name} 含未知参数，仅支持 {', '.join(properties)}")
    clean = {k: v for k, v in args.items() if v is not None}
    for key in required:
        if key not in clean:
            raise ToolError(f"{name} 缺少必填参数 {key}")
    for key, val in clean.items():
        spec, kind = properties[key], properties[key]["type"]
        if kind == "string":
            if not isinstance(val, str) or not val.strip() or len(val) > 512:
                raise ToolError(f"{key} 须为 1～512 字符的非空字符串")
        elif kind == "boolean":
            if type(val) is not bool:
                raise ToolError(f"{key} 须为布尔值")
        elif kind in ("integer", "number"):
            if type(val) is not int and not (kind == "number" and type(val) is float and isfinite(val)):
                raise ToolError(f"{key} 须为{'整数' if kind == 'integer' else '有限数值'}")
            if ("minimum" in spec and val < spec["minimum"]) or ("maximum" in spec and val > spec["maximum"]):
                raise ToolError(f"{key} 超出允许范围 [{spec.get('minimum')}, {spec.get('maximum')}]")
        if "enum" in spec and val not in spec["enum"]:
            raise ToolError(f"{key} 仅允许取值 {spec['enum']}")
    if name == "read_section":
        if clean.get("outline_only"):
            clean.pop("section_id", None)
        elif "section_id" not in clean:
            raise ToolError("请提供 section_id，或设置 outline_only=true 先查看文档目录")
    return clean


def fingerprint(call):
    name = call["name"]
    args = {k: " ".join(v.casefold().split()) if isinstance(v, str) else v for k, v in call["arguments"].items() if v is not None}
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

    def schemas(self, only=None):
        items = [(k, v) for k, v in _TOOLS.items() if only is None or k in only]
        return [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": desc,
                    "parameters": {
                        "type": "object",
                        "properties": deepcopy(props),
                        "required": list(req),
                        "additionalProperties": False,
                    },
                },
            }
            for name, (_, desc, props, req) in items
        ]

    def call(self, name, args):
        clean = validate_arguments(name, args)
        result = _TOOLS[name][0](self.store, **clean)
        if name == "read_section":
            if "error" in result:
                raise ToolError(result["error"])
            return result["hits"]
        return result
