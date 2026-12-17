from app.db import PostgresDatabase
from app.documents import Block, Chunk, Extraction
from app.embed import DIMENSIONS
from app.store import EmbeddedChunk, find_document, hybrid_search, locate, save_document, search, word_search


def direction(*weights: float) -> list[float]:
    return [*weights, *[0.0] * (DIMENSIONS - len(weights))]


def save(db: PostgresDatabase, workspace: str, vectors: list[list[float]], sha: str = "a", **chunk: object) -> str:
    fields = {"strategy": "fixed", "page_start": 1, "page_end": 1, "section_path": "S", "kind": "text", "text": "t"}
    chunks = [EmbeddedChunk(Chunk(**{**fields, "text": f"chunk {i}", **chunk}), v, 5) for i, v in enumerate(vectors)]
    blocks = [Block(1, "S", "text", "First page text."), Block(2, "T", "text", "Second page text.")]
    document = Extraction("Doc", 2, blocks)
    return save_document(db, workspace_id=workspace, sha256=sha, source="d.pdf", document=document, chunks=chunks)


def test_search_returns_the_nearest_chunks_first(db: PostgresDatabase) -> None:
    save(db, "w", [direction(0, 1), direction(1, 0), direction(1, 1)])
    found = search(db, workspace_id="w", strategy="fixed", vector=direction(1, 0), k=2)
    assert [p.text for p in found] == ["chunk 1", "chunk 2"]
    assert (found[0].document, round(found[0].distance, 3)) == ("Doc", 0.0)


def test_search_stays_inside_the_workspace_and_strategy(db: PostgresDatabase) -> None:
    save(db, "theirs", [direction(1)])
    save(db, "mine", [direction(1)], strategy="section")
    assert search(db, workspace_id="mine", strategy="fixed", vector=direction(1), k=5) == []
    assert len(search(db, workspace_id="mine", strategy="section", vector=direction(1), k=5)) == 1


def test_a_busy_neighbour_workspace_does_not_crowd_out_results(db: PostgresDatabase) -> None:
    """The index looks at its 40 nearest rows before the workspace filter. All 40 belong to someone else here."""
    save(db, "big", [direction(1, i / 10_000) for i in range(500)])
    save(db, "small", [direction(1, 1 + i / 100) for i in range(5)], sha="b")
    db.execute("ANALYZE chunks")
    nearest = (
        "SELECT count(*) AS n FROM (SELECT 1 FROM chunks WHERE workspace_id = 'small' AND strategy = 'fixed' "
        "ORDER BY embedding <=> :v::vector LIMIT 5) t"
    )
    vector = "[" + ",".join(map(str, direction(1))) + "]"
    # Make the planner use the vector index, as it would by itself on a large table. This one is small enough to sort.
    for setting in ("enable_seqscan", "enable_sort"):
        db.execute(f"SET {setting} = off")
    try:
        plan = " ".join(str(row) for row in db.execute("EXPLAIN " + nearest, {"v": vector}))
        assert "chunks_by_embedding" in plan
        assert db.execute(nearest, {"v": vector})[0]["n"] == 0  # what a plain query does
        assert len(search(db, workspace_id="small", strategy="fixed", vector=direction(1), k=5)) == 5
    finally:
        for setting in ("enable_seqscan", "enable_sort"):
            db.execute(f"RESET {setting}")


def save_texts(db: PostgresDatabase, workspace: str, *texts: str, strategy: str = "fixed") -> None:
    """Every chunk points the same way, so only the words can tell them apart."""
    chunks = [EmbeddedChunk(Chunk(strategy, 1, 1, "S", "text", text), direction(1), 5) for text in texts]
    document = Extraction("Doc", 1, [Block(1, "S", "text", text) for text in texts])
    save_document(db, workspace_id=workspace, sha256=workspace, source="d.pdf", document=document, chunks=chunks)


def test_hybrid_search_finds_an_exact_code_that_the_vectors_cannot_tell_apart(db: PostgresDatabase) -> None:
    codes = [f"Error E{n} means something." for n in range(101, 130)]
    save_texts(db, "w", *codes)
    # Among the first two, not always first. These 29 are equally near, and only 20 of them enter the merge. If the
    # vector index leaves E117 out (4% of tries), it has one first place, by words, and ties with the one by vector.
    where = {"workspace_id": "w", "strategy": "fixed", "vector": direction(1), "k": 2}
    found = [p.text for p in hybrid_search(db, question="What is E117?", **where)]
    assert "Error E117 means something." in found


