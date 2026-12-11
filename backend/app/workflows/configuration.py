"""Workflow limits and checkpoint settings (environment variables / root ``.env``)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.database.config import PROJECT_ROOT


class WorkflowSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # LangGraph super-step limit per run. The longest normal path is about 11 steps.
    agent_recursion_limit: int = Field(default=25, ge=4, le=100)
    agent_max_supervisor_steps: int = Field(default=8, ge=1, le=20)
    agent_confidence_threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    agent_max_clarifications: int = Field(default=2, ge=1, le=5)
    agent_max_failed_turns: int = Field(default=2, ge=1, le=5)
    agent_history_limit: int = Field(default=20, ge=2, le=100)
    # LangGraph's checkpoint tables live in their own schema so Alembic never sees them.
    checkpoint_schema: str = Field(default="langgraph", pattern=r"^[a-z_][a-z0-9_]{0,62}$")
    checkpoint_pool_size: int = Field(default=5, ge=1, le=50)


@lru_cache
def get_workflow_settings() -> WorkflowSettings:
    return WorkflowSettings()
