"""Google's Gemini through its free API: real answers on a PC while there is no access to Bedrock (MODELS=gemini).

It needs a key from https://aistudio.google.com/api-keys and no card. scripts/gemini_key.py saves it in .env. Google may
use what the free API gets to improve its products, so it is for the example documents and public ones, never for
anyone's private files. The deployed app doesn't have it: its package isn't in requirements.txt.
"""

import os
from pathlib import Path
from typing import Any

from langchain_core.exceptions import ModelRateLimitError
from langchain_core.language_models import BaseChatModel
from langchain_core.rate_limiters import InMemoryRateLimiter

from app.embed import DIMENSIONS, Embedded
from app.settings import Settings

BATCH = 100  # the most texts Google takes in one call
ATTEMPTS = 6  # waits of 1, 2, 4, 8 and 16 seconds: long enough for most of a minute's limit to come free again


ENV_FILE = Path(__file__).resolve().parent.parent / ".env"  # git ignores it, and the Lambda package leaves it out


def api_key() -> str:
    from dotenv import load_dotenv

    load_dotenv(ENV_FILE)
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise SystemExit(
            "No Gemini key. Make a free one at https://aistudio.google.com/api-keys, then: python -m scripts.gemini_key"
        )
    return key


class GeminiEmbeddings:
    """gemini-embedding-2 is told in the text itself whether it gets a question or a document."""

    def __init__(self, client: Any, model_id: str, dimensions: int = DIMENSIONS):
        self._client = client
        self._model_id = model_id
        self._dimensions = dimensions

    def embed(self, texts: list[str]) -> list[Embedded]:
        batches = [texts[i : i + BATCH] for i in range(0, len(texts), BATCH)]
        return [e for batch in batches for e in self._call([f"title: none | text: {t}" for t in batch])]

    def embed_query(self, text: str) -> list[float]:
        return self._call([f"task: search result | query: {text}"])[0].vector

    def _call(self, texts: list[str]) -> list[Embedded]:
        from google.genai.errors import APIError

        # One content per text. A plain list of strings would come back as a single vector for all of them.
        contents = [{"parts": [{"text": t}]} for t in texts]
        try:
            reply = self._client.models.embed_content(
                model=self._model_id, contents=contents, config={"output_dimensionality": self._dimensions}
            )
        except APIError as error:
            if error.code == 429:
                raise ModelRateLimitError("Gemini's free limit for embeddings is used up for now") from error
            raise
        pairs = zip(texts, reply.embeddings, strict=True)
        return [Embedded(e.values, _tokens(e) or max(1, len(t) // 4)) for t, e in pairs]


def _tokens(embedding: Any) -> int:
    """The free API doesn't always say how many tokens it read. The caller estimates then."""
    return int((embedding.statistics and embedding.statistics.token_count) or 0)


def gemini_embeddings(settings: Settings) -> GeminiEmbeddings:
    from google import genai

    retry = {"attempts": ATTEMPTS, "initial_delay": 1, "http_status_codes": [429, 500, 503]}
    client = genai.Client(api_key=api_key(), http_options={"timeout": 30_000, "retry_options": retry})
    return GeminiEmbeddings(client, settings.embedding_model_id)


def gemini_chat(settings: Settings, *, per_minute: int | None = None, **options: Any) -> BaseChatModel:
    """per_minute spaces the calls out, for a long run that would otherwise hit the limit again and again."""
    from langchain_google_genai import ChatGoogleGenerativeAI

    if per_minute:
        options["rate_limiter"] = InMemoryRateLimiter(requests_per_second=per_minute / 60)
    if "google_api_key" not in options:
        options["google_api_key"] = api_key()
    return ChatGoogleGenerativeAI(model=settings.chat_model_id, max_retries=ATTEMPTS, timeout=60, **options)
