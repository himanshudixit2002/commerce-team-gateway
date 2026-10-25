from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    app_database_url: str = "sqlite+aiosqlite:///./.local/gateway.db"
    admin_email: str = ""
    admin_password: str = ""
    api_key_pepper: str = ""
    public_origin: str = "http://app.gateway.test"
    cookie_secure: bool = False
    session_hours: int = 12
    credential_store: str = "file"
    credential_directory: str = ".local/credentials"
    credential_namespace: str = "commerce-credentials"
    allowed_upstream_hosts: str = "localhost,127.0.0.1"
    allowed_upstream_ports: str = "8000,8101,8102,8103"
    allowed_upstream_endpoints: str = ""
    mcp_allowed_hosts: str = "localhost:*,127.0.0.1:*,app.gateway.test,gateway.commerce-app.svc.cluster.local:*"
    default_servers: str = "[]"
    refresh_seconds: float = 5
    discovery_timeout: float = 4
    call_timeout: float = 8
    gateway_internal_url: str = "http://127.0.0.1:8000/mcp"
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = ""
    llm_api_key: str = ""
    llm_timeout: float = 25
    agent_timeout: float = 60
    max_chat_tools: int = 60


@lru_cache
def get_settings() -> Settings:
    return Settings()
