"""Embeddings from Amazon Titan Text Embeddings V2 on Bedrock.

TitanEmbeddings implements LangChain's Embeddings interface, so tools that expect one (an evaluation library, say)
can use it. embed() is the method this app calls: it also returns Titan's own token counts.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Protocol

from langchain_core.embeddings import Embeddings

from app.settings import Settings

DIMENSIONS = 1024  # must match vector(1024) in db/migrations; 256 and 512 get measured against it on build day 13
WORKERS = 8  # Titan embeds one text per call, so a document's chunks go out in parallel


@dataclass(frozen=True)
class Embedded:
    vector: list[float]
    n_tokens: int


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[Embedded]: ...

    def embed_query(self, text: str) -> list[float]:
        """Titan treats a question like any other text. Some models want to know that it is one."""
        ...


class TitanEmbeddings(Embeddings):
    def __init__(self, client: Any, model_id: str, dimensions: int = DIMENSIONS):
        self._client = client
        self._model_id = model_id
        self._dimensions = dimensions

    def embed(self, texts: list[str]) -> list[Embedded]:
        if len(texts) == 1:
            return [self._one(texts[0])]
        with ThreadPoolExecutor(WORKERS) as pool:
            return list(pool.map(self._one, texts))  # map keeps the order

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [e.vector for e in self.embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        return self._one(text).vector

    def _one(self, text: str) -> Embedded:
        body = {"inputText": text, "dimensions": self._dimensions, "normalize": True}
        reply = self._client.invoke_model(
            modelId=self._model_id, body=json.dumps(body), contentType="application/json", accept="application/json"
        )
        result = json.loads(reply["body"].read())
        return Embedded(result["embedding"], result["inputTextTokenCount"])


def titan(settings: Settings) -> TitanEmbeddings:
    import boto3
    from botocore.config import Config

    # "adaptive" retries throttled calls with exponential backoff and jitter, and slows the client down when Bedrock
    # pushes back, so a long document doesn't need a retry loop of our own.
    retries = {"mode": "adaptive", "max_attempts": 8}
    config = Config(retries=retries, max_pool_connections=WORKERS, connect_timeout=5, read_timeout=15)
    client = boto3.client("bedrock-runtime", region_name=settings.aws_region, config=config)
    return TitanEmbeddings(client, settings.embedding_model_id)
