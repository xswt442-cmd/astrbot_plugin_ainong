"""通过 Playwright 服务操作浏览器。

AstrBot 容器不装浏览器，扫码登录交给独立的浏览器服务。这里用 Playwright
自带的 WebSocket 协议连接它，浏览器生命周期由本进程控制，退出时全部释放。

playwright 只在 `qq-verify` 依赖组里，装了这条才可用。所以 import 放在
`浏览器会话.__aenter__` 里而不是模块顶层：没装 playwright 的环境下插件照常
加载，微信那条路也不受影响，只有 QQ 扫码会明确报「没装 playwright」。

两个实测得到的行为，不处理就会失败：

1. QQ 把 `auth://tauth.qq.com/` 回调改写成 `http://auth//tauth.qq.com/?code=...`，
   这个主机名不存在。必须拦截并中止，否则浏览器会去解析一个不存在的域名。
2. 深链接不触发普通 HTTP 请求，只轮询页面 URL 会漏掉授权码。要同时监听
   导航事件和网络请求。
"""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlparse

__all__ = ["BrowserSession", "playwright_available", "wait_for_auth_code", "save_qr_image"]

_CALLBACK_ROUTE = "http://auth//tauth.qq.com/**"
_NAV_TIMEOUT_MS = 45000


def playwright_available() -> bool:
    """playwright 装了没。没装只有 QQ 扫码不可用，其余功能正常。"""
    try:
        import playwright.async_api  # noqa: F401
    except ImportError:
        return False
    return True


@dataclass
class BrowserSession:
    """一个独占的浏览器上下文。退出时释放全部资源。"""

    service_url: str
    mobile_ua: str
    qr_path: str = ""
    _pw: Any = None
    _context: Any = None
    page: Any = None
    _auth_code: str | None = field(default=None, init=False)
    _find_qr: Any = None

    async def __aenter__(self) -> BrowserSession:
        # 延迟到真正要用浏览器时才 import playwright。没装的环境下插件照常
        # 加载，微信那条路也不受影响。
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RuntimeError(
                "QQ 扫码登录需要 playwright，但没装。"
                "装它：uv sync --group qq-verify，或在容器里 pip install playwright。"
                "只用微信绑定的话用不到这个功能。"
            ) from exc

        from .selectors import find_qr_element

        self._find_qr = find_qr_element
        self._pw = await async_playwright().start()
        browser = await self._pw.chromium.connect(self.service_url)
        self._context = await browser.new_context(
            user_agent=self.mobile_ua,
            viewport={"width": 420, "height": 760},
            is_mobile=True,
        )
        self._context.on("request", lambda r: self._record(r.url))

        async def _intercept(route: Any) -> None:
            self._record(route.request.url)
            await route.abort()

        await self._context.route(_CALLBACK_ROUTE, _intercept)
        await self._new_page()
        return self

    async def _new_page(self) -> None:
        """开一个页面并挂上授权码捕获。

        每次换二维码都换新页面：授权页带自动刷新参数，旧页面上的元素随时
        会被替换掉，继续用它取图不可靠。
        """
        self.page = await self._context.new_page()

        cdp = await self._context.new_cdp_session(self.page)
        await cdp.send("Page.enable")
        cdp.on(
            "Page.frameRequestedNavigation",
            lambda e: self._record(e.get("url", "")),
        )
        cdp.on("Page.windowOpen", lambda e: self._record(e.get("url", "")))
        self.page.on("framenavigated", lambda f: self._record(f.url))

    async def reopen_page(self, url: str) -> None:
        """丢掉旧页面，用新页面重新打开授权页。"""
        old_page = self.page
        self._auth_code = None
        await self._new_page()
        if old_page is not None:
            await old_page.close()
        response = await self.page.goto(url, wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
        if response is not None and not response.ok:
            raise RuntimeError(f"授权页返回 HTTP {response.status}")

    async def __aexit__(self, *exc: object) -> None:
        if self._context is not None:
            await self._context.close()
        if self._pw is not None:
            await self._pw.stop()

    def reset_auth_code(self) -> None:
        """清掉上一轮可能带回来的授权码。"""
        self._auth_code = None

    def _record(self, url: str) -> None:
        if self._auth_code or not url or "code=" not in url:
            return
        value = parse_qs(urlparse(url).query).get("code", [None])[0]
        if value:
            self._auth_code = value

    async def open(self, url: str) -> None:
        response = await self.page.goto(url, wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
        if response is not None and not response.ok:
            raise RuntimeError(f"授权页返回 HTTP {response.status}")

    @property
    def auth_code(self) -> str | None:
        return self._auth_code

    async def get_qr(self) -> str:
        """取当前授权页的二维码，同时存到约定路径。

        授权页带自动刷新参数，元素随时可能在截图前被替换掉。
        所以整个查找过程重试几轮，而不是遇到一次失败就放弃。
        """
        import asyncio

        if self._find_qr is None:
            raise RuntimeError("浏览器会话还没启动")

        last_error: Exception | None = None
        for _ in range(3):
            try:
                element = await self._find_qr(self.page)
                if element is None:
                    raise RuntimeError("授权页已打开，但二维码没有加载出来")
                data = await element.screenshot(type="png", timeout=5000)
            except Exception as exc:
                last_error = exc
                await asyncio.sleep(1)
                continue

            if self.qr_path:
                with open(self.qr_path, "wb") as f:
                    f.write(data)
            return base64.b64encode(data).decode("ascii")

        raise RuntimeError(f"取二维码失败：{last_error}")


async def wait_for_auth_code(
    session: BrowserSession, timeout_seconds: int, interval_seconds: int
) -> str:
    import asyncio
    import time

    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if session.auth_code:
            return session.auth_code
        await asyncio.sleep(interval_seconds)
    raise TimeoutError(f"{timeout_seconds} 秒内没有等到扫码完成")


def save_qr_image(image: str, directory: str | None = None) -> str:
    path = os.path.join(directory or os.environ.get("TMP", "."), "ainong_qq_qr.png")
    with open(path, "wb") as f:
        f.write(base64.b64decode(image))
    return path
