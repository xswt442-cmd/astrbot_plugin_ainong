"""营地接口的传输层。

负责拼请求头、加解密参数与响应、处理响应业务码。不含业务语义。
"""

from __future__ import annotations

import base64
import json
import secrets
import time
from typing import Any

import aiohttp

from ..crypto.pkcs1 import strip_pkcs1_padding
from ..crypto.xxtea import decrypt as xxtea_decrypt
from ..crypto.xxtea import encrypt as xxtea_encrypt
from ..crypto.xxtea import normalize_key
from .pacing import RateGate

__all__ = ["CampClient", "CampError"]

CAMP_SITE = "https://kohcamp.qq.com"
CAMP_GATEWAY = "https://ssl.kohsocialapp.qq.com:10001"

CAMP_PUBLIC_KEY = (
    "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQC0h62mV/zjJtFsNdfFNlxksfUOpjDI2KCcBrPiA8T7"
    "szABT4InLDTrdXAW84QyGNiazB0i7pgPCNGSAYbiJrCRutZ5jQsVS0Wg/RnXfwVQDJcAHJDjP5IXyroe"
    "LX7NUxDai8nPcpfRsvq6sneobyPexZSH0TlVSnecsJZTj5wu/wIDAQAB"
)

_CLIENT_HEADERS = {
    "cChannelId": "10003391",
    "cClientVersionCode": "2057971306",
    "cClientVersionName": "10.114.0826",
    "cCurrentGameId": "20001",
    "cGameId": "20001",
    "cGzip": "1",
    "cIsArm64": "true",
    "cSupportArm64": "true",
    "cSystem": "android",
    "cSystemVersionCode": "35",
    "cSystemVersionName": "15",
    "cpuHardware": "qcom",
    "gameId": "20001",
    "tinkerId": "2057971306_64_0",
}

# 微信路径的客户端参数。营地区分两个来源，版本号不能与 QQ 路径混用。
_WECHAT_CLIENT_HEADERS = {
    **_CLIENT_HEADERS,
    "cClientVersionCode": "2057957801",
    "cClientVersionName": "10.111.0323",
    "cSystemVersionCode": "34",
    "cSystemVersionName": "14",
    "tinkerId": "2057957801_64_0",
}

_COMMON_HEADERS = {
    "Content-Encrypt": "",
    "Accept-Encrypt": "",
    "NOENCRYPT": "1",
    "X-Client-Proto": "https",
    "User-Agent": "okhttp/4.9.1",
}

_CAMP_GATEWAY = "https://ssl.kohsocialapp.qq.com:10001"
CAMP_GATEWAY = _CAMP_GATEWAY

# 营地返回的业务码
_PLAYER_HIDDEN = -10107
_ACCOUNT_RATE_LIMITED = -30107

_ERROR_TEXTS = {
    _PLAYER_HIDDEN: "该玩家在王者营地关闭了战绩展示，请让对方在营地的隐私设置里打开",
    _ACCOUNT_RATE_LIMITED: "这个营地账号被限流了，冷却中",
}


class CampError(Exception):
    """营地接口返回了失败的业务码。"""


# 冷却信息跨请求存在，账号维度的限流不能按传输实例算——每次查询都新建实例。
GLOBAL_RATE_GATE = RateGate()


