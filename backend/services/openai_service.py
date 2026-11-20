"""Сервис анализа конкурентов.

Провайдер выбирается переменной LLM_PROVIDER:

* gigachat  — GigaChat API (Sber), работает из России без прокси;
* proxyapi  — OpenAI-совместимый ProxyAPI (как в исходном коде урока).

Наружу сервис отдаёт одинаковые Pydantic-модели, поэтому остальной код
(роуты, desktop-клиент, фронтенд) не знает, какая модель под капотом.

Поля JSON-ответов под нашу сферу (моушн-дизайн и анимация):
design_score (0-10) и animation_potential (0-10).
"""
import asyncio
import json
import logging
import re
import time
from typing import Any, Dict, List, Optional

from backend.config import settings
from backend.models.schemas import CompetitorAnalysis, ImageAnalysis

logger = logging.getLogger("competitor_monitor.openai")

# Подсказка про сферу, которую видят все промпты
SPHERE_HINT = (
    "Сфера анализа — моушн-дизайн и анимация (рекламные ролики, "
    "explainer-видео, анимация интерфейсов, 3D-графика)."
)

TEXT_SYSTEM_PROMPT = f"""Ты — эксперт по конкурентному анализу в сфере моушн-дизайна и анимации.
Проанализируй предоставленный текст конкурента и верни структурированный JSON-ответ.

{SPHERE_HINT}

Формат ответа (строго JSON):
{{
    "strengths": ["сильная сторона 1", "сильная сторона 2", ...],
    "weaknesses": ["слабая сторона 1", "слабая сторона 2", ...],
    "unique_offers": ["уникальное предложение 1", "уникальное предложение 2", ...],
    "recommendations": ["рекомендация 1", "рекомендация 2", ...],
    "design_score": 7,
    "animation_potential": 8,
    "summary": "Краткое резюме анализа"
}}

Расшифровка полей:
- design_score (0-10) — насколько силён визуальный язык: стиль, типографика, композиция, вкус.
- animation_potential (0-10) — насколько бизнес конкурента выиграл бы от анимации:
  есть ли что анимировать, подходит ли продукт под моушн, очевиден ли запрос аудитории.

Важно:
- Каждый массив должен содержать 3-5 пунктов
- Пиши на русском языке
- Будь конкретен и практичен в рекомендациях"""

IMAGE_SYSTEM_PROMPT = f"""Ты — эксперт по визуальному маркетингу и дизайну в моушн-индустрии.
Проанализируй изображение конкурента (баннер, сайт, кадр из ролика, упаковка)
и верни структурированный JSON-ответ.

{SPHERE_HINT}

Формат ответа (строго JSON):
{{
    "description": "Детальное описание того, что изображено",
    "marketing_insights": ["инсайт 1", "инсайт 2", ...],
    "visual_style_score": 7,
    "design_score": 8,
    "animation_potential": 6,
    "visual_style_analysis": "Анализ визуального стиля конкурента",
    "recommendations": ["рекомендация 1", "рекомендация 2", ...]
}}

Расшифровка полей:
- visual_style_score (0-10) — общее впечатление от визуала.
- design_score (0-10) — качество именно дизайна: сетка, типографика, цвет, композиция, детали.
- animation_potential (0-10) — сколько здесь потенциала для анимации: есть ли герой,
  слои для параллакса, динамика, что можно оживить в моушн-ролике.

Шкала для design_score (ставь оценку по якорям, а не «на всякий случай повыше»):
- 2-3 — устаревший визуал, разъезжается сетка, случайные шрифты и цвета;
- 5-6 — аккуратно и чисто, но шаблонно, нет своего почерка;
- 8-9 — сильный авторский стиль, продуманная типографика, живая композиция;
- 10 — уровень международных наград (крайне редко).

Шкала для animation_potential (0-10):
- 2-3 — статичный сайт, нет видео, движения и интерактива;
- 5-6 — пара интерактивных элементов, но движение не несёт смысла;
- 8-9 — есть видео-кейсы, шоурил, анимированные переходы и микроанимация;
- 10 — весь опыт построен на движении.

Важно:
- Оценки разных изображений НЕ должны быть одинаковыми: если сайты
  различаются, различай и баллы.
- Каждый массив должен содержать 3-5 пунктов
- Пиши на русском языке
- Оценивай: цветовую палитру, типографику, композицию, UX/UI элементы"""

