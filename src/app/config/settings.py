from functools import lru_cache
from pathlib import Path

from pydantic import Field, BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict
import yaml


CONFIG_DIR = Path(__file__).resolve().parent
CONFIG_PATH = CONFIG_DIR / "config.yaml"
ENVS_DIR = CONFIG_DIR / "envs"


class SessionConfig(BaseModel):
    max_sessions: int
    session_timeout: int


class LLMConfig(BaseModel):
    model: str
    temperature: float
    provider: str = "ollama"  # ollama | openai


class RedisConfig(BaseModel):
    host: str
    port: int
    password: str | None = None
    ssl: bool = False
    ssl_cert_reqs: str = "none"
    db: int = 0
    max_connections: int = 50
    socket_timeout: int = 5
    socket_connect_timeout: int = 5
    conversation_ttl: int
    cache_ttl: dict
    max_messages_per_conversation: int


class AppConfig(BaseModel):
    debug: bool = False
    env: str = "personal"
    # Single-user default. Multi-user deployments must derive tenant from authenticated identity.
    default_tenant: str = "personal"
    default_namespace: str = "default"
    enable_audit_log: bool = False


class MemoryConfig(BaseModel):
    enabled: bool = True
    namespace_default: str = "default"
    episodic_retention_days: int = 180
    episode_summary_every: int = 20
    recall_k: int = 8
    context_max_chars: int = 4000


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    # Secrets / env-derived values
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openai_base_url: str = Field(default="", alias="OPENAI_BASE_URL")

    # LLM gateway (preferred keys)
    llm_provider: str = Field(default="", alias="LLM_PROVIDER")  # openai|ollama; empty => use yaml llm.provider
    openai_model: str = Field(default="", alias="OPENAI_MODEL")
    ollama_base_url: str = Field(default="", alias="OLLAMA_BASE_URL")
    ollama_url: str = Field(default="", alias="OLLAMA_URL")  # alt name
    ollama_model: str = Field(default="", alias="OLLAMA_MODEL")
    ollama_embed_model: str = Field(default="nomic-embed-text", alias="OLLAMA_EMBED_MODEL")

    # MCP (optional JSON string or comma paths in future; keep simple for now)
    mcp_config_path: str = Field(default="", alias="MCP_CONFIG_PATH")

    # Structured config (from YAML)
    app: AppConfig
    session: SessionConfig
    llm: LLMConfig
    redis: RedisConfig
    memory: MemoryConfig = Field(default_factory=MemoryConfig)

    @classmethod
    def load_settings(cls) -> "Settings":
        yaml_data = load_yaml()
        env_name = yaml_data.get("app", {}).get("env", "personal")
        env_file_path = ENVS_DIR / f".env.{env_name}"
        return cls(_env_file=str(env_file_path), **yaml_data)


def load_yaml() -> dict:
    try:
        with open(CONFIG_PATH, "r") as f:
            return yaml.safe_load(f) or {}
    except FileNotFoundError:
        return {}


@lru_cache()
def get_settings() -> Settings:
    return Settings.load_settings()


settings = get_settings()
