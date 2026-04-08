from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "password"
    postgres_dsn: str = "postgresql://ras:password@localhost:5432/ras"
    ollama_url: str = "http://localhost:11434"
    groq_api_key: str = ""
    gemini_api_key: str = ""
    llm_model: str = "groq/llama-3.3-70b-versatile"

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()
