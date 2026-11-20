"""Клиент GigaChat API (Sber) для анализа конкурентов.

Внутри проекта играет роль «OpenAI-совместимого» провайдера: снаружи
остаются те же методы и те же JSON-ответы, что ожидает openai_service.

Механики GigaChat, которые здесь важны:

* OAuth 2.0: ключ авторизации -> access_token на 30 минут (кешируется);
* обычный чат: POST /chat/completions (один system-промпт, и он первый);
* изображения передаются не base64-инлайном, а файлом:
  POST /files (purpose=general) -> id -> attachments.
"""

from __future__ import annotations

import base64
import logging
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

import requests
import urllib3

LOGGER = logging.getLogger("competitor_monitor.gigachat")

OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"


class GigaChatError(RuntimeError):
    """Ошибка GigaChat API или разбора ответа."""


class GigaChatClient:
    """Синхронный клиент: токен, чат, vision через attachments."""

    def __init__(
        self,
        auth_key: str,
        *,
        scope: str = "GIGACHAT_API_PERS",
        model: str = "GigaChat-2-Max",
        vision_model: Optional[str] = None,
        base_url: str = "https://api.giga.chat/v1",
        verify_ssl: bool = True,
        timeout: int = 120,
    ) -> None:
        if not auth_key:
            raise GigaChatError(
                "Не задан GIGACHAT_AUTH_KEY — добавьте ключ авторизации в .env"
            )

        self._auth_key = auth_key
        self._scope = scope
        self._model = model
        self._vision_model = vision_model or model
        self._base_url = base_url.rstrip("/")
        self._verify = verify_ssl
        self._timeout = timeout

        self._session = requests.Session()
        if not verify_ssl:
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

        self._token: Optional[str] = None
        self._token_deadline: float = 0.0
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ auth

    def _access_token(self) -> str:
        if self._token and time.time() < self._token_deadline - 60:
            return self._token

        with self._lock:
            if self._token and time.time() < self._token_deadline - 60:
                return self._token

            headers = {
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
                "RqUID": str(uuid.uuid4()),
                "Authorization": f"Basic {self._auth_key}",
            }
            try:
                response = self._session.post(
                    OAUTH_URL,
                    headers=headers,
                    data={"scope": self._scope},
                    timeout=60,
                    verify=self._verify,
                )
            except requests.RequestException as exc:
                raise GigaChatError(
                    "Не удалось получить токен GigaChat: проверьте сеть "
                    "и флаг GIGACHAT_SSL_VERIFY"
                ) from exc

            if response.status_code != 200:
                raise GigaChatError(
                    f"GigaChat OAuth вернул {response.status_code}: "
                    f"{response.text[:300]}"
                )

            payload = response.json()
            token = payload.get("access_token")
            if not token:
                raise GigaChatError("GigaChat не вернул access_token")

            expires_at = payload.get("expires_at")
            deadline = time.time() + 29 * 60
            if isinstance(expires_at, (int, float)) and expires_at > 0:
                deadline = (
                    expires_at / 1000
                    if expires_at > 10_000_000_000
                    else float(expires_at)
                )

            self._token = token
            self._token_deadline = min(deadline, time.time() + 29 * 60)
            LOGGER.info("Токен GigaChat получен, действует ~29 минут")
            return token

    def _headers(self, *, accept: str = "application/json") -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self._access_token()}",
            "Accept": accept,
        }

    # ------------------------------------------------------------------ chat

    def chat(
        self,
        messages: List[Dict[str, Any]],
        *,
        model: Optional[str] = None,
        temperature: float = 0.7,
    ) -> str:
        """Обычный текстовый запрос. Промпт пользователя идёт в content."""

        payload: Dict[str, Any] = {
            "model": model or self._model,
            "messages": messages,
            "temperature": temperature,
        }

        try:
            response = self._session.post(
                f"{self._base_url}/chat/completions",
                headers={**self._headers(), "Content-Type": "application/json"},
                json=payload,
                timeout=self._timeout,
                verify=self._verify,
            )
        except requests.RequestException as exc:
            raise GigaChatError("Сетевая ошибка при запросе к GigaChat") from exc

        if response.status_code == 429:
            raise GigaChatError(
                "GigaChat: слишком много запросов (429). У физлица доступен "
                "один параллельный запрос — попробуйте ещё раз через минуту."
            )
        if response.status_code >= 400:
            raise GigaChatError(
                f"GigaChat вернул {response.status_code}: {response.text[:300]}"
            )

        try:
            message = response.json()["choices"][0]["message"]
        except (KeyError, IndexError, ValueError) as exc:
            raise GigaChatError("Неожиданный формат ответа GigaChat") from exc

        return (message.get("content") or "").strip()

    def chat_with_image(
        self,
        system_prompt: str,
        user_prompt: str,
        image_base64: str,
        *,
        mime_type: str = "image/jpeg",
        temperature: float = 0.7,
    ) -> str:
        """Анализ изображения: файл заливается в GigaChat и идёт в attachments."""

        image_bytes = _decode_base64(image_base64)
        file_id = self._upload(image_bytes, mime_type)

        messages = [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": user_prompt,
                "attachments": [file_id],
            },
        ]
        return self.chat(
            messages, model=self._vision_model, temperature=temperature
        )

    def _upload(self, content: bytes, content_type: str) -> str:
        filename = {
            "image/jpeg": "image.jpg",
            "image/png": "image.png",
            "image/webp": "image.webp",
            "image/gif": "image.gif",
        }.get(content_type, "image.jpg")

        try:
            response = self._session.post(
                f"{self._base_url}/files",
                headers=self._headers(),
                files={
                    "file": (filename, content, content_type),
                },
                data={"purpose": "general"},
                timeout=self._timeout,
                verify=self._verify,
            )
        except requests.RequestException as exc:
            raise GigaChatError("Сетевая ошибка при загрузке файла в GigaChat") from exc

        if response.status_code >= 400:
            raise GigaChatError(
                f"Загрузка файла в GigaChat не удалась: {response.status_code} "
                f"{response.text[:200]}"
            )

        payload = response.json()
        file_id = payload.get("id")
        if not file_id:
            raise GigaChatError("GigaChat не вернул идентификатор файла")
        return str(file_id)


def _decode_base64(value: str) -> bytes:
    """Принимает data-URI или чистый base64."""

    if value.startswith("data:"):
        _, _, value = value.partition(",")

    try:
        return base64.b64decode(value)
    except (ValueError, TypeError) as exc:
        raise GigaChatError("Не удалось декодировать изображение из base64") from exc
