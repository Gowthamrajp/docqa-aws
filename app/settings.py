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

    # "bedrock", or "offline" to run the whole flow without an AWS account (app/offline.py).
    models: str = "bedrock"
    chat_model_id: str = "global.anthropic.claude-haiku-5-5"
    embedding_model_id: str = "amazon.titan-embed-text-v2:0"

    # An Amazon Bedrock guardrail. Without one, only the rules in app/guardrails.py apply.
    guardrail_id: str | None = None
    guardrail_version: str = "DRAFT"


@lru_cache
def get_settings() -> Settings:
    env = os.environ
    return Settings(
        stage=env.get("STAGE", Settings.stage),
        aws_region=env.get("AWS_REGION") or env.get("AWS_DEFAULT_REGION"),
        database_url=env.get("DATABASE_URL"),
        db_cluster_arn=env.get("DB_CLUSTER_ARN"),
        db_secret_arn=env.get("DB_SECRET_ARN"),
        db_name=env.get("DB_NAME", Settings.db_name),
        models=env.get("MODELS", Settings.models),
        chat_model_id=env.get("CHAT_MODEL_ID", Settings.chat_model_id),
        embedding_model_id=env.get("EMBEDDING_MODEL_ID", Settings.embedding_model_id),
        guardrail_id=env.get("GUARDRAIL_ID"),
        guardrail_version=env.get("GUARDRAIL_VERSION", Settings.guardrail_version),
    )
