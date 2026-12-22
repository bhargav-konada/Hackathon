from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Additional Bus Demand Allocation API"
    environment: str = "development"
    database_url: str = "sqlite:///./smartbus.db"
    auto_init_db: bool = True
    cors_origins: str = "http://localhost:3000,http://localhost:5173,http://127.0.0.1:8000,http://localhost:8000,null"
    bus_capacity: int = 50
    min_additional_demand: int = 25
    duplicate_window_minutes: int = 20
    normal_bus_wait_window_minutes: int = 15
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def allowed_origins(self) -> list[str]:
        return [x.strip() for x in self.cors_origins.split(",") if x.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
