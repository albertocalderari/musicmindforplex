from dataclasses import dataclass

from musicmind.models.settings import DEFAULT_OPENAI_MODEL


@dataclass(frozen=True)
class Settings:
    db_path: str
    timezone: str = "Europe/London"
    enabled: bool = True
    account_id: int = 1
    model: str = DEFAULT_OPENAI_MODEL
    library: str = "Music"
