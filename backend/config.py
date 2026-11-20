"""
Конфигурация приложения
"""
import logging
import os
import sys
from typing import List

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

load_dotenv()


# === Настройка логирования ===
def setup_logging():
    """Настройка логирования для всего приложения"""
    log_format = "%(asctime)s | %(levelname)-8s | %(name)-25s | %(message)s"
    date_format = "%Y-%m-%d %H:%M:%S"

    logging.basicConfig(
        level=logging.INFO,
        format=log_format,
        datefmt=date_format,
        handlers=[logging.StreamHandler(sys.stdout)],
    )

    # Уменьшаем логи от сторонних библиотек
    for name in (
        "httpx",
        "httpcore",
        "openai",
        "urllib3",
        "selenium",
        "WDM",
        "requests",
    ):
        logging.getLogger(name).setLevel(logging.WARNING)

    return logging.getLogger("competitor_monitor")


logger = setup_logging()


class Settings(BaseSettings):
    """Настройки приложения"""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # === Провайдер моделей ===
    # gigachat — GigaChat API (Sber); proxyapi — OpenAI-совместимый ProxyAPI
    llm_provider: str = "gigachat"

    # ProxyAPI (OpenAI-совместимый)
    proxy_api_key: str = ""
    proxy_api_base_url: str = "https://api.proxyapi.ru/openai/v1"
    openai_model: str = "gpt-4o-mini"
    openai_vision_model: str = "gpt-4o-mini"

    # GigaChat (Sber)
    gigachat_auth_key: str = ""
    gigachat_scope: str = "GIGACHAT_API_PERS"
    gigachat_model: str = "GigaChat-2-Max"
    gigachat_vision_model: str = "GigaChat-2-Max"
    gigachat_base_url: str = "https://api.giga.chat/v1"
    gigachat_ssl_verify: bool = True

    # API
    api_host: str = "0.0.0.0"
    api_port: int = 8000

    # История
    history_file: str = "history.json"
    max_history_items: int = 10

    # Парсер
    parser_timeout: int = 20
    parser_user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )

    # === Конкуренты для парсинга (/parse_demo, вкладка «Парсинг») ===
    # Ниша: анимационные и моушн-студии
    competitor_urls: List[str] = [
        "https://souzmult.ru",
        "https://parovoz.tv",
        "https://animaccord.com",
        "https://kinoatis.ru",
        "https://smeshariki.ru",
    ]


settings = Settings()
