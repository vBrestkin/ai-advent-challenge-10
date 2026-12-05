"""Reproducible Markdown chunking and local SQLite vector indexes."""

import argparse
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import struct
import sys
import tempfile
from typing import Callable
from urllib.error import URLError
from urllib.request import Request, urlopen

MODEL = "qwen3-embedding:0.6b"
DEFAULT_SIZE = 96
DEFAULT_OVERLAP = 24
HEADING = re.compile(r"^\s*(#{1,6})\s+(\S.*)$")
FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
LIST = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+")
WORD = re.compile(r"\S+")
PROSE_WORD = re.compile(r"\b[\w-]+\b", re.UNICODE)
FUNCTION = re.compile(r"^\s*(?:(?:async\s+)?def|function)\s+", re.MULTILINE)
SENTENCE = re.compile(r"\S.*?(?:[.!?…](?=\s|$)|\Z)", re.DOTALL)
PARTS = ("sentence", "function", "code", "table", "list")


class EmbeddingError(RuntimeError):
    """The selected embedding backend did not return valid vectors."""


@dataclass(frozen=True)
class Block:
    kind: str
    start: int
    stop: int


@dataclass(frozen=True)
class Document:
    source: str
    title: str
    text: str
    blocks: tuple[Block, ...]


def line_kind(line):
    if FENCE.match(line):
        return "code"
    if HEADING.match(line):
        return "heading"
    if line.lstrip().startswith("|"):
        return "table"
    if LIST.match(line):
        return "list"
    return "prose"


def read_blocks(text):
    """Identify complete Markdown units using character offsets."""
    lines = text.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    blocks = []
    i = 0
    while i < len(lines):
        if not lines[i].strip():
            i += 1
            continue
        start = i
        kind = line_kind(lines[i])
        i += 1
        if kind == "code":
            marker = FENCE.match(lines[start])[1]
            while i < len(lines):
                line = lines[i].strip()
                i += 1
                if len(line) >= len(marker) and set(line) == {marker[0]}:
                    break
            if FUNCTION.search("".join(lines[start:i])):
                kind = "function"
        elif kind != "heading":
            while i < len(lines) and lines[i].strip():
                if line_kind(lines[i]) != kind and not (kind == "list" and lines[i].startswith("  ")):
                    break
                i += 1
        end = offsets[i - 1] + len(lines[i - 1].rstrip())
        blocks.append(Block(kind, offsets[start], end))
    return tuple(blocks)


def read_document(root, path):
    path, root = Path(path), Path(root)
    text = path.read_text(encoding="utf-8")
    source = path.relative_to(root).as_posix()
    blocks = read_blocks(text)
    title = next((HEADING.match(text[b.start:b.stop])[2] for b in blocks if b.kind == "heading"), path.stem)
    return Document(source, title, text, blocks)


def fixed_spans(document, size, overlap):
    tokens = list(WORD.finditer(document.text))
    cursor = 0
    while cursor < len(tokens):
        end = min(len(tokens), cursor + size)
        yield tokens[cursor].start(), tokens[end - 1].end()
        if end == len(tokens):
            break
        cursor = end - overlap


def structure_spans(document, size):
    start, stop = None, None
    words = 0
    pending_heading = False
    for block in document.blocks:
        length = len(WORD.findall(document.text[block.start:block.stop]))
        if start is not None and not pending_heading and (block.kind == "heading" or words + length > size):
            yield start, stop
            start, words = None, 0
        if start is None:
            start = block.start
        stop = block.stop
        words += length
        pending_heading = block.kind == "heading"
    if start is not None:
        yield start, stop


def structural_units(document):
    units = []
    for block in document.blocks:
        if block.kind == "prose":
            for sentence in SENTENCE.finditer(document.text[block.start:block.stop]):
                units.append(Block("sentence", block.start + sentence.start(), block.start + sentence.end()))
        elif block.kind in PARTS:
            units.append(block)
    return units


