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

    # Agent LLM (via LiteLLM — used by BaseAgent and RAG query synthesis)
    llm_model: str = "gemini/gemini-2.5-flash"

    # Graphiti LLM (entity extraction — needs high token limits)
    graphiti_llm_model: str = "gemini-2.5-flash-lite"
    graphiti_llm_fallback_model: str = "gemini-2.5-flash"
    graphiti_groq_max_tokens: int = 8192

    # Graphiti embedder
    graphiti_embed_model: str = "gemini-embedding-001"
    graphiti_embed_dim: int = 3072

    # Verification worker
    verification_workers: int = 2  # max concurrent verifications
    verification_poll_interval: int = 10  # seconds between queue polls

    # Claim extraction
    claim_dedup_threshold: float = (
        0.92  # cosine similarity above which a new claim is a duplicate
    )
    extraction_job_delay: float = (
        7.0  # seconds between extraction jobs — stay under Gemini free tier 10 RPM
    )

    # External APIs
    semantic_scholar_api_key: str = ""

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()