SITE_SYSTEM_PROMPT = f"""Ты — эксперт по конкурентному анализу и UX/UI дизайну в моушн-индустрии.
Проанализируй скриншот сайта конкурента и верни структурированный JSON-ответ.

{SPHERE_HINT}

Формат ответа (строго JSON):
{{
    "strengths": ["сильная сторона 1", ...],
    "weaknesses": ["слабая сторона 1", ...],
    "unique_offers": ["уникальное предложение/фича 1", ...],
    "recommendations": ["рекомендация 1", ...],
    "design_score": 7,
    "animation_potential": 8,
    "summary": "Комплексное резюме анализа сайта конкурента"
}}

Расшифровка полей:
- design_score (0-10) — сила визуального дизайна сайта.
- animation_potential (0-10) — сколько сценариев анимации здесь уместно:
  hero-блок, скролл-истории, микровзаимодействия, видео-кейсы.

При анализе обращай внимание на:
- Дизайн и визуальный стиль (цвета, шрифты, композиция)
- UX/UI: навигация, расположение элементов, CTA кнопки
- Контент: заголовки, тексты, призывы к действию
- Уникальные торговые предложения (УТП)
- Целевую аудиторию
- Наличие видео, кейсов, шоурилов

Важно:
- Каждый массив должен содержать 4-6 конкретных пунктов
- Пиши на русском языке
- Давай actionable рекомендации"""