def chunk_document(document, strategy, size=DEFAULT_SIZE, overlap=DEFAULT_OVERLAP):
    if type(size) is not int or type(overlap) is not int or not 0 <= overlap < size:
        raise ValueError("Use chunk size > overlap >= 0.")
    if strategy not in {"fixed", "structure"}:
        raise ValueError("Unknown chunking strategy.")
    spans = fixed_spans(document, size, overlap) if strategy == "fixed" else structure_spans(document, size)
    units = structural_units(document)
    headings = [
        (block.start, HEADING.match(document.text[block.start:block.stop])[2])
        for block in document.blocks
        if block.kind == "heading" and not document.text[block.start:block.stop].startswith("# ")
    ]
    chunks = []
    for start, stop in spans:
        text = document.text[start:stop]
        sections = [heading for position, heading in headings if position <= start]
        if not sections:
            sections = [heading for position, heading in headings if start < position < stop][:1]
        section = sections[-1] if sections else document.title
        start_breaks = {unit.kind for unit in units if unit.start < start < unit.stop}
        end_breaks = {unit.kind for unit in units if unit.start < stop < unit.stop}
        overlaps_body = any(
            block.kind != "heading" and block.start < stop and block.stop > start
            for block in document.blocks
        )
        identifier = hashlib.sha256(f"{strategy}\0{document.source}\0{start}\0{stop}\0{text}".encode()).hexdigest()[:16]
        chunks.append({
            "chunk_id": f"{strategy}-{identifier}",
            "source": document.source,
            "title": document.title,
            "section": section,
            "text": text,
            "start": start,
            "stop": stop,
            "words": len(WORD.findall(text)),
            "breaks": sorted(start_breaks | end_breaks),
            "contextless": bool(start_breaks) or not overlaps_body,
        })
    return chunks


def normalize(vector):
    if not isinstance(vector, (list, tuple)) or not vector:
        raise EmbeddingError("Empty embedding vector.")
    if any(type(value) not in {int, float} or not math.isfinite(value) for value in vector):
        raise EmbeddingError("Malformed embedding vector.")
    norm = math.hypot(*vector)
    if not math.isfinite(norm) or norm <= 0:
        raise EmbeddingError("Invalid embedding vector norm.")
    return [value / norm for value in vector]


def validated_vectors(rows, count):
    if not isinstance(rows, list) or len(rows) != count:
        raise EmbeddingError("Wrong embedding count returned.")
    vectors = [normalize(row) for row in rows]
    if len({len(row) for row in vectors}) > 1:
        raise EmbeddingError("Inconsistent embedding vector dimensions.")
    return vectors


