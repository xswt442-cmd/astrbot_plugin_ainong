"""微信扫码的完整流程。

营地出 SDK 票据 → 微信官方换二维码 → 轮询等授权码 → 营地换登录态。
全程 HTTP，不需要浏览器。

出码与等待分成两步：二维码要立刻发给用户，扫码在后台等。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from typing import Any

from .wechat import (
    WECHAT_POLL_URL,
    WECHAT_QR_URL,
    build_poll_query,
    build_qr_query,
    parse_poll_status,
    parse_qr_response,
)

__all__ = ["WechatQrSession"]

CAMP_GATEWAY = "https://ssl.kohsocialapp.qq.com:10001"
SDK_TICKET_URL = f"{CAMP_GATEWAY}/a/getwxsdkticket"

_POLL_INTERVAL_SECONDS = 2
_REQUEST_TIMEOUT_SECONDS = 35


class WechatQrSession:
    """一次微信扫码会话。出码后可以等扫码完成。"""

    def __init__(self) -> None:
        self._http: Any = None
        self._uuid = ""

    async def create_qr(self) -> str:
        """出二维码，返回 base64 图片内容。"""
        import aiohttp

        from ..camp.transport import _COMMON_HEADERS

        timeout = aiohttp.ClientTimeout(total=_REQUEST_TIMEOUT_SECONDS)
        self._http = aiohttp.ClientSession(timeout=timeout)

        ticket = await self._fetch_ticket(_COMMON_HEADERS)
        async with self._http.get(WECHAT_QR_URL, params=build_qr_query(ticket)) as response:
            result = parse_qr_response(json.loads(await response.text()))

        self._uuid = result["uuid"]
        return result["二维码"]

    async def _fetch_ticket(self, common_headers: dict[str, str]) -> str:
        import uuid

        headers = dict(common_headers)
        headers["x-log-uid"] = str(uuid.uuid4()).upper()

        async with self._http.post(SDK_TICKET_URL, headers=headers) as response:
            payload = json.loads(await response.text())

        if payload.get("returnCode") != 0:
            raise RuntimeError(f"营地出票失败：{payload.get('returnMsg') or '未知原因'}")

        ticket = str((payload.get("data") or {}).get("sdkTicket") or "")
        if not ticket:
            raise RuntimeError("营地返回的票据为空")
        return ticket

    async def wait_for_code(self, timeout_seconds: int, on_done: Callable[[str], Any]) -> None:
        """轮询等用户扫码，拿到授权码后交给回调处理。"""
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            async with self._http.get(
                WECHAT_POLL_URL, params=build_poll_query(self._uuid)
            ) as response:
                state = parse_poll_status(json.loads(await response.text()))

            if state["授权码"]:
                await on_done(state["授权码"])
                return
            if state["终态"]:
                raise RuntimeError(
                    "二维码已失效，请重新发 /爱农 绑定"
                    if state["状态"] == "过期"
                    else "扫码被取消，请重新发 /爱农 绑定"
                )
            await asyncio.sleep(_POLL_INTERVAL_SECONDS)

        raise TimeoutError("扫码超时，请重新发 /爱农 绑定")

    async def close(self) -> None:
        if self._http is not None and not self._http.closed:
            await self._http.close()
