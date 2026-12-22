"""X.2 文档状态、标题树和混合索引。所有位置均为去掉文件头后正文的 [start, end)。"""
from collections import Counter
from dataclasses import dataclass, asdict
from functools import lru_cache
from hashlib import sha256
from math import log1p
import os
import re
import sqlite3
from threading import RLock
import unicodedata


@dataclass(frozen=True)
class DocumentMeta:
    source_type: str
    status: str = "active"
    effective_date: str = ""
    supersedes: str | None = None


def normalize_hyphen_code(text):
    text = unicodedata.normalize("NFKC", text).upper()
    return re.sub(r"\s*[-‐‑‒–—−]\s*", "-", text)


def terms(text):
    """沿用第四章的中文相邻双字；有连字符的完整编号作为一个词项。"""
    text = normalize_hyphen_code(text)
    yield from re.findall(r"[A-Z0-9]+(?:-[A-Z0-9]+)*", text)
    for part in re.findall(r"[\u4e00-\u9fff]+", text):
        if len(part) == 1:
            yield part
        for i in range(len(part) - 1):
            yield part[i:i+2]


def fixed_windows(text, size=420, overlap=100):
    """X-1 有意忽略目录、表格与父章前提。"""
    if not 0 <= overlap < size:
        raise ValueError("重叠长度须小于窗口长度")
    for start in range(0, len(text), size - overlap):
        end = min(start + size, len(text))
        yield start, end
        if end == len(text):
            break


def _span(doc_id, path, sid, kind, text, start, end, prefix=""):
    return dict(doc_id=doc_id, section_id=sid, section_path=path, kind=kind,
                text=text[start:end], start=start, end=end, prefix=prefix,
                chunk_id=f"{doc_id}:{start}-{end}")


def prefix_span(section, match, kind):
    """把表头或附注在小节内的位置转成全文坐标，合成的目录路径不参与摘录。"""
    base = section["start"]
    return dict(kind=kind, text=match.group(), start=base + match.start(), end=base + match.end())


def table_context(section):
    """切片检索与精确查号使用同一张表的表头和附注。"""
    header = re.search(r"(?m)^\|[^\n]+\|\n\|[ :|\-]+\|", section["text"])
    note = re.search(r"(?m)^\*{0,2}附注\*{0,2}[：:].*", section["text"])
    return header, note


def _split_section(doc_id, text, section, size):
    """正文按整行切分。附带的表头和附注单独定位，不改变正文的原文区间。"""
    start, end = section["start"], section["end"]
    path = section["section_path"]
    header, note = table_context(section)
    while start < end:
        cut = min(end, start + size)
        if cut < end:
            line = text.rfind("\n", start, cut + 1)
            if line > start:
                cut = line
        spans = []
        if header and start >= section["start"] + header.end() and text[start] == "|":
            spans.append(prefix_span(section, header, "table_header"))
        if header and note and cut <= section["start"] + note.start():
            spans.append(prefix_span(section, note, "table_note"))
        prefix = "\n".join([f"[{path}]"] + [s["text"] for s in spans])
        hit = _span(doc_id, path, section["section_id"], "chunk", text, start, cut, prefix)
        hit["prefix_spans"] = spans
        yield hit
        start = cut
        while start < end and text[start] == "\n":
            start += 1


def parse_hierarchical_chunks(doc_id, title, text, size=360):
    """标题节点只保存自己的导语和正文，读取父章时不把兄弟小节一起取出。"""
    if size < 1:
        raise ValueError("切片长度须为正数")
    headings = list(re.finditer(r"(?m)^(#{1,6})[ \t]+(.+)$", text))
    sections, chunks = {}, []
    stack, counters = [], Counter()
    if not headings or headings[0].start() > 0:
        headings.insert(0, None)
    for i, heading in enumerate(headings):
        level = len(heading[1]) if heading else 1
        label = heading[2].strip() if heading else title
        start = heading.start() if heading else 0
        limit = headings[i+1].start() if i+1 < len(headings) else len(text)
        end = start + len(text[start:limit].rstrip())
        while stack and stack[-1][0] >= level:
            stack.pop()
        parent = stack[-1][1] if stack else None
        counters[parent] += 1
        # 第 3 章、3.2 有显式编号。未编号的并列标题按出现次序分配。
        number = re.match(r"(?:第\s*)?(\d+(?:\.\d+)*)(?:\s|章|节|条|$)", label)
        serial = str(counters[parent])
        sid = "0" if level == 1 else number[1] if number else serial
        if parent not in (None, "0") and "." not in sid:
            sid = f"{parent}.{sid}"
        if sid in sections:
            sid = f"{sid}-{i}"
        path = " > ".join([name for _, _, name in stack] + [label])
        stack.append((level, sid, label))
        sec = _span(doc_id, path, sid, "section", text, start, end)
        sec["parent_id"] = parent
        sections[sid] = sec
        # 章首导语按目录保留，留给 read_section 回读；只索引叶节及文档导言。
        has_child = i+1 < len(headings) and len(headings[i+1][1]) > level
        if (level == 1 or not has_child) and (not heading or end > heading.end()):
            chunks.extend(_split_section(doc_id, text, sec, size))
    return sections, chunks


