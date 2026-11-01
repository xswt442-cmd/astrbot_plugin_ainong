"""读战绩。

营地的战绩接口与角色列表不是一套：走JSON 请求体，需要一组固定参数，
响应加密后是游标翻页的结构。字段名以真实响应为准。

输出交给`ainong.stats` 折成模型可读的文本，这里只负责取数与翻页。
"""

from __future__ import annotations

from typing import Any

from ..stats import fetch_hero_table, map_hero_names, summarize, summary_text

__all__ = ["fetch_battles", "fetch_battle_summary", "fetch_battle_data"]

CAMP_SITE = "https://kohcamp.qq.com"

_MAX_PAGES = 3
# 翻页也要过最小请求间隔，营地按账号限流，间隔不够会触发冷却。
_PAGE_INTERVAL_SECONDS = 1.3


async def _request_page(client, camp_id: str, role_id: str, cursor: int) -> dict[str, Any]:
    """取一页场次。

    这个接口用 JSON 请求体，与走表单的角色列表不是一套。实测不带
    `encodeParam` 签名也能通，所以这里不签。
    """
    headers = client._auth_headers(camp_id)
    headers["Content-Type"] = "application/json; charset=UTF-8"

    payload = {
        "option": 0,
        "isMultiGame": 1,
        "apiVersion": 5,
        "lastTime": cursor,
        "recommendPrivacy": 0,
        "friendUserId": camp_id,
    }
    if role_id:
        payload["roleId"] = role_id

    await client._await_gate()

    import json

    async with client._http.post(
        f"{CAMP_SITE}/game/morebattlelist",
        headers=headers,
        json=payload,
    ) as response:
        text = await response.text()
        decrypted = client._decrypt_response(text, response.headers)

    try:
        result = json.loads(decrypted)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"战绩响应不是 JSON：{decrypted[:200]}") from exc

    client._check_business_code(result)
    return result


async def fetch_battles(client, role_id: str = "", pages: int = 1) -> list[dict[str, Any]]:
    """取近期场次。页数越多翻得越深，受接口游标限制。"""
    if client._account is None:
        raise RuntimeError("尚未登录营地账号")
    camp_id = client._account["营地ID"]

    all_matches: list[dict[str, Any]] = []
    cursor = 0
    for page in range(min(pages, _MAX_PAGES)):
        payload = await _request_page(client, camp_id, role_id, cursor)
        data = payload.get("data") or {}
        all_matches.extend(data.get("list") or [])
        if not data.get("hasMore"):
            break
        new_cursor = data.get("lastTime")
        if not new_cursor or new_cursor == cursor:
            break
        cursor = new_cursor
        if page < pages - 1:
            import asyncio

            await asyncio.sleep(_PAGE_INTERVAL_SECONDS)
    return all_matches


async def fetch_battle_data(client, role_id: str = "") -> tuple[str, dict[str, Any]]:
    """取近期战绩，返回 (给模型读的文本, 统计原始字典)。

    统计字典单独给出来是给 PK 用的：两个人的逐项对比**必须由代码算**，不能把
    两份文本丢给模型让它自己比——那样它会给「各有千秋」。
    """
    matches = await fetch_battles(client, role_id, pages=2)
    matches = map_hero_names(matches, await fetch_hero_table())
    stats = summarize(matches)

    tier_label = ""
    for match in matches:
        if match.get("roleJobName"):
            tier_label = str(match["roleJobName"])
            break

    return summary_text(stats, tier_label=tier_label), stats


async def fetch_battle_summary(client, role_id: str = "") -> str:
    """取近期战绩并折成模型可读的文本。"""
    return (await fetch_battle_data(client, role_id))[0]
