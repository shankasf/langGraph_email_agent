from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # OpenAI
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL")
    openai_draft_model: str = Field(default="gpt-4o", alias="OPENAI_DRAFT_MODEL")

    # LangSmith
    langsmith_tracing: bool = Field(default=True, alias="LANGSMITH_TRACING")
    langsmith_api_key: str = Field(default="", alias="LANGSMITH_API_KEY")
    langsmith_project: str = Field(default="email-agent", alias="LANGSMITH_PROJECT")
    langsmith_endpoint: str = Field(
        default="https://api.smith.langchain.com", alias="LANGSMITH_ENDPOINT"
    )

    # Gmail
    gmail_credentials_file: str = Field(
        default="./credentials/gmail_client_secret.json", alias="GMAIL_CREDENTIALS_FILE"
    )
    gmail_token_file: str = Field(
        default="./credentials/gmail_token.json", alias="GMAIL_TOKEN_FILE"
    )
    gmail_user_id: str = Field(default="me", alias="GMAIL_USER_ID")
    gmail_oauth_redirect_uri: str = Field(
        default="https://mail.callsphere.site/api/auth/google/callback",
        alias="GMAIL_OAUTH_REDIRECT_URI",
    )

    # Gmail push
    push_enabled: bool = Field(default=False, alias="PUSH_ENABLED")
    gmail_pubsub_topic: str = Field(default="", alias="GMAIL_PUBSUB_TOPIC")
    gmail_webhook_token: str = Field(default="change-me", alias="GMAIL_WEBHOOK_TOKEN")

    # App
    app_host: str = Field(default="0.0.0.0", alias="APP_HOST")
    app_port: int = Field(default=8000, alias="APP_PORT")
    allowed_origins: str = Field(
        default="http://localhost:3000,https://mail.callsphere.site",
        alias="ALLOWED_ORIGINS",
    )

    # Storage
    data_dir: str = Field(default="./data", alias="DATA_DIR")

    # Hostinger (deployment helpers)
    hostinger_api_token: str = Field(default="", alias="HOSTINGER_API_TOKEN")
    hostinger_api_base: str = Field(
        default="https://developers.hostinger.com/api", alias="HOSTINGER_API_BASE"
    )

    @property
    def origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def data_path(self) -> Path:
        p = Path(self.data_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def checkpoint_db(self) -> str:
        return str(self.data_path / "checkpoints.sqlite")

    @property
    def store_db(self) -> str:
        return str(self.data_path / "store.sqlite")

    @property
    def app_db(self) -> str:
        return str(self.data_path / "app.sqlite")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    s = Settings()
    # Propagate LangSmith env vars so langsmith picks them up automatically.
    if s.langsmith_tracing and s.langsmith_api_key:
        os.environ["LANGSMITH_TRACING"] = "true"
        os.environ["LANGSMITH_API_KEY"] = s.langsmith_api_key
        os.environ["LANGSMITH_PROJECT"] = s.langsmith_project
        os.environ["LANGSMITH_ENDPOINT"] = s.langsmith_endpoint
    if s.openai_api_key:
        os.environ["OPENAI_API_KEY"] = s.openai_api_key
    return s