def _indexed_text(hit):
    return (hit["prefix"] + "\n" + hit["text"]).strip()


class _Models:
    """仅完整混合检索加载模型。CPU、权重版本与查询前缀沿用第 4 章。"""
    def __init__(self, embedding_path, reranker_path):
        try:
            from sentence_transformers import SentenceTransformer, CrossEncoder
        except ImportError as error:
            raise RuntimeError("请安装 campus_pilot/requirements.txt 或切换 --lexical-only") from error
        self.encoder = SentenceTransformer(
            embedding_path or "BAAI/bge-small-zh-v1.5", device="cpu", trust_remote_code=False,
            local_files_only=bool(embedding_path),
            revision=None if embedding_path else "7999e1d3359715c523056ef9478215996d62a620")
        self.cross = CrossEncoder(
            reranker_path or "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", device="cpu",
            trust_remote_code=False, max_length=512, local_files_only=bool(reranker_path),
            revision=None if reranker_path else "1427fd652930e4ba29e8149678df786c240d8825")
        self.vectors = {}
        self.lock = RLock()
        self.rerank_lock = RLock()

    def encode(self, texts):
        with self.lock:
            return self.encoder.encode(texts, normalize_embeddings=True, batch_size=8,
                                       show_progress_bar=False)

    def rerank(self, query, texts):
        with self.rerank_lock:
            return self.cross.rank(query, texts, batch_size=2, show_progress_bar=False)

    def embed_chunks(self, texts):
        with self.lock:
            missing = list(dict.fromkeys(t for t in texts if t not in self.vectors))
            if missing:
                self.vectors.update(zip(missing, self.encode(missing), strict=True))
            matrix = [self.vectors[t] for t in texts]
            # 过期向量可以缓存；活动矩阵只保留当前候选的行。
            if len(self.vectors) > max(1024, 2 * len(texts)):
                self.vectors = dict(zip(texts, matrix))
            return matrix


@lru_cache(maxsize=1)
def _load_models(embedding_path, reranker_path):
    return _Models(embedding_path, reranker_path)


class Snapshot:
    """索引、原文定位信息和层级目录作为同一版本发布。"""
    def __init__(self, docs, raw, models):
        self.models = models
        self.sections, self.chunks = {}, []
        for doc in docs:
            if not raw and doc["status"] != "active":
                continue
            doc_id, title, text = doc["doc_id"], doc["title"], doc["text"]
            meta = {k: v for k, v in doc.items() if k != "text"}
            sections, chunks = parse_hierarchical_chunks(doc_id, title, text)
            self.sections[doc_id] = {sid: {**meta, **s} for sid, s in sections.items()}
            if raw:
                chunks = [_span(doc_id, "", "", "chunk", text, a, b) for a, b in fixed_windows(text)]
            self.chunks.extend({**meta, **hit} for hit in chunks)
        texts = [_indexed_text(c) for c in self.chunks]
        self.tokens = [Counter(terms(t)) for t in texts]
        self.vectors = models.embed_chunks(texts) if models else []

    def _bm25(self, query, rows):
        """先限制知识源，再在选中的行上计算 BM25。"""
        n = len(rows)
        lengths = {i: self.tokens[i].total() for i in rows}
        avg = sum(lengths.values()) / n or 1
        scores = Counter()
        for word in sorted(set(terms(query))):
            df = sum(word in self.tokens[i] for i in rows)
            idf = log1p((n - df + 0.5) / (df + 0.5))
            for i in rows:
                tf = self.tokens[i][word]
                if tf:
                    scores[i] += idf * tf * 2.5 / (tf + 1.5 * (0.25 + 0.75 * lengths[i] / avg))
        return scores

    def search(self, query, source_types, top_k):
        rows = [i for i, c in enumerate(self.chunks) if c["source_type"] in source_types]
        if not rows or not query.strip():
            return []
        lexical = self._bm25(query, rows)
        rank = sorted(lexical, key=lexical.get, reverse=True)
        if self.models is None:
            return [dict(self.chunks[i], score=lexical[i]) for i in rank[:top_k]]

        vector = self.models.encode(["为这个句子生成表示以用于检索相关文章：" + query])[0]
        dense = sorted(rows, key=lambda i: float(self.vectors[i] @ vector), reverse=True)
        fusion = Counter()
        for ranking in (rank, dense):
            for pos, i in enumerate(ranking[:20], 1):
                fusion[i] += 1 / (60 + pos)
        pool = [i for i, _ in fusion.most_common(20)]
        pairs = [_indexed_text(self.chunks[i]) for i in pool]
        reranked = self.models.rerank(query, pairs)
        hits = []
        for row in reranked[:top_k]:
            i = pool[row["corpus_id"]]
            hits.append(dict(self.chunks[i], score=float(row["score"]), fusion_score=fusion[i]))
        return hits


