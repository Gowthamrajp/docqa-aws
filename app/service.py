"""Puts the parts together: settings decide which database and which models the answer flow gets."""

from typing import Any

from app.answer import Answer, bedrock_chat, build_graph
from app.db import RESUME_WAIT_SECONDS, Database, connect
from app.documents import Search, Strategy
from app.embed import Embedder, titan
from app.guardrails import Guard, RuleGuard, guard_for
from app.settings import Settings

# Everyone shares one workspace until sign-in arrives. From build day 15 the workspace comes from the caller's token,
# never from the request body: a caller who could name the workspace could read someone else's documents.
DEMO_WORKSPACE = "demo"


def embedder_for(settings: Settings) -> Embedder:
    if settings.models == "offline":
        from app.offline import WordCountEmbeddings

        return WordCountEmbeddings()
    if settings.models == "gemini":
        from app.gemini import gemini_embeddings

        return gemini_embeddings(settings)
    return titan(settings)


def chat_for(settings: Settings) -> Any:
    if settings.models == "offline":
        from app.offline import QuotingChat

        return QuotingChat()
    if settings.models == "gemini":
        from app.gemini import gemini_chat

        return gemini_chat(settings)
    return bedrock_chat(settings)


class Service:
    def __init__(
        self, db: Database, embedder: Embedder, chat: Any, guard: Guard | None = None, *, words_if_used_up: bool = False
    ):
        """words_if_used_up: go on with words alone when no question can be turned into a vector. Off for a scored run,
        which would otherwise score another search than the one it names."""
        self.db = db
        self._graph = build_graph(db, embedder, chat, guard or RuleGuard(), words_if_used_up=words_if_used_up)

    @classmethod
    def from_settings(cls, settings: Settings) -> "Service":
        # In a hurry, a third of the time is for a database that is waking up. The page asks again if that isn't enough.
        wait = min(RESUME_WAIT_SECONDS, (settings.answer_seconds or 60) / 3)
        parts = connect(settings, wait), embedder_for(settings), chat_for(settings), guard_for(settings)
        return cls(*parts, words_if_used_up=True)

    def ask(
        self, question: str, *, workspace_id: str, strategy: Strategy = "fixed", search: Search = "vector", k: int = 5
    ) -> Answer:
        state = {"question": question, "workspace_id": workspace_id, "strategy": strategy, "search": search, "k": k}
        return self._graph.invoke(state)["result"]
