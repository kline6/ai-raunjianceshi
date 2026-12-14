"""DB 作用域的设置。"""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class DbSettings(BaseSettings):
    """数据库连接配置。"""

    model_config = SettingsConfigDict(env_prefix="DIVINE_", extra="ignore")

    database_url: str = Field(default="postgresql+asyncpg://divine:divine@localhost:5432/divine")
    echo_sql: bool = Field(default=False)
    pool_size: int = Field(default=5)
    max_overflow: int = Field(default=10)
