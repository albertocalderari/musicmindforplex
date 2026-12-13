from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    db_path: str
    timezone: str = "Europe/London"
    enabled: bool = True
    account_id: int = 1
    model: str = "gpt-4o-mini"
    library: str = "Music"
