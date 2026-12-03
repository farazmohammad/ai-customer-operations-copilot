from pydantic import Field, SecretStr

from pydantic_settings import (
    BaseSettings,
    SettingsConfigDict,
)


class Settings(BaseSettings):

    app_name: str = "AI Customer Operations Copilot"

    environment: str = "development"

    debug: bool = True

    database_url: str

    gemini_api_key: str

    # JWT authentication configuration.

    jwt_secret_key: SecretStr = Field(
        min_length=64,
    )

    jwt_access_token_expire_minutes: int = Field(
        default=30,
        ge=1,
        le=60,
    )

    jwt_issuer: str = "customer-operations-copilot"

    jwt_audience: str = "customer-operations-api"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )


settings = Settings()