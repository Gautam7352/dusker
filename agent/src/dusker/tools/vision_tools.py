"""Screen capture & local OCR tool (mss + Pillow <=1280px + RapidOCR)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any


MAX_WIDTH_PX = 1280


def process_image_or_screen(
    vault_root: Path,
    inbox_dir: Path,
    image_path: str | None = None,
    save_to_inbox: bool = False,
) -> dict[str, Any]:
    """Capture screen or load image, downscale to <=1280px width, and run RapidOCR."""
    from PIL import Image
    from rapidocr_onnxruntime import RapidOCR

    if image_path:
        src = Path(image_path).expanduser()
        if not src.is_absolute():
            src = vault_root / src
        if not src.is_file():
            return {"error": f"Image not found: {src}"}
        img = Image.open(src).convert("RGB")
        source_label = str(src)
    else:
        import mss

        with mss.mss() as sct:
            monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            raw = sct.grab(monitor)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        source_label = "screen_capture"

    if img.width > MAX_WIDTH_PX:
        ratio = MAX_WIDTH_PX / float(img.width)
        new_h = max(1, int(round(img.height * ratio)))
        img = img.resize((MAX_WIDTH_PX, new_h), Image.Resampling.LANCZOS)

    saved_path: str | None = None
    if save_to_inbox:
        inbox_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = inbox_dir / f"capture_{stamp}.png"
        img.save(out, format="PNG", optimize=True)
        saved_path = str(out)

    import numpy as np

    ocr = RapidOCR()
    result, _ = ocr(np.array(img))
    lines = [item[1] for item in result] if result else []
    return {
        "source": source_label,
        "width": img.width,
        "height": img.height,
        "saved_path": saved_path,
        "ocr_text": "\n".join(lines)[:8000],
    }
