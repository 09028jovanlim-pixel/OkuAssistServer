from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings are read from the .env file (or real environment variables)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    supabase_url: str = ""
    supabase_anon_key: str = ""
    auth_required: bool = True

    llm_base_url: str = "http://localhost:11434/v1"
    llm_api_key: str = "ollama"
    llm_model: str = "llama3.1:8b"
    llm_timeout_seconds: float = 120
    # "openai" = OpenAI chat format (Ollama, OpenRouter, ...). "anthropic" = Anthropic Messages format (ILMU /anthropic, ...)
    llm_provider: str = "openai"
    llm_max_tokens: int = 1024

    # Route planning (openrouteservice.org)
    ors_api_key: str = ""
    ors_base_url: str = "https://api.heigit.org/openrouteservice"

    # Map data servers for /places, comma separated. Empty = the built-in public servers.
    overpass_urls: str = ""


settings = Settings()
