from __future__ import annotations
# `from __future__ import annotations` (PEP 563): defers evaluation of type
# hints to runtime strings. Lets us use modern syntax like `list[str]` and
# forward references freely on Python 3.9+ without ImportError surprises.

import os
# Stdlib `os` — we set environment variables here (LANGSMITH_*, OPENAI_*) so
# downstream libraries that read directly from `os.environ` pick them up.
from functools import lru_cache
# `functools.lru_cache` is a memoization decorator. With `maxsize=1` it turns
# `get_settings` into a thread-safe lazy singleton — Settings is constructed
# once and reused, avoiding repeated .env parsing on every request.
from pathlib import Path
# `pathlib.Path` is the object-oriented filesystem path API. We use it for
# the data directory because it composes paths with `/` and handles mkdir
# semantics nicely.

from pydantic import Field
# `pydantic.Field` is used inside model classes to attach metadata
# (defaults, aliases, validation rules) to model attributes.
from pydantic_settings import BaseSettings, SettingsConfigDict
# `pydantic-settings` is Pydantic v2's split-out module for env-var loaded
# settings. `BaseSettings` is the base class; `SettingsConfigDict` is the
# typed dict for declaring model_config in a v2-compatible way.


class Settings(BaseSettings):
    # Subclass of `BaseSettings`: each attribute becomes an env var binding
    # (case-insensitive) so values can be supplied via the environment or
    # a `.env` file rather than hard-coded.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    # `model_config` is Pydantic v2's per-class configuration hook (it
    # replaces the old `class Config:`). `env_file` tells Pydantic to also
    # load values from a local `.env`; `extra="ignore"` means we silently
    # drop unrecognized env vars instead of raising — useful in dev where
    # the environment has lots of unrelated variables.

    # OpenAI
    # Comment header grouping related fields — purely organizational so the
    # configuration surface is scannable at a glance.
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    # `name: str = Field(...)` is a typed class attribute (PEP 526) with a
    # default. `alias="OPENAI_API_KEY"` tells Pydantic the env var name is
    # the upper-case form, decoupling Python style (snake_case) from the
    # standard env-var convention (UPPER_CASE).
    openai_model: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL")
    # Default model for cheap classifier / critic calls.
    openai_draft_model: str = Field(default="gpt-4o", alias="OPENAI_DRAFT_MODEL")
    # Default model for the more expensive drafter — separated so we can
    # tune cost vs. quality independently.

    # LangSmith
    langsmith_tracing: bool = Field(default=True, alias="LANGSMITH_TRACING")
    # Pydantic auto-coerces "true"/"1"/"yes" env strings to True for booleans.
    langsmith_api_key: str = Field(default="", alias="LANGSMITH_API_KEY")
    # Empty default means "tracing inert when no key is configured".
    langsmith_project: str = Field(default="email-agent", alias="LANGSMITH_PROJECT")
    # Logical project name LangSmith groups traces under.
    langsmith_endpoint: str = Field(
        default="https://api.smith.langchain.com", alias="LANGSMITH_ENDPOINT"
    )
    # Overrideable so self-hosted LangSmith deployments can be targeted.

    # Gmail
    gmail_credentials_file: str = Field(
        default="./credentials/gmail_client_secret.json", alias="GMAIL_CREDENTIALS_FILE"
    )
    # Path (as string) to the OAuth client_secret JSON Google generates when
    # you create a Web-application client.
    gmail_token_file: str = Field(
        default="./credentials/gmail_token.json", alias="GMAIL_TOKEN_FILE"
    )
    # Where we cache the resulting OAuth token after the user completes the
    # consent flow. Read on every boot to rehydrate Gmail credentials.
    gmail_user_id: str = Field(default="me", alias="GMAIL_USER_ID")
    # Gmail API special token: "me" maps to the authenticated user.
    gmail_oauth_redirect_uri: str = Field(
        default="https://mail.callsphere.site/api/auth/google/callback",
        alias="GMAIL_OAUTH_REDIRECT_URI",
    )
    # Must match the redirect URI registered in Google Cloud Console exactly.

    # Gmail push
    push_enabled: bool = Field(default=False, alias="PUSH_ENABLED")
    # Master switch: when False, we fall back to the polling loop instead
    # of registering a Pub/Sub watch on every boot.
    gmail_pubsub_topic: str = Field(default="", alias="GMAIL_PUBSUB_TOPIC")
    # Fully-qualified topic, e.g. `projects/myproj/topics/gmail-events`.
    gmail_webhook_token: str = Field(default="change-me", alias="GMAIL_WEBHOOK_TOKEN")
    # Shared secret appended as `?token=` to the webhook URL. Cheap auth
    # since Gmail's Pub/Sub push doesn't carry our own credentials.

    # App
    app_host: str = Field(default="0.0.0.0", alias="APP_HOST")
    # "0.0.0.0" listens on all interfaces — required inside containers.
    app_port: int = Field(default=8000, alias="APP_PORT")
    # `int` annotation tells Pydantic to coerce the env-var string to int.
    allowed_origins: str = Field(
        default="http://localhost:3000,https://mail.callsphere.site",
        alias="ALLOWED_ORIGINS",
    )
    # Comma-separated CSV string — exposed parsed via the `origins` property
    # below. Single-string env var keeps deployment simple.

    # Storage
    data_dir: str = Field(default="./data", alias="DATA_DIR")
    # Directory holding all SQLite DBs (checkpoints, store, app).

    # Hostinger (deployment helpers)
    hostinger_api_token: str = Field(default="", alias="HOSTINGER_API_TOKEN")
    # Bearer token for the Hostinger developer API.
    hostinger_api_base: str = Field(
        default="https://developers.hostinger.com/api", alias="HOSTINGER_API_BASE"
    )
    # Base URL — overrideable for testing against a staging environment.

    @property
    # `@property` makes the next method behave like a read-only attribute.
    # We use it for *derived* values that depend on raw settings — keeps the
    # API surface tidy (`settings.origins`, not `settings.get_origins()`).
    def origins(self) -> list[str]:
        # Return-type hint with PEP 585 generic syntax.
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]
        # List comprehension: split on commas, strip whitespace, drop empties.
        # CORSMiddleware wants a list[str], not a single CSV string.

    @property
    def data_path(self) -> Path:
        # Computed Path, also responsible for ensuring the directory exists.
        p = Path(self.data_dir)
        p.mkdir(parents=True, exist_ok=True)
        # `parents=True` creates intermediate dirs; `exist_ok=True` is the
        # idempotent flag so subsequent calls don't raise FileExistsError.
        return p

    @property
    def checkpoint_db(self) -> str:
        return str(self.data_path / "checkpoints.sqlite")
        # `Path / "name"` is Pathlib's join operator. SqliteSaver expects a
        # path string, not a Path object, hence the `str(...)` wrap.

    @property
    def store_db(self) -> str:
        return str(self.data_path / "store.sqlite")
        # Separate SQLite file for the LangGraph Store (long-term memory).

    @property
    def app_db(self) -> str:
        return str(self.data_path / "app.sqlite")
        # Separate SQLite file for the dashboard read-model `emails` table.


