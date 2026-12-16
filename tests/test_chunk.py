from pathlib import Path

from app.documents import Block
from app.ingest.chunk import CHUNK_CHARS, MAX_TABLE_CHARS, chunk
from app.ingest.extract import extract


def sentences(n: int, start: int = 0) -> str:
    return " ".join(f"Sentence number {i} says something about the policy." for i in range(start, start + n))


def test_fixed_chunks_stay_under_the_limit_and_overlap() -> None:
    chunks = chunk([Block(1, "A", "text", sentences(60)), Block(2, "A", "text", sentences(60, 60))], "fixed")
    assert len(chunks) > 2
    assert all(len(c.text) <= CHUNK_CHARS for c in chunks)
    for before, after in zip(chunks, chunks[1:], strict=False):
        assert after.text[:60] in before.text


def test_fixed_chunks_know_the_pages_they_span() -> None:
    chunks = chunk([Block(1, "A", "text", "One. " * 100), Block(2, "B", "text", "Two. " * 100)], "fixed")
    assert (chunks[0].page_start, chunks[0].page_end, chunks[0].section_path) == (1, 2, "A")


def test_fixed_loses_no_text() -> None:
    blocks = [Block(p, "A", "text", sentences(40, p * 40)) for p in range(1, 5)]
    joined = " ".join(c.text for c in chunk(blocks, "fixed"))
    assert all(f"Sentence number {i} " in joined for i in range(40, 200))


def test_section_chunks_never_mix_sections() -> None:
    blocks = [Block(1, "A", "text", "First."), Block(1, "B", "text", "Second."), Block(2, "B", "text", "Third.")]
    chunks = chunk(blocks, "section")
    assert [(c.section_path, c.text) for c in chunks] == [("A", "First."), ("B", "Second.\n\nThird.")]
    assert (chunks[1].page_start, chunks[1].page_end) == (1, 2)


def test_section_splits_long_text_between_sentences() -> None:
    chunks = chunk([Block(1, "A", "text", sentences(200))], "section")
    assert len(chunks) > 1
    assert all(len(c.text) <= CHUNK_CHARS and c.text.endswith(".") for c in chunks)


def test_section_keeps_a_table_whole_even_over_the_chunk_size() -> None:
    table = "|Plan|Premium|\n|---|---|\n" + "\n".join(f"|Plan {i}|{i * 100}|" for i in range(300))
    assert CHUNK_CHARS < len(table) < MAX_TABLE_CHARS
    chunks = chunk([Block(1, "A", "text", "Before."), Block(1, "A", "table", table)], "section")
    assert [c.text for c in chunks if c.kind == "table"] == [table]


def test_a_table_too_big_to_embed_is_split_by_rows_with_its_header_repeated() -> None:
    table = "|Plan|Premium|\n|---|---|\n" + "\n".join(f"|Plan {i}|{i * 100}|" for i in range(3000))
    chunks = chunk([Block(1, "A", "table", table)], "section")
    assert len(chunks) > 1
    assert all(c.text.startswith("|Plan|Premium|\n|---|---|\n|Plan ") for c in chunks)


def test_the_embedded_text_carries_the_chunks_address(policy_pdf: Path) -> None:
    chunks = chunk(extract(policy_pdf).blocks, "section")
    assert chunks[1].embedding_text("Policy").startswith("Policy > Coverage > Maternity (p. 1)\nMaternity costs")
