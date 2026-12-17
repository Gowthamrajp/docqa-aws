"""Settings from environment variables. Lambda gets them from the CDK stack; locally they come from your shell."""

import os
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

    # "bedrock". On a PC also "gemini", Google's free API (app/gemini.py), or "offline", stand-ins that need no account
    # at all (app/offline.py).
    models: str = "bedrock"
    chat_model_id: str = "global.anthropic.claude-haiku-5-5"
    embedding_model_id: str = "amazon.titan-embed-text-v2:0"

    # An Amazon Bedrock guardrail. Without one, only the rules in app/guardrails.py apply.
    guardrail_id: str | None = None
    guardrail_version: str = "DRAFT"


# The defaults above are Bedrock's. This is Flash-Lite because the free API answers 500 questions a day with it and
# only 20 with the larger Flash models.
GEMINI_MODEL_IDS = ("gemini-3.5-flash-lite", "gemini-embedding-2")


@lru_cache
def get_settings() -> Settings:
    env = os.environ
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
    )
