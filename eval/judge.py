"""RAGAS, connected to the models this project already uses.

Two kinds of metric come from it:

free       context recall and context precision by ID: did the search find the sentences that hold the answer?
judged     faithfulness and answer relevancy: a second model reads the answer. Costs money on Bedrock.

The judge is never the model that answers. A model marking its own work is too kind to its own mistakes.
"""

import asyncio
import os
from dataclasses import replace
from typing import Any

os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")  # it reports usage to its makers otherwise

from langchain_core.language_models import BaseChatModel  # noqa: E402
from langchain_core.messages import HumanMessage, SystemMessage  # noqa: E402
from pydantic import BaseModel, ValidationError  # noqa: E402
from ragas.dataset_schema import SingleTurnSample  # noqa: E402
from ragas.embeddings.base import BaseRagasEmbedding  # noqa: E402
from ragas.llms.base import InstructorBaseRagasLLM  # noqa: E402
from ragas.metrics import IDBasedContextPrecision, IDBasedContextRecall  # noqa: E402
from ragas.metrics.collections import AnswerRelevancy, Faithfulness  # noqa: E402

from app.answer import bedrock_chat, tool_choice_for  # noqa: E402
from app.embed import Embedder  # noqa: E402
from app.settings import Settings  # noqa: E402
from app.store import Passage  # noqa: E402
from app.text import contains  # noqa: E402

JUDGE_MODEL_ID = "global.anthropic.claude-sonnet-5-5"
# Not larger than the model it checks, only different: the free API takes 20 questions a day from the larger ones, and a
# run needs about 150. So its scores are a first look, not a replacement for a run on Bedrock.
GEMINI_JUDGE_MODEL_ID = "gemini-3.1-flash-lite"
GEMINI_PER_MINUTE = 14  # the limit is 15


class JudgeError(RuntimeError):
    """The judge gave no usable verdict. The run stops: a missing score must not look like a good one."""


def search_scores(passages: list[Passage], evidence: list[str]) -> dict[str, float]:
    """RAGAS compares IDs. Here an ID stands for one sentence of evidence, or for a passage that has none."""
    found: list[str] = []
    for n, passage in enumerate(passages):
        found += [f"evidence-{i}" for i, quote in enumerate(evidence) if contains(passage.text, quote)] or [
            f"other-{n}"
        ]
    sample = SingleTurnSample(
        retrieved_context_ids=found, reference_context_ids=[f"evidence-{i}" for i in range(len(evidence))]
    )
    return {
        "context_recall": float(IDBasedContextRecall().single_turn_score(sample)),
        "context_precision": float(IDBasedContextPrecision().single_turn_score(sample)),
    }


class ChatJudge(InstructorBaseRagasLLM):
    """Lets RAGAS use any LangChain chat model. It asks for a filled-in Pydantic model, which is one tool call here."""

    def __init__(self, chat: BaseChatModel):
        self._chat = chat

    def generate(self, prompt: str, response_model: type[BaseModel]) -> BaseModel:
        model = self._chat.bind_tools([response_model], tool_choice=tool_choice_for(self._chat))
        ask = SystemMessage(f"Reply only by calling the tool {response_model.__name__}.")
        problem = ""
        for _ in range(2):
            reply = model.invoke([ask, HumanMessage(prompt + problem)])
            try:
                return response_model.model_validate(reply.tool_calls[0]["args"])
            except (IndexError, ValidationError) as error:
                problem = f"\n\nYour last reply couldn't be read: {error}"
        raise JudgeError(f"no usable {response_model.__name__} from the judge")

    async def agenerate(self, prompt: str, response_model: type[BaseModel]) -> BaseModel:
        return await asyncio.to_thread(self.generate, prompt, response_model)


class JudgeEmbeddings(BaseRagasEmbedding):
    def __init__(self, embedder: Embedder):
        super().__init__()
        self._embedder = embedder

    def embed_text(self, text: str, **kwargs: Any) -> list[float]:
        return self._embedder.embed([text])[0].vector

    async def aembed_text(self, text: str, **kwargs: Any) -> list[float]:
        return await asyncio.to_thread(self.embed_text, text)


class Judge:
    def __init__(self, chat: BaseChatModel, embedder: Embedder):
        llm = ChatJudge(chat)
        self._faithfulness = Faithfulness(llm=llm)
        self._relevancy = AnswerRelevancy(llm=llm, embeddings=JudgeEmbeddings(embedder))

    def scores(self, question: str, answer: str, passages: list[Passage]) -> dict[str, float]:
        async def both() -> dict[str, float]:
            texts = [p.text for p in passages]
            faithful = await self._faithfulness.ascore(user_input=question, response=answer, retrieved_contexts=texts)
            relevant = await self._relevancy.ascore(user_input=question, response=answer)
            return {"faithfulness": faithful.value, "answer_relevancy": relevant.value}

        return asyncio.run(both())


def judge_for(settings: Settings, embedder: Embedder) -> Judge | None:
    if settings.models == "offline":
        return None
    default = GEMINI_JUDGE_MODEL_ID if settings.models == "gemini" else JUDGE_MODEL_ID
    model = replace(settings, chat_model_id=os.environ.get("JUDGE_MODEL_ID", default))
    if model.chat_model_id == settings.chat_model_id:
        raise ValueError("The judge must be a different model from the one that answers.")
    if settings.models == "gemini":
        from app.gemini import gemini_chat

        return Judge(gemini_chat(model, per_minute=GEMINI_PER_MINUTE), embedder)
    # It thinks before it decides, and a long answer has many statements to check.
    return Judge(bedrock_chat(model, max_tokens=8000, read_timeout=120), embedder)
