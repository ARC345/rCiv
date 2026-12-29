from typing import Literal
from urllib.parse import urlsplit

from pydantic import model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # "production" refuses to start with unsafe or incomplete settings.
    environment: Literal["development", "production"] = "development"

    # Infrastructure
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "password"
    postgres_dsn: str = "postgresql://ras:password@localhost:5432/ras"
    ollama_url: str = "http://localhost:11434"

    # LLM API keys
    groq_api_key: str = ""
    gemini_api_key: str = ""
    deepseek_api_key: str = ""

    # OmniRoute gateway: serves each model named "omniroute/<model>"
    omniroute_url: str = ""
    omniroute_api_key: str = ""

    # Agent LLM (via LiteLLM — used by BaseAgent and RAG query synthesis)
    llm_model: str = "gemini/gemini-2.5-flash"

    # Merge confirmation (second-stage equivalence check before tombstoning).
    # Deliberately a DIFFERENT, stronger model than llm_model: cross-model
    # agreement de-correlates judge errors, and merges are rare enough (~2% of
    # stance verdicts) that per-call cost is irrelevant.
    merge_confirm_model: str = "deepseek/deepseek-v4-pro"

    # Graphiti LLM (entity extraction — needs high token limits)
    graphiti_llm_model: str = "gemini-2.5-flash-lite"
    graphiti_llm_fallback_model: str = "gemini-2.5-flash"
    graphiti_groq_max_tokens: int = 8192

    # Graphiti embedder
    graphiti_embed_model: str = "gemini-embedding-001"
    graphiti_embed_dim: int = 3072

    # Background worker
    worker_poll_interval: int = 10  # seconds between queue polls
    resolve_job_delay: float = 2.0  # seconds between resolve jobs (rate-limit LLM)
    resolve_top_k: int = 10  # candidate nodes retrieved per resolve

    # Webhooks: permit http and internal addresses. Local development only.
    webhook_allow_private: bool = False

    # External APIs
    semantic_scholar_api_key: str = ""

    @model_validator(mode="after")
    def _check_production(self):
        if self.environment != "production":
            return self
        problems = []
        if urlsplit(self.postgres_dsn).password in (None, "", "password"):
            problems.append("POSTGRES_DSN needs a password that is not the default")
        if self.neo4j_password in ("", "password"):
            problems.append("NEO4J_PASSWORD must not be the default")
        if self.webhook_allow_private:
            problems.append("WEBHOOK_ALLOW_PRIVATE must be false")
        if not self.gemini_api_key:
            # Without it, a stub embedder makes all claims look the same.
            problems.append("GEMINI_API_KEY is required for the embeddings")
        for name in ("llm_model", "merge_confirm_model"):
            provider = getattr(self, name).split("/")[0]
            if getattr(self, f"{provider}_api_key", None) == "":
                problems.append(f"{name.upper()} needs {provider.upper()}_API_KEY")
            if provider == "omniroute" and not self.omniroute_url.startswith(
                "https://"
            ):
                problems.append(f"{name.upper()} needs an https OMNIROUTE_URL")
        if problems:
            raise ValueError("unsafe production settings: " + "; ".join(problems))
        return self

    model_config = {
        "env_file": ".env",
        "extra": "ignore",
        "hide_input_in_errors": True,  # keep secrets out of the logs
    }


settings = Settings()