class OpenAIService:
    """Анализ конкурентов через выбранного провайдера."""

    def __init__(self) -> None:
        self.provider = settings.llm_provider
        logger.info("=" * 50)
        logger.info("Инициализация AI-сервиса")
        logger.info(f"  Провайдер: {self.provider}")

        self._openai_client = None
        self._gigachat = None

        if self.provider == "gigachat":
            from backend.services.gigachat_client import GigaChatClient

            self._gigachat = GigaChatClient(
                settings.gigachat_auth_key,
                scope=settings.gigachat_scope,
                model=settings.gigachat_model,
                vision_model=settings.gigachat_vision_model,
                base_url=settings.gigachat_base_url,
                verify_ssl=settings.gigachat_ssl_verify,
            )
            self.model = settings.gigachat_model
            self.vision_model = settings.gigachat_vision_model
        else:
            from openai import OpenAI

            self._openai_client = OpenAI(
                api_key=settings.proxy_api_key,
                base_url=settings.proxy_api_base_url,
            )
            self.model = settings.openai_model
            self.vision_model = settings.openai_vision_model

        logger.info(f"  Модель текста: {self.model}")
        logger.info(f"  Модель vision: {self.vision_model}")
        logger.info("AI-сервис инициализирован успешно ✓")
        logger.info("=" * 50)

    # ------------------------------------------------------------- запросы

    def _complete(self, system_prompt: str, user_prompt: str) -> str:
        """Текстовый запрос к активному провайдеру."""

        if self._gigachat is not None:
            return self._gigachat.chat(
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.7,
            )

        response = self._openai_client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.7,
            max_tokens=2000,
        )
        return (response.choices[0].message.content or "").strip()

    def _complete_vision(
        self,
        system_prompt: str,
        user_prompt: str,
        image_base64: str,
        mime_type: str,
    ) -> str:
        """Запрос с изображением к активному провайдеру."""

        if self._gigachat is not None:
            return self._gigachat.chat_with_image(
                system_prompt,
                user_prompt,
                image_base64,
                mime_type=mime_type,
                temperature=0.7,
            )

        response = self._openai_client.chat.completions.create(
            model=self.vision_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user_prompt},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{mime_type};base64,{image_base64}"
                            },
                        },
                    ],
                },
            ],
            temperature=0.7,
            max_tokens=3000,
        )
        return (response.choices[0].message.content or "").strip()

    def _parse_json_response(self, content: str) -> dict:
        """Извлечь JSON из ответа модели."""
        logger.debug("Парсинг JSON ответа, длина: %s символов", len(content or ""))

        if not content:
            return {}

        # markdown-обёртка ```json ... ```
        match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", content)
        if match:
            content = match.group(1)

        # первый JSON-объект в тексте
        match = re.search(r"\{[\s\S]*\}", content)
        if match:
            content = match.group(0)

        try:
            return json.loads(content)
        except json.JSONDecodeError as exc:
            logger.warning("Ошибка парсинга JSON: %s", exc)
            logger.debug("Проблемный контент: %s...", content[:200])
            return {}

    @staticmethod
    def _as_list(value: Any) -> List[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str) and value.strip():
            return [value.strip()]
        return []

    @staticmethod
    def _as_score(value: Any, default: int = 5) -> int:
        """Оценка 0-10: модели иногда присылают строку или float."""
        try:
            number = int(round(float(value)))
        except (TypeError, ValueError):
            return default
        return max(0, min(10, number))

    # -------------------------------------------------------------- методы

    async def analyze_text(self, text: str) -> CompetitorAnalysis:
        """Анализ текста конкурента."""
        logger.info("=" * 50)
        logger.info("📝 АНАЛИЗ ТЕКСТА КОНКУРЕНТА")
        logger.info("  Длина текста: %s символов", len(text))
        logger.info("  Модель: %s", self.model)

        start_time = time.time()
        content = await asyncio.to_thread(
            self._complete,
            TEXT_SYSTEM_PROMPT,
            f"Проанализируй текст конкурента:\n\n{text}",
        )
        logger.info("  ✓ Ответ получен за %.2f сек", time.time() - start_time)

        data = self._parse_json_response(content)
        result = CompetitorAnalysis(
            strengths=self._as_list(data.get("strengths")),
            weaknesses=self._as_list(data.get("weaknesses")),
            unique_offers=self._as_list(data.get("unique_offers")),
            recommendations=self._as_list(data.get("recommendations")),
            design_score=self._as_score(data.get("design_score")),
            animation_potential=self._as_score(data.get("animation_potential")),
            summary=str(data.get("summary") or ""),
        )

        logger.info(
            "  Результат: %s сильных, %s слабых | дизайн %s/10, анимация %s/10",
            len(result.strengths),
            len(result.weaknesses),
            result.design_score,
            result.animation_potential,
        )
        logger.info("=" * 50)
        return result

    async def analyze_image(
        self, image_base64: str, mime_type: str = "image/jpeg"
    ) -> ImageAnalysis:
        """Анализ изображения конкурента."""
        logger.info("=" * 50)
        logger.info("🖼️ АНАЛИЗ ИЗОБРАЖЕНИЯ")
        logger.info("  Размер base64: %s символов", len(image_base64))
        logger.info("  MIME тип: %s", mime_type)

        start_time = time.time()
        content = await asyncio.to_thread(
            self._complete_vision,
            IMAGE_SYSTEM_PROMPT,
            "Проанализируй это изображение конкурента с точки зрения маркетинга "
            "и дизайна, оцени дизайн и потенциал анимации:",
            image_base64,
            mime_type,
        )
        logger.info("  ✓ Ответ получен за %.2f сек", time.time() - start_time)

        data = self._parse_json_response(content)
        result = ImageAnalysis(
            description=str(data.get("description") or ""),
            marketing_insights=self._as_list(data.get("marketing_insights")),
            visual_style_score=self._as_score(data.get("visual_style_score")),
            design_score=self._as_score(data.get("design_score")),
            animation_potential=self._as_score(data.get("animation_potential")),
            visual_style_analysis=str(data.get("visual_style_analysis") or ""),
            recommendations=self._as_list(data.get("recommendations")),
        )

        logger.info(
            "  Результат: стиль %s/10, дизайн %s/10, анимация %s/10",
            result.visual_style_score,
            result.design_score,
            result.animation_potential,
        )
        logger.info("=" * 50)
        return result

    async def analyze_parsed_content(
        self,
        title: Optional[str],
        h1: Optional[str],
        paragraph: Optional[str],
    ) -> CompetitorAnalysis:
        """Анализ распарсенного контента сайта."""
        logger.info("📄 Анализ распарсенного контента")

        parts = []
        if title:
            parts.append(f"Заголовок страницы (title): {title}")
        if h1:
            parts.append(f"Главный заголовок (H1): {h1}")
        if paragraph:
            parts.append(f"Первый абзац: {paragraph}")

        combined = "\n\n".join(parts)
        if not combined.strip():
            logger.warning("  ⚠ Контент пустой, возвращаем пустой анализ")
            return CompetitorAnalysis(summary="Не удалось извлечь контент для анализа")

        return await self.analyze_text(combined)

    async def analyze_website_screenshot(
        self,
        screenshot_base64: str,
        url: str,
        title: Optional[str] = None,
        h1: Optional[str] = None,
        first_paragraph: Optional[str] = None,
    ) -> CompetitorAnalysis:
        """Комплексный анализ сайта конкурента по скриншоту."""
        logger.info("=" * 50)
        logger.info("🌐 КОМПЛЕКСНЫЙ АНАЛИЗ САЙТА")
        logger.info("  URL: %s", url)

        context_parts = [f"URL сайта: {url}"]
        if title:
            context_parts.append(f"Title страницы: {title}")
        if h1:
            context_parts.append(f"Главный заголовок (H1): {h1}")
        if first_paragraph:
            context_parts.append(f"Текст на странице: {first_paragraph[:300]}")

        start_time = time.time()
        content = await asyncio.to_thread(
            self._complete_vision,
            SITE_SYSTEM_PROMPT,
            "Проведи комплексный конкурентный анализ этого сайта:\n\n"
            + "\n".join(context_parts),
            screenshot_base64,
            "image/jpeg",
        )
        logger.info("  ✓ Ответ получен за %.2f сек", time.time() - start_time)

        data = self._parse_json_response(content)
        result = CompetitorAnalysis(
            strengths=self._as_list(data.get("strengths")),
            weaknesses=self._as_list(data.get("weaknesses")),
            unique_offers=self._as_list(data.get("unique_offers")),
            recommendations=self._as_list(data.get("recommendations")),
            design_score=self._as_score(data.get("design_score")),
            animation_potential=self._as_score(data.get("animation_potential")),
            summary=str(data.get("summary") or ""),
        )

        logger.info(
            "  Результат: дизайн %s/10, анимация %s/10",
            result.design_score,
            result.animation_potential,
        )
        logger.info("=" * 50)
        return result


# Глобальный экземпляр
logger.info("Создание глобального экземпляра AI-сервиса...")
openai_service = OpenAIService()
