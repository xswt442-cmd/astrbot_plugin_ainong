"""微信扫码出码与轮询。

与 QQ 扫码的区别：微信全程走 HTTP，不需要浏览器。营地出一次 SDK 票据，
微信官方接口用它换二维码，之后轮询同一个uuid 取授权码。

签名串的字段顺序与 query 参数的顺序不同，这是协议要求，不要统一。
"""

from __future__ import annotations

import base64
import hashlib
import random
import time
from typing import Any

__all__ = [
    "WECHAT_APPID",
    "WECHAT_QR_URL",
    "WECHAT_POLL_URL",
    "build_poll_query",
    "build_qr_query",
    "build_qr_sign_text",
    "detect_image_type",
    "parse_qr_response",
    "parse_poll_status",
    "sign",
]

# 营地公开客户端的微信 AppID，不是 AppSecret。
WECHAT_APPID = "wxf4b1e8a3e9aaf978"

WECHAT_QR_URL = "https://open.weixin.qq.com/connect/sdk/qrconnect"
WECHAT_POLL_URL = "https://long.open.weixin.qq.com/connect/l/qrconnect"

_SCOPE = "snsapi_userinfo"
_NONCE_LENGTH = 8

_IMAGE_MAGIC = (
    ("/9j/", "image/jpeg"),
    ("iVBOR", "image/png"),
    ("R0lGOD", "image/gif"),
    ("UklGR", "image/webp"),
)
_DEFAULT_IMAGE_TYPE = "image/jpeg"


def _random_digits(length: int = _NONCE_LENGTH) -> str:
    return "".join(str(random.randint(0, 9)) for _ in range(length))


def build_qr_sign_text(appid: str, nonce: str, ticket: str, timestamp: str) -> str:
    """构造签名串。票据在时间戳之前。"""
    return f"appid={appid}&noncestr={nonce}&sdk_ticket={ticket}&timestamp={timestamp}"


def sign(sign_text: str) -> str:
    """SHA-1，取小写十六进制。不是 base64。"""
    return hashlib.sha1(sign_text.encode("utf-8")).hexdigest()


def build_qr_query(ticket: str, timestamp: str | None = None) -> dict[str, str]:
    """构造出码请求的查询参数。"""
    nonce = _random_digits()
    timestamp = timestamp or str(int(time.time()))
    return {
        "appid": WECHAT_APPID,
        "noncestr": nonce,
        "timestamp": timestamp,
        "scope": _SCOPE,
        "signature": sign(build_qr_sign_text(WECHAT_APPID, nonce, ticket, timestamp)),
    }


def build_poll_query(uuid: str) -> dict[str, str]:
    """构造轮询请求的查询参数。"""
    return {"f": "json", "uuid": uuid}


def detect_image_type(image_base64: str) -> str:
    """按 base64 前缀的魔数判断图片类型。微信返回的通常是 JPEG。"""
    for magic, mime in _IMAGE_MAGIC:
        if image_base64.startswith(magic):
            return mime
    return _DEFAULT_IMAGE_TYPE


def parse_qr_response(payload: dict[str, Any]) -> dict[str, str]:
    """取出 uuid 与二维码图片。"""
    if payload.get("errcode") != 0:
        raise RuntimeError(f"微信出码失败：{payload.get('errmsg') or '未知原因'}")

    image = str((payload.get("qrcode") or {}).get("qrcodebase64") or "")
    uuid = str(payload.get("uuid") or "")
    if not image or not uuid:
        raise RuntimeError("微信出码响应里没有二维码")

    return {"uuid": uuid, "二维码": image, "图片类型": detect_image_type(image)}


# 微信扫码的终态与非终态。终态意味着继续等也不会有结果。
_STATE_MAP = {
    405: "已确认",
    404: "已扫码",
    408: "等待",
    402: "过期",
    403: "已取消",
}
_TERMINAL_STATES = {"过期", "已取消"}


def parse_poll_status(payload: dict[str, Any]) -> dict[str, Any]:
    """把轮询响应解析成状态。"""
    raw_code = payload.get("wx_errcode")
    try:
        code = int(raw_code)
    except (TypeError, ValueError):
        return {"状态": "异常", "终态": False, "授权码": None}

    state = _STATE_MAP.get(code, "异常")
    result: dict[str, Any] = {"状态": state, "终态": state in _TERMINAL_STATES, "授权码": None}

    # 已确认必须带授权码，缺了说明响应不完整，按可重试处理。
    if state == "已确认":
        auth_code = str(payload.get("wx_code") or "")
        if not auth_code:
            result["状态"] = "异常"
        else:
            result["授权码"] = auth_code

    return result


def decode_qr(image_base64: str) -> bytes:
    return base64.b64decode(image_base64)