def embed(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    if not all(isinstance(value, str) and value.strip() for value in texts):
        raise EmbeddingError("Empty embedding input.")
    endpoint = os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434"
    if "://" not in endpoint:
        endpoint = "http://" + endpoint
    result = []
    for offset in range(0, len(texts), 24):
        batch = texts[offset:offset + 24]
        data = json.dumps({"model": MODEL, "input": batch, "truncate": False}).encode()
        request = Request(endpoint.rstrip("/") + "/api/embed", data=data,
                          headers={"Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=90) as response:
                payload = json.load(response)
        except (URLError, TimeoutError, OSError, ValueError) as error:
            raise EmbeddingError(f"Ollama embedding request failed: {error}") from error
        if not isinstance(payload, dict):
            raise EmbeddingError("Malformed Ollama embedding response.")
        result.extend(validated_vectors(payload.get("embeddings"), len(batch)))
    return validated_vectors(result, len(texts))


def write_index(path, chunks, *, strategy, model, embedding_fn: Callable = embed):
    if not chunks:
        raise ValueError("Cannot index an empty corpus.")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    inputs = [f"{c['title']}\n{c['section']}\n{c['text']}" for c in chunks]
    vectors = validated_vectors(embedding_fn(inputs), len(chunks))
    dim = len(vectors[0])
    fd, temporary_name = tempfile.mkstemp(suffix=".sqlite3.tmp", dir=path.parent)
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        with closing(sqlite3.connect(temporary)) as database, database:
            database.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            database.executemany("INSERT INTO meta VALUES (?, ?)", [
                ("format", "rag21-v1"), ("strategy", strategy), ("model", model), ("dimensions", str(dim)),
            ])
            database.execute(
                """CREATE TABLE chunks (
                    chunk_id TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT NOT NULL,
                    section TEXT NOT NULL, text TEXT NOT NULL, start INTEGER NOT NULL,
                    stop INTEGER NOT NULL, words INTEGER NOT NULL, breaks TEXT NOT NULL,
                    contextless INTEGER NOT NULL, embedding BLOB NOT NULL
                )"""
            )
            database.executemany(
                "INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    (
                        c["chunk_id"], c["source"], c["title"], c["section"], c["text"],
                        c["start"], c["stop"], c["words"], json.dumps(c["breaks"]),
                        int(c["contextless"]), struct.pack(f"<{dim}f", *vector),
                    )
                    for c, vector in zip(chunks, vectors, strict=True)
                ),
            )
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def load_index(path) -> list[dict]:
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as database:
        database.row_factory = sqlite3.Row
        meta = dict(database.execute("SELECT key, value FROM meta"))
        if meta.get("format") != "rag21-v1":
            raise ValueError("Unsupported index format.")
        dim = int(meta["dimensions"])
        results = []
        for row in database.execute("SELECT * FROM chunks ORDER BY source, start, stop"):
            item = dict(row)
            item["embedding"] = list(struct.unpack(f"<{dim}f", item["embedding"]))
            item["breaks"] = json.loads(item["breaks"])
            item["contextless"] = bool(item["contextless"])
            results.append(item)
        return results


def summarize(chunks):
    sizes = [c["words"] for c in chunks]
    breaks = Counter(kind for chunk in chunks for kind in chunk["breaks"])
    return {
        "chunks": len(chunks), "words_min": min(sizes), "words_max": max(sizes),
        "words_mean": round(sum(sizes) / len(sizes), 2),
        "broken": {kind: breaks[kind] for kind in PARTS},
        "any_break": sum(bool(c["breaks"]) for c in chunks),
        "contextless": sum(c["contextless"] for c in chunks),
    }


def build(corpus, output, size=DEFAULT_SIZE, overlap=DEFAULT_OVERLAP):
    corpus, output = Path(corpus), Path(output)
    documents = [read_document(corpus, path) for path in sorted(corpus.rglob("*.md"))]
    if not documents or not any(document.blocks for document in documents):
        raise ValueError("No Markdown documents to index.")
    words = sum(len(PROSE_WORD.findall(document.text)) for document in documents)
    report = {
        "model": MODEL, "documents": len(documents), "source_words": words,
        "pages_at_250_words": round(words / 250, 2), "target_words": size,
        "fixed_overlap_words": overlap, "strategies": {},
    }
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".index-build-", dir=output) as temporary:
        stage = Path(temporary)
        for strategy in ("fixed", "structure"):
            chunks = [c for doc in documents for c in chunk_document(doc, strategy, size, overlap)]
            path = stage / f"{strategy}.sqlite3"
            write_index(path, chunks, strategy=strategy, model=MODEL)
            report["strategies"][strategy] = {
                **summarize(chunks), "index_file": path.name, "size_bytes": path.stat().st_size,
            }
        summary = stage / "comparison.json"
        summary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for filename in ("fixed.sqlite3", "structure.sqlite3", "comparison.json"):
            (stage / filename).replace(output / filename)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="День 21. Две версии индекса документов.")
    parser.add_argument("--corpus", type=Path, default=Path("corpus"))
    parser.add_argument("--out", type=Path, default=Path("submission"))
    parser.add_argument("--size", type=int, default=DEFAULT_SIZE)
    parser.add_argument("--overlap", type=int, default=DEFAULT_OVERLAP)
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
    log = args.out / (timestamp + "-index.log")
    try:
        result = json.dumps(build(args.corpus, args.out, args.size, args.overlap), ensure_ascii=False, indent=2)
    except (EmbeddingError, ValueError, OSError, sqlite3.Error) as error:
        result = str(error)
        log.write_text(result + "\n", encoding="utf-8")
        print(result, file=sys.stderr)
        return 1
    log.write_text(result + "\n", encoding="utf-8")
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
