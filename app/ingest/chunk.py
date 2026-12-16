"""Split a document's blocks into chunks, two ways, so the two can be measured against each other.

fixed     about 500 tokens with 80 of overlap, wherever the text happens to break. This is the baseline.
section   one chunk per section; long sections split between paragraphs; a table is never cut.

Every chunk keeps the pages and section it came from, because the answer has to cite them.
"""

import re
from collections.abc import Iterator
from itertools import groupby

from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.documents import Block, Chunk, Strategy

CHUNK_TOKENS = 500
OVERLAP_TOKENS = 80
# Titan's tokenizer isn't public, so sizes are planned in characters. Titan reports the real count for every chunk it
# embeds, and that is what gets stored (n_tokens).
CHARS_PER_TOKEN = 4
CHUNK_CHARS = CHUNK_TOKENS * CHARS_PER_TOKEN
OVERLAP_CHARS = OVERLAP_TOKENS * CHARS_PER_TOKEN
# Titan Text Embeddings V2 takes at most 8,192 tokens and 50,000 characters. A table longer than this is split by rows,
# with its header repeated.
MAX_TABLE_CHARS = 20_000


def chunk(blocks: list[Block], strategy: Strategy) -> list[Chunk]:
    return list(_fixed(blocks) if strategy == "fixed" else _by_section(blocks))


def _make(strategy: Strategy, blocks: list[Block], text: str) -> Chunk:
    kinds = {b.kind for b in blocks}
    return Chunk(
        strategy=strategy,
        page_start=min(b.page for b in blocks),
        page_end=max(b.page for b in blocks),
        section_path=blocks[0].section_path,
        kind=blocks[0].kind if len(kinds) == 1 else "mixed",
        text=text,
    )


def _fixed(blocks: list[Block]) -> Iterator[Chunk]:
    if not blocks:
        return
    # Join everything, remembering where each block starts, so a chunk's offsets lead back to its pages.
    starts, parts, position = [], [], 0
    for block in blocks:
        starts.append(position)
        parts.append(block.text)
        position += len(block.text) + 2
    # Sentences first, not paragraphs. The splitter's overlap is made of whole pieces, so with paragraphs as the pieces,
    # any paragraph longer than the overlap would leave no overlap at all.
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_CHARS,
        chunk_overlap=OVERLAP_CHARS,
        separators=[r"(?<=[.!?])\s+", r"\s+", ""],
        is_separator_regex=True,
        add_start_index=True,
    )
    for piece in splitter.create_documents(["\n\n".join(parts)]):
        start = piece.metadata["start_index"]
        end = start + len(piece.page_content)
        inside = [b for b, s in zip(blocks, starts, strict=True) if s < end and s + len(b.text) > start]
        yield _make("fixed", inside, piece.page_content)


def _by_section(blocks: list[Block]) -> Iterator[Chunk]:
    for _, group in groupby(blocks, key=lambda b: b.section_path):
        batch: list[Block] = []
        size = 0
        for block in (part for b in group for part in _split_oversized(b)):
            if batch and size + len(block.text) > CHUNK_CHARS:
                yield _make("section", batch, "\n\n".join(b.text for b in batch))
                batch, size = [], 0
            batch.append(block)
            size += len(block.text) + 2
        if batch:
            yield _make("section", batch, "\n\n".join(b.text for b in batch))


def _split_oversized(block: Block) -> Iterator[Block]:
    """Most blocks pass through. A paragraph over the limit splits between sentences; a huge table, between rows."""
    if block.kind == "text" and len(block.text) > CHUNK_CHARS:
        units, joiner, head, limit = re.split(r"(?<=[.!?])\s+", block.text), " ", "", CHUNK_CHARS
    elif block.kind == "table" and len(block.text) > MAX_TABLE_CHARS:
        rows = block.text.split("\n")
        units, joiner, head, limit = rows[2:], "\n", "\n".join(rows[:2]) + "\n", MAX_TABLE_CHARS
    else:
        yield block
        return
    current = ""
    for unit in (u[i : i + limit] for u in units for i in range(0, len(u), limit)):
        if current and len(current) + len(unit) > limit:
            yield Block(block.page, block.section_path, block.kind, head + current)
            current = ""
        current = f"{current}{joiner}{unit}" if current else unit
    if current:
        yield Block(block.page, block.section_path, block.kind, head + current)
