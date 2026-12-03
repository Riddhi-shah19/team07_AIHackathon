"""Application configuration and runtime settings."""

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CACHE_DIR = BASE_DIR / "cache"
DB_PATH = CACHE_DIR / "triage_state.db"
EMBED_CACHE_PATH = CACHE_DIR / "embeddings_cache.npz"
EMBED_META_PATH = CACHE_DIR / "embeddings_meta.json"


class Settings(BaseSettings):
    """Runtime settings loaded from environment or .env file."""

    gemini_api_key: str = ""
    gemini_base_url: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_embed_model: str = "gemini-embedding-001"
    session_secret: str = "ge-triage-dev-secret-change-in-prod"
    novel_issue_threshold: float = 0.44
    emerging_incident_threshold: float = 0.65

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def has_gemini_key(self) -> bool:
        """Return True when a non-placeholder API key is configured."""
        key = (self.gemini_api_key or "").strip()
        return bool(key) and key != "your_gemini_api_key_here"

    @property
    def use_openai_compatible(self) -> bool:
        """Return True when a custom base URL is set or key uses sk- OpenAI/LiteLLM format."""
        return bool(self.gemini_base_url.strip()) or self.gemini_api_key.strip().startswith("sk-")


settings = Settings()
