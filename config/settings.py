"""Centralized runtime settings loaded from environment variables with safe defaults."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Tuple

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env", override=False)


def _resolve_path(raw_path: str) -> Path:
    path = Path(raw_path)
    return path if path.is_absolute() else PROJECT_ROOT / path


class Settings(BaseModel):
    """Typed configuration for local data generation, storage, and analytics."""

    project_root: Path = Field(default=PROJECT_ROOT)
    data_dir: Path = Field(default=PROJECT_ROOT / "data")
    sql_dir: Path = Field(default=PROJECT_ROOT / "sql")
    duckdb_path: Path = Field(
        default_factory=lambda: _resolve_path(
            os.getenv("DUCKDB_PATH", "data/commerce.duckdb")
        )
    )
    analytics_sql_path: Path = Field(
        default=PROJECT_ROOT / "sql" / "analytics_queries.sql"
    )
    traffic_model_path: Path = Field(
        default_factory=lambda: _resolve_path(
            os.getenv("TRAFFIC_MODEL_PATH", "data/traffic_model.joblib")
        )
    )
    llm_cache_path: Path = Field(
        default_factory=lambda: _resolve_path(
            os.getenv("LLM_CACHE_PATH", "data/llm_cache.json")
        )
    )
    gemini_model: str = Field(
        default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    )

    random_seed: int = Field(
        default_factory=lambda: int(os.getenv("RANDOM_SEED", "42"))
    )
    total_traffic_rows: int = Field(
        default_factory=lambda: int(os.getenv("TOTAL_TRAFFIC_ROWS", "50000")),
        gt=0,
    )
    total_sku_rows: int = Field(
        default_factory=lambda: int(os.getenv("TOTAL_SKU_ROWS", "500")),
        gt=0,
    )
    dirty_sku_ratio: float = Field(
        default_factory=lambda: float(os.getenv("DIRTY_SKU_RATIO", "0.40")),
        ge=0.0,
        le=1.0,
    )

    # Infrastructure cost assumptions (INR) for egress/compute analytics
    egress_cost_inr_per_gb: float = Field(default=7.50, gt=0.0)
    origin_compute_inr_per_1k_req: float = Field(default=1.20, gt=0.0)

    # Domain enums
    categories: Tuple[str, ...] = ("Electronics", "Kitchen", "Apparel", "Groceries")
    traffic_types: Tuple[str, ...] = (
        "Human_Shopper",
        "Hostile_Scraper",
        "Friendly_AI_Agent",
    )

    @field_validator("duckdb_path")
    @classmethod
    def _ensure_duckdb_extension(cls, value: Path) -> Path:
        if value.suffix != ".duckdb":
            raise ValueError(f"duckdb_path must end with .duckdb, got {value}")
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
