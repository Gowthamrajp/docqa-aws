"""Every SQL statement the app runs on documents and chunks."""

from dataclasses import dataclass

from app.db import Database
from app.documents import Chunk, Extraction, Strategy
from app.text import contains


@dataclass(frozen=True)
class Passage:
    """A chunk that the search returned."""

    document_id: str
    document: str
    page_start: int
    page_end: int
    section_path: str
    kind: str
    text: str
    distance: float | None  # cosine distance: 0 is the same direction, 2 is opposite. None if only words were compared


@dataclass(frozen=True)
class EmbeddedChunk:
    chunk: Chunk
    vector: list[float]
    n_tokens: int


def find_document(db: Database, workspace_id: str, sha256: str) -> str | None:
    rows = db.execute(
        "SELECT id::text AS id FROM documents WHERE workspace_id = :workspace_id AND sha256 = :sha256",
        {"workspace_id": workspace_id, "sha256": sha256},
    )
    return rows[0]["id"] if rows else None


def save_document(
    db: Database, *, workspace_id: str, sha256: str, source: str, document: Extraction, chunks: list[EmbeddedChunk]
) -> str:
    """Write the document with its blocks and chunks in one transaction, so a search never sees half a document."""
    with db.transaction() as tx:
        document_id = tx.execute(
            "INSERT INTO documents (workspace_id, title, sha256, pages, source, status) "
            "VALUES (:workspace_id, :title, :sha256, :pages, :source, 'ready') RETURNING id::text AS id",
            {
                "workspace_id": workspace_id,
                "title": document.title,
                "sha256": sha256,
                "pages": document.pages,
                "source": source,
            },
        )[0]["id"]
        tx.execute_many(
            "INSERT INTO blocks (document_id, position, page, section_path, kind, text) "
            "VALUES (:document_id::uuid, :position, :page, :section_path, :kind, :text)",
            [
                {
                    "document_id": document_id,
                    "position": i,
                    "page": b.page,
                    "section_path": b.section_path,
                    "kind": b.kind,
                    "text": b.text,
                }
                for i, b in enumerate(document.blocks)
            ],
        )
        tx.execute_many(
            "INSERT INTO chunks (document_id, workspace_id, strategy, position, page_start, page_end, section_path, "
            "kind, text, n_tokens, embedding) VALUES (:document_id::uuid, :workspace_id, :strategy, :position, "
            ":page_start, :page_end, :section_path, :kind, :text, :n_tokens, :embedding::vector)",
            [
                {
                    "document_id": document_id,
                    "workspace_id": workspace_id,
                    "strategy": c.chunk.strategy,
                    "position": i,
                    "page_start": c.chunk.page_start,
                    "page_end": c.chunk.page_end,
                    "section_path": c.chunk.section_path,
                    "kind": c.chunk.kind,
                    "text": c.chunk.text,
                    "n_tokens": c.n_tokens,
                    "embedding": to_vector(c.vector),
                }
                for i, c in enumerate(chunks)
            ],
        )
    return document_id


def search(db: Database, *, workspace_id: str, strategy: Strategy, vector: list[float], k: int) -> list[Passage]:
    """The k chunks nearest to the question, by cosine distance."""
    with db.transaction() as tx:
        # An HNSW index finds the nearest rows first and applies the WHERE afterwards, so with several workspaces in one
        # table it can come back with fewer than k. Iterative scan (pgvector 0.8) keeps going until it has k.
        tx.execute("SET LOCAL hnsw.iterative_scan = strict_order")
        rows = tx.execute(
            "SELECT c.document_id::text AS document_id, d.title AS document, c.page_start, c.page_end, c.section_path, "
            "c.kind, c.text, c.embedding <=> :vector::vector AS distance "
            "FROM chunks c JOIN documents d ON d.id = c.document_id "
            "WHERE c.workspace_id = :workspace_id AND c.strategy = :strategy "
            "ORDER BY c.embedding <=> :vector::vector LIMIT :k",
            {"workspace_id": workspace_id, "strategy": strategy, "vector": to_vector(vector), "k": k},
        )
    return [Passage(**row) for row in rows]


