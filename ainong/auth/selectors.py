"""授权页上的二维码元素查找。

QQ 授权页的二维码有多个历史版本，元素标识不一致，且可能出现在子框架中。
"""

from __future__ import annotations

from typing import Any

__all__ = ["find_qr_element"]

SELECTOR_CANDIDATES = (
    "#qrlogin_img",
    ".qrlogin_img",
    'img[src*="ptqrshow"]',
    'img[src*="qrcode"]',
    "canvas#qrlogin_canvas",
    ".qrlogin canvas",
)

_MIN_SIDE = 40
_PER_WAIT_MS = 400
_TOTAL_WAIT_SECONDS = 40


async def find_qr_element(page: Any):
    """在所有框架中查找二维码元素，找不到返回 None。"""
    import asyncio
    import time

    deadline = time.monotonic() + _TOTAL_WAIT_SECONDS
    while time.monotonic() < deadline:
        for frame in page.frames:
            for selector in SELECTOR_CANDIDATES:
                locator = frame.locator(selector).first
                try:
                    box = await locator.bounding_box(timeout=_PER_WAIT_MS)
                    if (
                        box
                        and box["width"] > _MIN_SIDE
                        and box["height"] > _MIN_SIDE
                        and await locator.is_visible()
                    ):
                        return locator
                except Exception:
                    # 不同页面版本可能不含当前选择器，继续试下一个。
                    continue
        await asyncio.sleep(0.5)
    return None
