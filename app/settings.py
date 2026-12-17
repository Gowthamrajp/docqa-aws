"""Settings from environment variables. Lambda gets them from the CDK stack; locally they come from your shell."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    stage: str = "local"
    aws_region: str | None = None  # None: whatever the AWS profile or Lambda says

    # Either a plain PostgreSQL URL (local) or an Aurora cluster reached through the RDS Data API.
    database_url: str | None = None
    db_cluster_arn: str | None = None
    db_secret_arn: str | None = None
    db_name: str = "docqa"

    # "bedrock". Also "gemini", Google's free API (app/gemini.py), on a PC and for the public demo. Or "offline",
    # stand-ins that need no account at all (app/offline.py).
    models: str = "bedrock"
    chat_model_id: str = "global.anthropic.claude-haiku-5-5"
    embedding_model_id: str = "amazon.titan-embed-text-v2:0"

    # An Amazon Bedrock guardrail. Without one, only the rules in app/guardrails.py apply.
    guardrail_id: str | None = None
    guardrail_version: str = "DRAFT"

    # Only the public demo sets these: the page for everyone, and the limits in app/limits.py that go with it.
    public_page: bool = False
    questions_a_day: int | None = None
    questions_a_minute: int = 5
    answer_seconds: int | None = None


# The defaults above are Bedrock's. This is Flash-Lite because the free API answers 500 questions a day with it and
# only 20 with the larger Flash models.
GEMINI_MODEL_IDS = ("gemini-3.5-flash-lite", "gemini-embedding-2")


@lru_cache
def get_settings() -> Settings:
    return from_env(os.environ)


def from_env(env: Mapping[str, str]) -> Settings:
    models = env.get("MODELS", Settings.models)
    chat, embedding = GEMINI_MODEL_IDS if models == "gemini" else (Settings.chat_model_id, Settings.embedding_model_id)
    return Settings(
        stage=env.get("STAGE", Settings.stage),
        aws_region=env.get("AWS_REGION") or env.get("AWS_DEFAULT_REGION"),
        database_url=env.get("DATABASE_URL"),
        db_cluster_arn=env.get("DB_CLUSTER_ARN"),
        db_secret_arn=env.get("DB_SECRET_ARN"),
        db_name=env.get("DB_NAME", Settings.db_name),
        models=models,
        chat_model_id=env.get("CHAT_MODEL_ID", chat),
        embedding_model_id=env.get("EMBEDDING_MODEL_ID", embedding),
        guardrail_id=env.get("GUARDRAIL_ID"),
        guardrail_version=env.get("GUARDRAIL_VERSION", Settings.guardrail_version),
        public_page=env.get("PUBLIC_PAGE") == "true",
        questions_a_day=int(env["QUESTIONS_A_DAY"]) if env.get("QUESTIONS_A_DAY") else None,
        questions_a_minute=int(env.get("QUESTIONS_A_MINUTE") or Settings.questions_a_minute),
        answer_seconds=int(env["ANSWER_SECONDS"]) if env.get("ANSWER_SECONDS") else None,
    )