def hybrid_search(
    db: Database, *, workspace_id: str, strategy: Strategy, question: str, vector: list[float], k: int
) -> list[Passage]:
    """Nearest by meaning and best by words, merged with reciprocal rank fusion. Then the neighbours of the nearest one.

    Each list gives a chunk 1 / (60 + its rank). Only the ranks count, because a cosine distance and a word score can't
    be compared. 60 is the constant from the original paper; it keeps one first place from deciding everything.

    The first two of each list always get in. With ranks alone, a chunk that is first in one list and missing from the
    other loses to chunks that are tenth in both. That happens when people don't use the document's words: "admitted
    for 6hrs" is nearest to the rule about hospital stays, and shares no word with it.

    The chunks just before and after the nearest one come on top of the k, because a rule's exception often has the next
    heading: a stay needs 24 hours, except for day care. Without it the answer is a confident "no" that is half wrong.
    """
    with db.transaction() as tx:
        tx.execute("SET LOCAL hnsw.iterative_scan = strict_order")
        rows = tx.execute(
            # Any word of the question may match. plainto_tsquery joins them with AND, and no chunk has them all.
            # Ties go by position and text. Ids are random, so they would change the order on every load.
            "WITH asked AS (SELECT replace(plainto_tsquery('english', :question)::text, '&', '|')::tsquery AS terms), "
            "near AS (SELECT id, row_number() OVER (ORDER BY distance, position, text) AS place FROM ("
            "  SELECT id, position, text, embedding <=> :vector::vector AS distance FROM chunks "
            "  WHERE workspace_id = :workspace_id AND strategy = :strategy "
            "  ORDER BY embedding <=> :vector::vector LIMIT :pool) n), "
            "worded AS (SELECT id, row_number() OVER (ORDER BY score DESC, position, text) AS place FROM ("
            "  SELECT id, position, text, ts_rank(words, terms) AS score FROM chunks, asked "
            "  WHERE workspace_id = :workspace_id AND strategy = :strategy AND words @@ terms "
            "  ORDER BY score DESC, position, text LIMIT :pool) w), "
            "fused AS (SELECT id, sum(1.0 / (60 + place)) AS score, min(place) AS best "
            "  FROM (SELECT * FROM near UNION ALL SELECT * FROM worded) both_lists GROUP BY id), "
            "picked AS (SELECT id, row_number() OVER ("
            "    ORDER BY (best <= 2) DESC, score DESC, c.embedding <=> :vector::vector, position, text) AS place "
            "  FROM fused JOIN chunks c USING (id) ORDER BY place LIMIT :k), "
            "beside AS (SELECT b.id FROM near JOIN chunks c USING (id) JOIN chunks b "
            "    ON b.document_id = c.document_id AND b.strategy = c.strategy AND abs(b.position - c.position) = 1 "
            "  WHERE near.place = 1 AND b.id NOT IN (SELECT id FROM picked)), "
            "chosen AS (SELECT id, place FROM picked UNION ALL SELECT id, :k + 1 FROM beside) "
            "SELECT c.document_id::text AS document_id, d.title AS document, c.page_start, c.page_end, c.section_path, "
            "c.kind, c.text, c.embedding <=> :vector::vector AS distance "
            "FROM chosen JOIN chunks c ON c.id = chosen.id JOIN documents d ON d.id = c.document_id "
            "ORDER BY chosen.place, distance, c.position, c.text",
            {
                "workspace_id": workspace_id,
                "strategy": strategy,
                "question": question,
                "vector": to_vector(vector),
                "pool": max(20, 4 * k),
                "k": k,
            },
        )
    return [Passage(**row) for row in rows]


def word_search(db: Database, *, workspace_id: str, strategy: Strategy, question: str, k: int) -> list[Passage]:
    """The k best by words alone, for a question that can't be turned into a vector. It misses other wordings."""
    rows = db.execute(
        "WITH asked AS (SELECT replace(plainto_tsquery('english', :question)::text, '&', '|')::tsquery AS terms) "
        "SELECT c.document_id::text AS document_id, d.title AS document, c.page_start, c.page_end, c.section_path, "
        "c.kind, c.text, NULL AS distance FROM asked, chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE c.workspace_id = :workspace_id AND c.strategy = :strategy AND words @@ terms "
        "ORDER BY ts_rank(words, terms) DESC, c.position, c.text LIMIT :k",
        {"workspace_id": workspace_id, "strategy": strategy, "question": question, "k": k},
    )
    return [Passage(**row) for row in rows]


def locate(db: Database, passage: Passage, quote: str) -> tuple[int, str]:
    """The page and section a quote is really in. A chunk can span several, and a citation must name the right one."""
    rows = db.execute(
        "SELECT page, section_path, text FROM blocks WHERE document_id = :document_id::uuid "
        "AND page BETWEEN :first AND :last ORDER BY position",
        {"document_id": passage.document_id, "first": passage.page_start, "last": passage.page_end},
    )
    # A quote can run across two paragraphs. Then its opening words say where it starts.
    for words in (quote, " ".join(quote.split()[:6])):
        for row in rows:
            if contains(row["text"], words):
                return row["page"], row["section_path"]
    return passage.page_start, passage.section_path


def to_vector(values: list[float]) -> str:
    """pgvector's text form. Seven significant digits is all a 4-byte float holds."""
    return "[" + ",".join(f"{v:.7g}" for v in values) + "]"