def test_hybrid_search_keeps_the_nearest_chunk_even_if_it_shares_no_word(db: PostgresDatabase) -> None:
    """Asked on the public page: "can i claim the health insurance for being admitted for 6hrs?" It was refused."""
    rule = "We pay for a stay of at least 24 hours."
    others = [f"To claim on your health insurance, send form {n}." for n in range(10)]
    chunks = [Chunk("section", 1, 1, "S", "text", text) for text in (rule, *others)]
    vectors = [direction(1), *[direction(1, 1 + n / 10) for n in range(10)]]  # the rule is nearest, the others follow
    save_document(
        db,
        workspace_id="w",
        sha256="a",
        source="d.pdf",
        document=Extraction("Doc", 1, [Block(1, "S", "text", "x")]),
        chunks=[EmbeddedChunk(c, v, 5) for c, v in zip(chunks, vectors, strict=True)],
    )
    question = "can i claim the health insurance for being admitted for 6hrs?"
    found = hybrid_search(db, workspace_id="w", strategy="section", question=question, vector=direction(1), k=5)
    assert rule in [p.text for p in found]


def test_the_neighbours_of_the_nearest_chunk_come_along(db: PostgresDatabase) -> None:
    """An exception often has the next heading: a stay needs 24 hours, except for day care."""
    save(db, "w", [direction(0, 1), direction(0, 1), direction(1), direction(0, 1), direction(0, 1)])
    where = {"workspace_id": "w", "strategy": "fixed", "question": "xyzzy", "vector": direction(1)}
    assert [p.text for p in hybrid_search(db, k=1, **where)] == ["chunk 2", "chunk 1", "chunk 3"]
    assert len(hybrid_search(db, k=5, **where)) == 5  # none of them twice


def test_hybrid_search_stays_inside_the_workspace_and_strategy(db: PostgresDatabase) -> None:
    save_texts(db, "theirs", "The secret premium is high.")
    save_texts(db, "mine", "The premium is low.", strategy="section")
    where = {"question": "premium", "vector": direction(1), "k": 5}
    assert hybrid_search(db, workspace_id="mine", strategy="fixed", **where) == []
    assert [p.text for p in hybrid_search(db, workspace_id="mine", strategy="section", **where)] == [
        "The premium is low."
    ]


def test_word_search_needs_no_vector_and_stays_inside_the_workspace_and_strategy(db: PostgresDatabase) -> None:
    save_texts(db, "theirs", "The secret premium is high.")
    save_texts(db, "mine", "The premium is low.", "Claims close in May.", strategy="section")
    where = {"question": "What is the premium?", "k": 5}
    assert word_search(db, workspace_id="mine", strategy="fixed", **where) == []
    found = word_search(db, workspace_id="mine", strategy="section", **where)
    assert [(p.text, p.distance) for p in found] == [("The premium is low.", None)]


def test_hybrid_search_still_works_when_no_word_matches(db: PostgresDatabase) -> None:
    """A question of only common words, or with quotes and operators in it, must not break the word search."""
    save_texts(db, "w", "Premium table.")
    for question in ("what is the", "a & b | !c :* 'x\"", "xyzzy"):
        found = hybrid_search(db, workspace_id="w", strategy="fixed", question=question, vector=direction(1), k=5)
        assert [p.text for p in found] == ["Premium table."]


def test_a_failed_save_leaves_nothing_behind(db: PostgresDatabase) -> None:
    try:
        save(db, "w", [direction(1), [1.0, 2.0]])  # the second vector has the wrong size
    except Exception:
        pass
    assert find_document(db, "w", "a") is None


def test_the_same_file_can_be_in_two_workspaces(db: PostgresDatabase) -> None:
    assert save(db, "one", [direction(1)]) != save(db, "two", [direction(1)])


def test_a_quote_is_traced_to_its_own_page_and_section(db: PostgresDatabase) -> None:
    save(db, "w", [direction(1)], page_end=2)
    passage = search(db, workspace_id="w", strategy="fixed", vector=direction(1), k=1)[0]
    assert locate(db, passage, "second page TEXT") == (2, "T")
    assert locate(db, passage, "Second page text. And a sentence from the next block.") == (1, "S")
    assert locate(db, passage, "text that isn't there") == (1, "S")
