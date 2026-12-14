"""Settings from environment variables. Lambda gets them from the CDK stack; locally they come from your shell."""

import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    stage: str


@lru_cache
def get_settings() -> Settings:
    return Settings(stage=os.environ.get("STAGE", "local"))
