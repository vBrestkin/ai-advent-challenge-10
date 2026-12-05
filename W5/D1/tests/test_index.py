import io
import json
import sqlite3
from urllib.error import URLError

import pytest
from pytest_bdd import given, scenarios, then, when

from rag21 import index

scenarios("chunking.feature")


@given("a Markdown note with a sentence, function, table and list", target_fixture="note")
def note(tmp_path):
    path = tmp_path / "office.md"
    path.write_text(
        "# Учебная заметка\n\n## Подготовка\n\n"
        "Бумажный макет вынимают из серого ящика и отмечают знаком учебного отдела.\n\n"
        "```python\ndef assemble_note(label, part):\n"
        "    return {'label': label, 'part': part, 'state': 'ready'}\n```\n\n"
        "| Режим | Отметки на контрольном листе |\n"
        "| --- | --- |\n"
        "| Утро | Красная и жёлтая отметка |\n"
        "| Вечер | Синяя и зелёная отметка |\n\n"
        "- Возьмите бумажный лист из верхнего кармана.\n"
        "- Верните ярлык в нижнее отделение сейфа.\n",
        encoding="utf-8",
    )
    return path


@when("both chunking strategies run with a small target", target_fixture="comparison")
def policies(note):
    document = index.read_document(note.parent, note)
    return {
        mode: index.chunk_document(document, mode, size=7, overlap=2)
        for mode in ("fixed", "structure")
    }


@then("the structural version keeps whole units and the fixed version reports breaks")
def whole_units(comparison):
    structure = comparison["structure"]
    fixed = comparison["fixed"]
    assert {chunk["section"] for chunk in structure} == {"Подготовка"}
    assert all(not chunk["breaks"] and not chunk["contextless"] for chunk in structure)
    broken = {part for chunk in fixed for part in chunk["breaks"]}
    assert broken == {"sentence", "function", "table", "list"}
    assert any(chunk["contextless"] for chunk in fixed)
    assert any("def assemble_note" in chunk["text"] and "'ready'" in chunk["text"] for chunk in structure)


@when("the structural chunks are indexed with test embeddings", target_fixture="index_file")
def save_index(note, tmp_path):
    document = index.read_document(note.parent, note)
    chunks = index.chunk_document(document, "structure", size=24, overlap=5)
    target = tmp_path / "catalog.sqlite3"
    index.write_index(
        target, chunks, strategy="structure", model="test",
        embedding_fn=lambda texts: [[3, 4] for _ in texts],
    )
    return target


@then("opening the index restores the chunks with metadata and unit vectors")
def restored(index_file):
    chunks = index.load_index(index_file)
    assert chunks and all(item["embedding"] == [0.6000000238418579, 0.800000011920929] for item in chunks)
    assert all(item["source"] == "office.md" and item["title"] == "Учебная заметка" for item in chunks)
    assert len({item["chunk_id"] for item in chunks}) == len(chunks)
    with sqlite3.connect(index_file) as db:
        assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)


@given("a mock embedding endpoint that returns bad data")
def bad_backend(monkeypatch):
    class Response(io.BytesIO):
        pass

    monkeypatch.setattr(index, "urlopen", lambda *a, **k: Response(json.dumps(
        {"embeddings": [[float("nan"), 0]]}
    ).encode()))


@when("the caller asks for embeddings", target_fixture="error")
def request():
    try:
        index.embed(["учебный запрос"])
    except index.EmbeddingError as error:
        return str(error)


@then("a descriptive error is returned")
def error_message(error):
    assert error and "vector" in error.lower()


def test_given_network_is_down_when_requesting_embeddings_then_raise_clear_error(monkeypatch):
    def unavailable(*_, **__):
        raise URLError("blocked test connection")

    monkeypatch.setattr(index, "urlopen", unavailable)
    with pytest.raises(index.EmbeddingError, match="Ollama"):
        index.embed(["заказ"])


def test_given_invalid_vectors_when_rebuilding_then_keep_existing_database(tmp_path):
    target = tmp_path / "index.sqlite3"
    document = index.read_document(tmp_path, write_note(tmp_path))
    chunks = index.chunk_document(document, "fixed")
    index.write_index(target, chunks, strategy="fixed", model="test",
                      embedding_fn=lambda texts: [[1, 0] for _ in texts])
    original = target.read_bytes()
    with pytest.raises(index.EmbeddingError):
        index.write_index(target, chunks, strategy="fixed", model="test",
                          embedding_fn=lambda texts: [[0, 0] for _ in texts])
    assert target.read_bytes() == original


def write_note(directory):
    path = directory / "small.md"
    path.write_text("# Text\n\nA valid prose chunk.", encoding="utf-8")
    return path


def test_given_two_existing_indexes_when_second_build_fails_then_preserve_both(tmp_path, monkeypatch):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    write_note(corpus)
    output = tmp_path / "submission"
    output.mkdir()
    for name in ("fixed.sqlite3", "structure.sqlite3", "comparison.json"):
        (output / name).write_bytes(b"existing version")

    def one_failure(path, chunks, *, strategy, model):
        if strategy == "structure":
            raise index.EmbeddingError("backend unavailable")
        path.write_bytes(b"new version")

    monkeypatch.setattr(index, "write_index", one_failure)
    with pytest.raises(index.EmbeddingError):
        index.build(corpus, output)
    assert all(path.read_bytes() == b"existing version" for path in output.iterdir())
