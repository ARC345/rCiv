from pydantic_settings import BaseSettings


class Settings(BaseSettings):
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

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()
