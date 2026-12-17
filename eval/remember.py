"""Keeps the vectors of the example documents, because Gemini's free API turns only 1,000 texts a day into vectors.

Reading in the three documents takes 64 of them, more than all the questions of a run. They never change, so they're
asked for once and kept in .cache/, which git ignores. The pipeline keeps the file between its runs (gemini.yml).
"""

import hashlib
import json
from pathlib import Path
from threading import Lock

from app.embed import DIMENSIONS, Embedded, Embedder
from app.settings import Settings

FILE = Path(__file__).resolve().parent.parent / ".cache" / "gemini-vectors.json"


class RememberedEmbeddings:
    def __init__(self, embedder: Embedder, model_id: str, file: Path = FILE, *, questions: bool = False):
        self._embedder = embedder
        self._model_id = model_id
        self._file = file
        self._questions = questions
        self._lock = Lock()  # the judge asks from several threads
        self._known: dict[str, list[float]] = json.loads(file.read_text("utf-8")) if file.exists() else {}

    def embed(self, texts: list[str]) -> list[Embedded]:
        with self._lock:
            new = [t for t in dict.fromkeys(texts) if self._key(t) not in self._known]
            if new:
                vectors = self._embedder.embed(new)
                self._keep({self._key(t): e.vector for t, e in zip(new, vectors, strict=True)})
        return [Embedded(self._known[self._key(t)], max(1, len(t) // 4)) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        """A scored run doesn't keep them, because it has to show that this step works. The search check does. It asks
        the same 54 after every small change, and that helped to use up the public page's allowance on its first day."""
        if not self._questions:
            return self._embedder.embed_query(text)
        key = self._key(f"question: {text}")
        with self._lock:
            if key not in self._known:
                self._keep({key: self._embedder.embed_query(text)})
        return self._known[key]

    def _keep(self, vectors: dict[str, list[float]]) -> None:
        self._known |= vectors
        self._file.parent.mkdir(exist_ok=True)
        self._file.write_text(json.dumps(self._known), encoding="utf-8")

    def _key(self, text: str) -> str:
        return hashlib.sha256(f"{self._model_id} {DIMENSIONS} {text}".encode()).hexdigest()


def remembered(embedder: Embedder, settings: Settings, *, questions: bool = False) -> Embedder:
    """Only for Gemini. The stand-ins are instant, and Titan has no daily limit to save."""
    if settings.models != "gemini":
        return embedder
    return RememberedEmbeddings(embedder, settings.embedding_model_id, questions=questions)
