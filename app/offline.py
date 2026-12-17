"""Stand-ins for Bedrock, so the whole flow runs on a laptop with no AWS account and no cost (MODELS=offline).

They show that the plumbing works. They say nothing about quality: the embedding only counts words, and the "model"
picks the sentence that shares the most words with the question.
"""

import math
import re
import zlib
from collections import Counter
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable

from app.embed import DIMENSIONS, Embedded
from app.text import plain

COMMON = set(
    "a an and are as at be by can do does for from how i in is it of on or that the this to what when which".split()
)


def words(text: str) -> list[str]:
    """Lower-case words without the common ones, and without a plural s."""
    return [w.removesuffix("s") if len(w) > 3 else w for w in plain(text).split() if w not in COMMON]


class WordCountEmbeddings:
    """Each word adds to one of 1,024 slots, so texts that share words point the same way."""

    def embed(self, texts: list[str]) -> list[Embedded]:
        return [self._one(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._one(text).vector

    def _one(self, text: str) -> Embedded:
        vector = [0.0] * DIMENSIONS
        for word, n in Counter(words(text)).items():
            vector[zlib.crc32(word.encode()) % DIMENSIONS] += 1 + math.log(n)
        length = math.sqrt(sum(v * v for v in vector))
        if not length:  # cosine distance to a zero vector is undefined
            vector[0] = length = 1.0
        return Embedded([v / length for v in vector], max(1, len(text) // 4))


class QuotingChat(BaseChatModel):
    """Answers with the sentence that shares the most words with the question, or says it isn't there."""

    @property
    def _llm_type(self) -> str:
        return "offline"

    def bind_tools(self, tools: Any, **kwargs: Any) -> Runnable:
        return self

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> ChatResult:
        prompt = next(m.text for m in messages if m.type == "human")
        blocks, question = prompt.rsplit("\n\nQuestion: ", 1)
        wanted = set(words(question))
        best, best_score = (0, ""), 0
        for number, text in re.findall(r'<block number="(\d+)"[^\n]*>\n(.*?)\n</block>', blocks, flags=re.DOTALL):
            for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
                score = len(wanted & set(words(sentence)))
                if score > best_score and len(plain(sentence)) >= 10:
                    best, best_score = (int(number), sentence.strip()), score
        found = best_score >= max(2, len(wanted) / 2)
        arguments = {
            "answerable": found,
            "answer": best[1] if found else "",
            "citations": [{"block": best[0], "quote": best[1]}] if found else [],
            "confidence": "low",
        }
        call = {"name": "submit_answer", "args": arguments, "id": "offline"}
        return ChatResult(generations=[ChatGeneration(message=AIMessage("", tool_calls=[call]))])
