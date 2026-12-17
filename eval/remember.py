"""Keeps the vectors of the example documents, because Gemini's free API turns only 1,000 texts a day into vectors.

Reading in the three documents takes 64 of them, more than all the questions of a run. They never change, so they're
asked for once and kept in .cache/, which git ignores. The pipeline keeps the file between its runs (gemini.yml).
"""

import hashlib
import json
from pathlib import Path

from app.embed import DIMENSIONS, Embedded, Embedder
from app.settings import Settings

FILE = Path(__file__).resolve().parent.parent / ".cache" / "gemini-vectors.json"


class RememberedEmbeddings:
    def __init__(self, embedder: Embedder, model_id: str, file: Path = FILE):
        self._embedder = embedder
        self._model_id = model_id
        self._file = file
        self._known: dict[str, list[float]] = json.loads(file.read_text("utf-8")) if file.exists() else {}

    def embed(self, texts: list[str]) -> list[Embedded]:
        new = [t for t in dict.fromkeys(texts) if self._key(t) not in self._known]
        if new:
            vectors = self._embedder.embed(new)
            self._known |= {self._key(t): e.vector for t, e in zip(new, vectors, strict=True)}
            self._file.parent.mkdir(exist_ok=True)
            self._file.write_text(json.dumps(self._known), encoding="utf-8")
        return [Embedded(self._known[self._key(t)], max(1, len(t) // 4)) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        """Questions aren't kept: a real one may be private, and the golden ones have to show that this step works."""
        return self._embedder.embed_query(text)

    def _key(self, text: str) -> str:
        return hashlib.sha256(f"{self._model_id} {DIMENSIONS} {text}".encode()).hexdigest()


def remembered(embedder: Embedder, settings: Settings) -> Embedder:
    """Only for Gemini. The stand-ins are instant, and Titan has no daily limit to save."""
    return RememberedEmbeddings(embedder, settings.embedding_model_id) if settings.models == "gemini" else embedder
