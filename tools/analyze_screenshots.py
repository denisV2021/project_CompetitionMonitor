"""Пакетный анализ всех скриншотов из data/screenshots.

Запуск (из корня проекта):
    .\\.venv\\Scripts\\python.exe tools\\analyze_screenshots.py

Результат складывается в data/analysis_results.json и печатается таблицей.
"""

import asyncio
import base64
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.services.openai_service import openai_service  # noqa: E402

SHOTS = ROOT / "data" / "screenshots"
OUT = ROOT / "data" / "analysis_results.json"


def title_from_filename(path: Path) -> str:
    """souzmult_ru.png -> souzmult.ru"""
    return path.stem.replace("_", ".")


async def main() -> None:
    files = sorted(SHOTS.glob("*.png")) + sorted(SHOTS.glob("*.jpg"))
    if not files:
        print(f"Нет картинок в {SHOTS}. Сначала соберите скриншоты через /parse_demo.")
        return

    rows = []
    for path in files:
        mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        image_b64 = base64.b64encode(path.read_bytes()).decode("utf-8")
        result = await openai_service.analyze_image(image_b64, mime)

        rows.append(
            {
                "competitor": title_from_filename(path),
                "file": path.name,
                "design_score": result.design_score,
                "animation_potential": result.animation_potential,
                "visual_style_score": result.visual_style_score,
                "insight": (result.marketing_insights or [""])[0][:200],
            }
        )
        print(
            f"{title_from_filename(path):<20} дизайн {result.design_score:>2}/10   "
            f"анимация {result.animation_potential:>2}/10   "
            f"стиль {result.visual_style_score:>2}/10"
        )

    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")

    design = sum(row["design_score"] for row in rows) / len(rows)
    animation = sum(row["animation_potential"] for row in rows) / len(rows)
    print(f"\nсредний дизайн: {design:.1f}/10 | средний потенциал анимации: {animation:.1f}/10")
    print(f"сохранено: {OUT}")


if __name__ == "__main__":
    asyncio.run(main())
