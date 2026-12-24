from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Owner URL is used only by the seed command.
    owner_database_url: SecretStr = SecretStr("")
    reader_database_url: SecretStr
    auth_database_url: SecretStr
    reader_password: SecretStr = SecretStr("")
    auth_password: SecretStr = SecretStr("")

    llm_model: str = "ollama:qwen3:8b"  # "<provider>:<model>"
    ollama_base_url: str = "http://localhost:11434"
    llm_timeout_seconds: float = 120
    # Set to your provider's prices to get a cost per answer; unset means "unknown".
    input_price_per_million: float | None = None
    output_price_per_million: float | None = None

    embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    model_cache_dir: str = ".models"
    chroma_dir: str = ".chroma"

    timezone: str = "Asia/Dhaka"
    max_rows: int = 100
    max_products_in_prompt: int = 200
    bangla_date_hints: bool = True
    statement_timeout_ms: int = 5000
