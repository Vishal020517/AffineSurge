import os
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Optional

class Settings(BaseSettings):
    DATABASE_URL: str = "sqlite:///./data/cardiotrack.db"
    MONGO_URI: Optional[str] = None
    GEMINI_API_KEY: Optional[str] = None
    
    # Load settings from .env file
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

settings = Settings()

# Ensure SQLite data directory exists
db_path = settings.DATABASE_URL
if db_path.startswith("sqlite:///"):
    sqlite_file = db_path.replace("sqlite:///", "")
    sqlite_dir = os.path.dirname(sqlite_file)
    if sqlite_dir and not os.path.exists(sqlite_dir):
        os.makedirs(sqlite_dir, exist_ok=True)