@lru_cache(maxsize=1)
# Decorator with arguments: caches the single result of `get_settings()`.
# Effectively a thread-safe lazy singleton — Settings is constructed exactly
# once per process, and every caller gets the same instance.
def get_settings() -> Settings:
    s = Settings()
    # Construct the BaseSettings subclass — Pydantic reads env vars / .env
    # at this point and validates them against the field types.
    # Propagate LangSmith env vars so langsmith picks them up automatically.
    if s.langsmith_tracing and s.langsmith_api_key:
        # Both must be set: the boolean toggle and a real API key.
        os.environ["LANGSMITH_TRACING"] = "true"
        # `os.environ[...] = ...` writes back into the process environment so
        # libraries that read env vars directly (e.g. the `langsmith` SDK
        # initialized lazily on first trace) see them.
        os.environ["LANGSMITH_API_KEY"] = s.langsmith_api_key
        os.environ["LANGSMITH_PROJECT"] = s.langsmith_project
        os.environ["LANGSMITH_ENDPOINT"] = s.langsmith_endpoint
    if s.openai_api_key:
        os.environ["OPENAI_API_KEY"] = s.openai_api_key
        # Same pattern for OpenAI — `langchain_openai.ChatOpenAI()` reads the
        # key from env when not passed explicitly.
    return s
    # Return the validated Settings instance to be cached by `lru_cache`.
