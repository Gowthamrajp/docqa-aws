"""Google's Gemini through its free API: real answers on a PC while there is no access to Bedrock (MODELS=gemini).

It needs a key from https://aistudio.google.com/api-keys and no card. scripts/gemini_key.py saves it in .env. Google may
use what the free API gets to improve its products, so it is for the example documents and public ones, never for
anyone's private files. On AWS only the public demo has it (infra/lib/public-demo.ts), with the key in Secrets Manager.
"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx2
from langchain_core.exceptions import ModelAPIError, ModelConnectionError, ModelRateLimitError, ModelTimeoutError
from langchain_core.language_models import BaseChatModel
from langchain_core.rate_limiters import InMemoryRateLimiter

from app.embed import DIMENSIONS, Embedded
from app.limits import seconds_left
from app.settings import Settings

BATCH = 100  # the most texts Google takes in one call
ATTEMPTS = 6  # waits of 1, 2, 4, 8 and 16 seconds: long enough for most of a minute's limit to come free again
TIMEOUT_SECONDS = 20  # a normal call takes 1 to 6. Some hang on the free API, and asking again is quicker than waiting.
# When the whole answer has a time limit. The last wait is then 4 to 5 seconds, so that is how far it can overrun.
ATTEMPTS_IN_A_HURRY = 4
TIMEOUT_IN_A_HURRY = 10  # Google refuses a request that gives it less

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"  # git ignores it, and the Lambda package leaves it out


def api_key() -> str:
    if arn := os.environ.get("GEMINI_SECRET_ARN"):  # on AWS
        import boto3

        return boto3.client("secretsmanager").get_secret_value(SecretId=arn)["SecretString"]
    from dotenv import load_dotenv

    load_dotenv(ENV_FILE)
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise SystemExit(
            "No Gemini key. Make a free one at https://aistudio.google.com/api-keys, then: python -m scripts.gemini_key"
        )
    return key


class Reconnecting(httpx2.HTTPTransport):
    """Google's client asks again if a connection can't open, but not if it drops halfway. Now both look alike to it.

    It also keeps every attempt inside the time that is left for the whole answer (app/limits.py).
    """

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        left = seconds_left()
        if left <= 0:
            raise ModelTimeoutError("no time left to ask Gemini again")
        if left < TIMEOUT_SECONDS:
            limits = request.extensions.get("timeout", {})
            request.extensions["timeout"] = {name: min(limit or left, left) for name, limit in limits.items()}
        try:
            return super().handle_request(request)
        except (httpx2.ReadError, httpx2.WriteError, httpx2.RemoteProtocolError) as error:
            raise httpx2.ConnectError(f"dropped: {error}", request=request) from error


@contextmanager
def named_errors() -> Iterator[None]:
    """LangChain has one set of names for what goes wrong, whoever the provider is. Google's packages use only some."""
    from google.genai.errors import APIError

    try:
        yield
    except APIError as error:
        if error.code == 429:
            raise ModelRateLimitError("Gemini's free limit is used up for now") from error
        if error.code >= 500 and not isinstance(error, ModelAPIError):
            raise ModelAPIError(f"Gemini failed with {error.code}") from error
        raise
    except httpx2.TimeoutException as error:
        raise ModelTimeoutError("Gemini took too long") from error
    except httpx2.TransportError as error:
        raise ModelConnectionError("Gemini can't be reached") from error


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
        # One content per text. A plain list of strings would come back as a single vector for all of them.
        contents = [{"parts": [{"text": t}]} for t in texts]
        with named_errors():
            reply = self._client.models.embed_content(
                model=self._model_id, contents=contents, config={"output_dimensionality": self._dimensions}
            )
        pairs = zip(texts, reply.embeddings, strict=True)
        return [Embedded(e.values, _tokens(e) or max(1, len(t) // 4)) for t, e in pairs]


def _tokens(embedding: Any) -> int:
    """The free API doesn't always say how many tokens it read. The caller estimates then."""
    return int((embedding.statistics and embedding.statistics.token_count) or 0)


def _patience(settings: Settings) -> tuple[int, int]:
    if settings.answer_seconds:
        return ATTEMPTS_IN_A_HURRY, TIMEOUT_IN_A_HURRY
    return ATTEMPTS, TIMEOUT_SECONDS


def gemini_embeddings(settings: Settings) -> GeminiEmbeddings:
    from google import genai

    attempts, timeout = _patience(settings)
    retry: dict[str, Any] = {"attempts": attempts}
    if settings.answer_seconds:  # a used-up limit (429) isn't worth seconds of waiting: the app searches by words then
        retry["http_status_codes"] = [408, 500, 502, 503, 504, 529]
    options = {
        "timeout": timeout * 1000,
        "retry_options": retry,
        "client_args": {"transport": Reconnecting()},
    }
    return GeminiEmbeddings(genai.Client(api_key=api_key(), http_options=options), settings.embedding_model_id)


def gemini_chat(settings: Settings, *, per_minute: int | None = None, **options: Any) -> BaseChatModel:
    """per_minute spaces the calls out, for a long run that would otherwise hit the limit again and again."""
    from langchain_google_genai import ChatGoogleGenerativeAI

    class GeminiChat(ChatGoogleGenerativeAI):
        def _generate(self, *args: Any, **kwargs: Any) -> Any:
            with named_errors():
                return super()._generate(*args, **kwargs)

    if per_minute:
        options["rate_limiter"] = InMemoryRateLimiter(requests_per_second=per_minute / 60)
    if "google_api_key" not in options:
        options["google_api_key"] = api_key()
    attempts, timeout = _patience(settings)
    return GeminiChat(
        model=settings.chat_model_id,
        max_retries=attempts,
        timeout=timeout,
        client_args={"transport": Reconnecting()},
        **options,
    )
