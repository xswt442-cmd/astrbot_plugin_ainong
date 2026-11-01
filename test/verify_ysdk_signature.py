"""A/B 对照：签名正确与签名错误时，服务端返回是否不同。

如果两者返回相同，说明服务端没有实际验签，这个测试就没有意义；
只有两者不同，才能证明签名构造真的被服务端校验。
"""

import asyncio
import json
import sys
import time

import aiohttp

sys.path.insert(0, ".")

from ainong.auth.ysdk import YSDK_URL, build_auth_headers

BODY = json.dumps(
    {"appID": "1105200115", "loginCode": "invalid-code-for-signature-check"},
    separators=(",", ":"),
)


async def send(session: aiohttp.ClientSession, headers: dict[str, str]) -> tuple[int, str]:
    async with session.post(YSDK_URL, headers=headers, data=BODY.encode("utf-8")) as resp:
        return resp.status, await resp.text()


async def main() -> int:
    timestamp = str(int(time.time()))
    ok_headers = build_auth_headers(BODY, timestamp)

    bad_headers = dict(ok_headers)
    bad_headers["Auth-Secret-Digest"] = "AAAAAAAAAAAAAAAAAAAAAAAAAAAA"

    # 时间戳改成别的值，签名随之为另一串，也应被拒
    bad_time_headers = dict(ok_headers)
    bad_time_headers["Auth-Request-Time"] = str(int(time.time()) - 3600)

    async with aiohttp.ClientSession() as session:
        ok_status, ok_response = await send(session, ok_headers)
        bad_status, bad_response = await send(session, bad_headers)
        bad_time_status, bad_time_response = await send(session, bad_time_headers)

    print(f"签名正确      HTTP {ok_status}  {ok_response[:200]}")
    print(f"摘要篡改      HTTP {bad_status}  {bad_response[:200]}")
    print(f"时间戳错配    HTTP {bad_time_status}  {bad_time_response[:200]}")

    all_three_differ = len({ok_response, bad_response, bad_time_response}) == 3
    if all_three_differ:
        print("\n结论：三种情况的响应各不相同，服务端确实在验签。签名构造正确。")
        return 0
    if ok_response != bad_response:
        print("\n结论：签名正确与摘要篡改的响应不同，服务端在验签。")
        return 0
    print("\n结论：响应相同，无法证明服务端验签通过。这个验证没有得出结论。")
    return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
