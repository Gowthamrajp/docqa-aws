"""PDF in, searchable chunks out: read, split both ways, embed, save."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from app.db import Database
from app.documents import STRATEGIES
from app.embed import Embedder
from app.ingest.chunk import chunk
from app.ingest.extract import extract
from app.store import EmbeddedChunk, find_document, save_document


@dataclass(frozen=True)
class Ingested:
    document_id: str
    title: str
    pages: int
    chunks: dict[str, int]
    tokens: int
    scanned_pages: list[int]
    hidden_pages: list[int]
    already_there: bool = False


def ingest(db: Database, embedder: Embedder, path: Path, *, workspace_id: str, title: str | None = None) -> Ingested:
    sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
    # Looked up first, so running the same file again costs nothing. The unique constraint covers two runs at once.
    if existing := find_document(db, workspace_id, sha256):
        return Ingested(existing, title or path.stem, 0, {}, 0, [], [], already_there=True)

    document = extract(path)
    document.title = title or document.title
    if not document.blocks:
        raise ValueError(f"No text found in {path.name}. It's probably a scan, which needs OCR (build day 5).")

    chunks = [c for strategy in STRATEGIES for c in chunk(document.blocks, strategy)]
    # Embed before opening the transaction: it can take a while, and an idle Data API transaction times out.
    embedded = embedder.embed([c.embedding_text(document.title) for c in chunks])
    rows = [EmbeddedChunk(c, e.vector, e.n_tokens) for c, e in zip(chunks, embedded, strict=True)]
    document_id = save_document(
        db, workspace_id=workspace_id, sha256=sha256, source=path.name, document=document, chunks=rows
    )
    return Ingested(
        document_id,
        document.title,
        document.pages,
        {s: sum(c.strategy == s for c in chunks) for s in STRATEGIES},
        sum(e.n_tokens for e in embedded),
        document.scanned_pages,
        document.hidden_pages,
    )