class CampClient:
    """营地接口的 HTTP 客户端。每个登录会话持有一个。"""

    def __init__(self) -> None:
        self._http = aiohttp.ClientSession()
        self._account: dict[str, str] | None = None

    async def close(self) -> None:
        await self._http.close()

    async def __aenter__(self) -> CampClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    def bind_account(self, camp_id: str, token: str, symmetric_key: str) -> None:
        self._account = {"营地ID": camp_id, "令牌": token, "对称密钥": symmetric_key}

    def _gate(self):
        """取当前账号的频控闸。冷却信息在账号维度，不在传输实例上。"""
        if self._account is None:
            raise RuntimeError("尚未登录营地账号")
        return GLOBAL_RATE_GATE.gate_for(self._account["营地ID"])

    async def _await_gate(self) -> None:
        """等到可以发请求为止。冷却期长到无法等待时直接报错。"""
        import asyncio

        gate = self._gate()
        if gate.in_cooldown():
            raise CampError(gate.readable_hint())
        wait = gate.wait_seconds()
        if wait > 0:
            await asyncio.sleep(wait)
        gate.record_sent()

    def _auth_headers(self, target_camp_id: str | None = None) -> dict[str, str]:
        if self._account is None:
            raise RuntimeError("尚未登录营地账号")
        headers = dict(_COMMON_HEADERS)
        headers["x-log-uid"] = secrets.token_hex(16).upper()
        headers["token"] = self._account["令牌"]
        headers["userid"] = self._account["营地ID"]
        if target_camp_id is not None:
            headers["friendUserId"] = target_camp_id
        return headers

    def _sign(self, plaintext: dict[str, Any]) -> str:
        """构造请求参数加密串。"""
        assert self._account is not None
        compact = json.dumps(plaintext, separators=(",", ":"))
        key = normalize_key(self._account["对称密钥"].encode("utf-8"))
        return base64.b64encode(xxtea_encrypt(compact.encode("utf-8"), key)).decode("ascii")

    def _decrypt_response(self, text: str, response_headers: Any) -> str:
        """响应头标记加密时才解密。"""
        if response_headers.get("campencrypt") != "true":
            return text
        assert self._account is not None
        key = normalize_key(self._account["对称密钥"].encode("utf-8"))
        return xxtea_decrypt(base64.b64decode(text), key).decode("utf-8")

    async def _request(
        self,
        path: str,
        form: dict[str, str],
        target_camp_id: str | None = None,
        host: str = CAMP_GATEWAY,
    ) -> dict[str, Any]:
        import urllib.parse

        headers = self._auth_headers(target_camp_id)
        headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"

        await self._await_gate()

        ctx = self._http.post(
            f"{host}{path}",
            headers=headers,
            data=urllib.parse.urlencode(form),
        )
        async with ctx as response:
            text = await response.text()
            decrypted = self._decrypt_response(text, response.headers)

        try:
            payload = json.loads(decrypted)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"营地响应不是 JSON：{decrypted[:200]}") from exc

        self._check_business_code(payload)
        return payload

    def _check_business_code(self, payload: dict[str, Any]) -> None:
        code = payload.get("returnCode", 0)
        if code == 0:
            return
        if code == _ACCOUNT_RATE_LIMITED and self._account is not None:
            GLOBAL_RATE_GATE.gate_for(self._account["营地ID"]).mark_rate_limited()
        message = _ERROR_TEXTS.get(code)
        if message is None:
            message = f"营地返回业务码 {code}"
        raise CampError(message)

    async def login(
        self,
        *,
        platform_credentials: dict[str, str] | None = None,
        wechat_code: str | None = None,
        log_id: str | None = None,
    ) -> dict[str, str]:
        """登录营地，返回营地账号信息。

        两条路径的客户端版本号不同，出码方式也不同：QQ 走 YSDK 换票，
        微信走官方扫码。营地按这两个值区分来源，不能混用。
        """
        import uuid

        from .device import build_device_payload
        from .rsa import chunked_encrypt

        if (platform_credentials is None) == (wechat_code is None):
            raise ValueError("必须提供平台凭据或微信授权码，且只能提供其中一个")

        if wechat_code is not None:
            client_headers = dict(_WECHAT_CLIENT_HEADERS)
            login_type = "wx"
            auth_fields = {"code": wechat_code}
        else:
            client_headers = dict(_CLIENT_HEADERS)
            login_type = "openSdk"
            auth_fields = {
                "accessToken": platform_credentials["accessToken"],
                "openId": platform_credentials["openId"],
                "payToken": platform_credentials.get("payToken", ""),
            }

        device_payload = json.dumps(build_device_payload(), separators=(",", ":"))
        nonce = str(int(time.time() * 1000))
        encrypted_payload = base64.b64encode(
            chunked_encrypt(device_payload.encode("utf-8"))
        ).decode("ascii")

        form = {
            **client_headers,
            "cRand": nonce,
            "delOldUser": "0",
            "key1": secrets.token_hex(16),
            "lastLoginTime": "0",
            "lastGetRemarkTime": "0",
            "specialEncodeParam": encrypted_payload,
            "loginType": login_type,
            **auth_fields,
        }

        headers = dict(_COMMON_HEADERS)
        headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        headers["x-log-uid"] = log_id or str(uuid.uuid4()).upper()
        headers.update(client_headers)
        headers["cRand"] = nonce
        headers["specialEncodeParam"] = encrypted_payload

        import urllib.parse

        async with self._http.post(
            f"{CAMP_GATEWAY}/user/login",
            headers=headers,
            data=urllib.parse.urlencode(form),
        ) as response:
            payload = json.loads(await response.text())

        self._check_business_code(payload)
        data = payload.get("data") or {}
        if not data.get("userId") or not data.get("token"):
            raise RuntimeError("营地登录响应里没有账号信息")

        from .encode_res import extract_symmetric_key

        key = extract_symmetric_key(str(data["encodeRes"]))
        account = {
            "营地ID": str(data["userId"]),
            "令牌": str(data["token"]),
            "对称密钥": key,
        }
        self.bind_account(account["营地ID"], account["令牌"], account["对称密钥"])
        return account

    async def list_roles(self) -> list[dict[str, str]]:
        """当前账号下的游戏角色列表。"""
        assert self._account is not None
        form = {
            "friendUserId": self._account["营地ID"],
            "token": self._account["令牌"],
            "userId": self._account["营地ID"],
        }
        payload = await self._request("/game/allrolelistv3", form)
        roles = payload.get("data") or []
        return [
            {
                "角色ID": str(item.get("roleId", "")),
                "名称": str(item.get("roleName", "")),
                "区服描述": str(item.get("roleDesc", "")),
            }
            for item in roles
        ]


def restore_block(ciphertext: bytes) -> bytes:
    """剥掉 PKCS#1 v1.5 块结构。"""
    return strip_pkcs1_padding(ciphertext)