class IndexStore:
    """SQLite 是当前状态的依据，检索只访问最近发布的一份快照。"""
    def __init__(self, path=":memory:", *, raw=False, hybrid=False):
        self.raw, self.hybrid = raw, hybrid
        self.models = _load_models(os.getenv("EMBEDDING_MODEL_PATH"),
                                   os.getenv("RERANKER_MODEL_PATH")) if hybrid else None
        self.lock = RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS documents(
                doc_id TEXT PRIMARY KEY, title TEXT, text TEXT, version TEXT,
                source_type TEXT, status TEXT CHECK(status IN ('active','deprecated')),
                effective_date TEXT, supersedes TEXT)""")
        self.refresh_active_snapshot()

    def documents(self):
        with self.lock:
            return [dict(row) for row in self.db.execute("SELECT * FROM documents ORDER BY doc_id")]

    def get_text(self, doc_id):
        with self.lock:
            row = self.db.execute("SELECT text FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
            if row is None:
                raise KeyError(doc_id)
            return row[0]

    def is_active(self, doc_id, version=None):
        with self.lock:
            row = self.db.execute("SELECT status,version FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
            return bool(row and row["status"] == "active" and (version is None or version == row["version"]))

    def refresh_active_snapshot(self):
        with self.lock:
            self.snapshot = Snapshot(self.documents(), self.raw, self.models)
            self.pending_refresh = False

    def chunks(self):
        return [dict(hit) for hit in self.snapshot.chunks]

    def get_outline(self, doc_id):
        return [{k: sec[k] for k in ("section_id", "section_path", "start", "end")}
                for sec in self.snapshot.sections.get(doc_id, {}).values()]

    def search_campus(self, query, top_k=4, source_type=None):
        from campus_pilot.tools import search_campus
        return search_campus(self, query, source_type, top_k)

    def set_status(self, doc_id, status):
        with self.lock:
            with self.db:
                if not self.db.execute("UPDATE documents SET status=? WHERE doc_id=?",
                                       (status, doc_id)).rowcount:
                    raise KeyError(doc_id)
                candidate = Snapshot(self.documents(), self.raw, self.models)
            self.snapshot = candidate
            self.pending_refresh = False

    def close(self):
        with self.lock:
            self.db.close()


def upsert_document(kb_store, doc_id, title, text, meta, *, refresh=True):
    """X-2 的故障对照允许只更新数据库。正常写入在事务成功后整体交换快照。"""
    if isinstance(meta, DocumentMeta):
        meta = asdict(meta)
    values = dict(doc_id=doc_id, title=title, text=text,
                  version=sha256(text.encode("utf-8")).hexdigest(),
                  source_type=meta["source_type"], status=meta.get("status", "active"),
                  effective_date=meta.get("effective_date", ""), supersedes=meta.get("supersedes"))
    prior = values["supersedes"]
    if prior == doc_id:
        raise ValueError("文档不能接替自身")
    with kb_store.lock:
        with kb_store.db as db:
            old = db.execute("SELECT * FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
            if old and dict(old) == values:
                if refresh and kb_store.pending_refresh:
                    kb_store.refresh_active_snapshot()
                return {"status": "unchanged", "doc_id": doc_id}
            if prior and values["status"] == "active":
                db.execute("UPDATE documents SET status='deprecated' WHERE doc_id=?", (prior,))
            db.execute("""INSERT OR REPLACE INTO documents
                (doc_id,title,text,version,source_type,status,effective_date,supersedes)
                VALUES (:doc_id,:title,:text,:version,:source_type,:status,:effective_date,:supersedes)""",
                       values)
            if refresh:
                candidate = Snapshot(kb_store.documents(), kb_store.raw, kb_store.models)
        if refresh:
            kb_store.snapshot = candidate
        kb_store.pending_refresh = not refresh
    return {"status": "updated", "doc_id": doc_id, "version_hash": values["version"]}
