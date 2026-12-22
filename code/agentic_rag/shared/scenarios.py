"""各实验只修改内存中的文档副本。默认使用独立的 SQLite 内存库。"""
from pathlib import Path
import re
from uuid import uuid4

from campus_pilot.index_store import IndexStore, upsert_document

CORPUS = Path(__file__).resolve().parents[1] / "campus_pilot" / "corpus"
SCENARIOS = ("all_raw_unfiltered", "spring_only", "dual_active_conflict",
             "cond_a_with_name", "cond_b_code_only", "cond_c_ambiguous_courses")


def read_document(path):
    """预置文档的文件头只使用单行标量。按 LF 读取，剥离文件头后再确定字符位置。"""
    source = path.read_text(encoding="utf-8-sig")
    header, separator, text = source.removeprefix("---\n").partition("\n---\n")
    if not source.startswith("---\n") or not separator:
        raise ValueError(f"{path.name} 缺少文档元数据")
    fields = {}
    for line in header.splitlines():
        key, sep, value = line.partition(":")
        if not sep:
            raise ValueError(f"{path.name} 文件头只能使用单行字段")
        value = value.strip().strip('"')
        fields[key.strip()] = {"true": True, "false": False, "null": None}.get(value, value)
    return dict(fields, text=text.lstrip("\n"))


def scenario_documents(scenario="cond_b_code_only"):
    if scenario not in SCENARIOS:
        raise ValueError(f"未知场景 {scenario}")
    for path in sorted(CORPUS.glob("*.md")):
        doc = read_document(path)
        if doc.get("optional_conflict_sample") and scenario != "dual_active_conflict":
            continue
        if scenario == "all_raw_unfiltered" and doc["source_type"] == "external_wiki":
            continue
        if scenario == "spring_only":
            if doc["doc_id"] == "notice_2026_autumn":
                continue
            if doc["doc_id"] == "notice_2026_spring":
                doc["status"] = "active"
        if scenario == "cond_a_with_name" and doc["doc_id"] == "notice_2026_autumn":
            doc["text"] = doc["text"].replace("`AI-101`", "`AI-101`《人工智能导论》")
        if scenario == "cond_c_ambiguous_courses" and doc["doc_id"] == "academic_handbook":
            row = "| AI-001 | 人工智能通识导论 | 通识教育中心 | 2.0 | 通识选修课 |\n"
            doc["text"] = re.sub(r"(?m)^\| AI-102 ", row + "| AI-102 ", doc["text"], count=1)
        yield doc


def _insert(store, doc, refresh):
    return upsert_document(store, doc["doc_id"], doc["title"], doc["text"], doc, refresh=refresh)


def import_autumn(store, *, refresh=True):
    """在同一进程接替春季通知。refresh=False 仅用于 X-2 的故障对照。"""
    return _insert(store, read_document(CORPUS / "notice_2026_autumn.md"), refresh)


def build_store(scenario="cond_b_code_only", *, data_dir=None, hybrid=False):
    """知禾使用持久库。即便指定同一工作目录，各实验变体也总从干净的场景起步。"""
    if scenario not in SCENARIOS:
        raise ValueError(f"未知场景 {scenario}")
    path = ":memory:"
    if data_dir is not None:
        directory = Path(data_dir)
        directory.mkdir(parents=True, exist_ok=True)
        if scenario != "cond_b_code_only":
            directory = directory / f"{scenario}-{uuid4().hex[:12]}"
            directory.mkdir()
        path = directory / "campus.sqlite"
    store = IndexStore(path, raw=scenario == "all_raw_unfiltered", hybrid=hybrid)
    try:
        for doc in scenario_documents(scenario):
            _insert(store, doc, refresh=False)
        store.refresh_active_snapshot()
        return store
    except BaseException:
        store.close()
        raise
