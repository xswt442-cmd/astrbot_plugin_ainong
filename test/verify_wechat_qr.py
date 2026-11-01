"""微信出码的真实验证。

走到二维码出来为止，不需要人扫码。出码成功说明签名正确、
AppID 有效、SDK 票据拿到手。轮询与营地登录要人参与，另行验证。
"""

import asyncio
import json
import sys
import uuid

import aiohttp

sys.path.insert(0, ".")

from ainong.auth.wechat import (
    WECHAT_POLL_URL,
    WECHAT_QR_URL,
    build_poll_query,
    build_qr_query,
    parse_poll_status,
    parse_qr_response,
)
from ainong.camp.transport import _COMMON_HEADERS, CAMP_GATEWAY

SDK_TICKET_URL = f"{CAMP_GATEWAY}/a/getwxsdkticket"


async def main() -> int:
    log_id = str(uuid.uuid4()).upper()

    headers = dict(_COMMON_HEADERS)
    headers["x-log-uid"] = log_id

    async with aiohttp.ClientSession() as session:
        # 第一步：取 SDK 票据。签名不同，这一步用的是微信的 SHA-1 规则。
        async with session.post(SDK_TICKET_URL, headers=headers) as response:
            payload = json.loads(await response.text())

        print(f"[票据] returnCode={payload.get('returnCode')}")
        if payload.get("returnCode") != 0:
            print(f"  完整响应：{json.dumps(payload, ensure_ascii=False)[:300]}")
            return 1
        ticket = str((payload.get("data") or {}).get("sdkTicket") or "")
        print(f"  拿到票据，长度 {len(ticket)}（内容不打印）")
        if not ticket:
            return 1

        # 第二步：用票据换二维码。
        query = build_qr_query(ticket)
        async with session.get(WECHAT_QR_URL, params=query) as response:
            qr_payload = json.loads(await response.text())

        print(f"\n[出码] errcode={qr_payload.get('errcode')}")
        if qr_payload.get("errcode") != 0:
            print(f"  完整响应：{json.dumps(qr_payload, ensure_ascii=False)[:300]}")
            return 1

        result = parse_qr_response(qr_payload)
        print(f"  uuid={result['uuid']}")
        print(f"  二维码长度={len(result['二维码'])} base64 字符")
        print(f"  图片类型={result['图片类型']}")

        # 第三步：轮询一次，确认签名与 uuid 有效（此时应返回等待扫码）。
        async with session.get(
            WECHAT_POLL_URL, params=build_poll_query(result["uuid"])
        ) as response:
            poll_payload = json.loads(await response.text())

        state = parse_poll_status(poll_payload)
        print(f"\n[轮询] wx_errcode={poll_payload.get('wx_errcode')}")
        print(f"  解析状态={state['状态']} 终态={state['终态']}")
        print(f"  原始响应：{json.dumps(poll_payload, ensure_ascii=False)[:200]}")

        if state["状态"] == "等待":
            print("\n结论：签名正确，出码与轮询链路可用。二维码在等待扫码。")
            return 0
        print(f"\n结论：链路返回了 {state['状态']}，需要检查。")
        return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
