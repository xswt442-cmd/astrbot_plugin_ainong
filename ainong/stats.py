"""战绩统计。

把营地接口的原始场次数据折成能直接交给模型的结论：打什么模式、什么段位、
常用哪些英雄、近期的表现。输出是紧凑文本而不是 JSON——模型读文本更省
token，也更容易从中得出有话说的评价。
"""

from __future__ import annotations

import json
import random
import re
from typing import Any

__all__ = [
    "fetch_hero_table",
    "map_hero_names",
    "summarize",
    "summary_text",
    "streak_text",
    "contrast_points",
    "contrast_text",
    "advantage_count",
    "draw_outcome",
]

_HERO_LIST_URL = "https://pvp.qq.com/web201605/js/herolist.json"

_TOP_HEROES = 5
_ONE_DECIMAL = 1

_hero_table_cache: dict[int, str] | None = None


async def fetch_hero_table() -> dict[int, str]:
    """取官方英雄编号到中文名的对照表。

    战绩接口只给英雄编号不给名字，模型看到数字没法判断，所以要映射。
    这张表是公开静态资源，取一次缓存在进程内。
    """
    global _hero_table_cache
    if _hero_table_cache is not None:
        return _hero_table_cache

    import aiohttp

    from .log import log_msg

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(_HERO_LIST_URL) as response:
                response.raise_for_status()
                entries = json.loads(await response.text())
    except Exception as exc:  # noqa: BLE001 - 拿不到就用编号，不影响查战绩
        # 以前这里是裸 `return {}`，失败完全静默。审核把「静默请求未声明的域名」
        # 视为隐藏网络访问，所以至少留一条 warning。
        log_msg("warning", f"英雄名对照表拉取失败，退回显示编号：{type(exc).__name__}: {exc}")
        return {}

    _hero_table_cache = {
        int(item["ename"]): str(item["cname"]) for item in entries if "ename" in item
    }
    return _hero_table_cache


def map_hero_names(
    matches: list[dict[str, Any]], table: dict[int, str] | None = None
) -> list[dict]:
    """给场次补上英雄名。查不到时保持原样，编号仍然可用。"""
    table = table or {}
    result = []
    for match in matches:
        enriched = dict(match)
        if not enriched.get("heroName"):
            name = table.get(int(enriched["heroId"])) if enriched.get("heroId") else None
            if name:
                enriched["heroName"] = name
        result.append(enriched)
    return result


def _is_win(match: dict[str, Any]) -> bool:
    """接口里 gameresult 为1 是胜、2 是负。

    这个取值由真实响应统计确认：星耀段位 20 胜 10 负的账号，两者交叉后
    gameresult 稳定分成 20 与 10 两组，与段位相符。
    """
    return str(match.get("gameresult", "")) == "1"


def _hero_name(match: dict[str, Any]) -> str:
    """接口不返回英雄名，只有编号。这里用编号占位。"""
    name = match.get("heroName")
    if name:
        return str(name)
    hero_id = match.get("heroId")
    return str(hero_id) if hero_id else "未知"


def _mean(matches: list[dict[str, Any]], key: str) -> float:
    if not matches:
        return 0.0
    return sum(float(match.get(key, 0) or 0) for match in matches) / len(matches)


def _round1(value: float) -> float:
    return round(value, _ONE_DECIMAL)


def _distribution(matches: list[dict[str, Any]], key_of) -> list[tuple[str, int]]:
    """按取键统计场次，降序返回 (名字, 场次数)。"""
    counts: dict[str, int] = {}
    for match in matches:
        key = str(key_of(match))
        counts[key] = counts.get(key, 0) + 1
    return sorted(counts.items(), key=lambda kv: -kv[1])


def _optional_number(match: dict[str, Any], *keys: str) -> float | None:
    """按候选键名依次取一个数，全都没有时返回 None。

    同一份数据在不同接口版本里键名不一致（`mvp` / `mvpcnt`、`gold` / `coin`），
    按候选列表试比写死一个稳。取不到就还 None——上层据此决定这一项显不显示，
    而不是拿 0 冒充「这项数据是 0」。
    """
    for key in keys:
        value = match.get(key)
        if value is None or value == "":
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return None


def _peak_score(matches: list[dict[str, Any]]) -> float | None:
    """最新一个「有效」的巅峰分，没有巅峰赛场次时返回 None。

    列表接口每场都带 `newMasterMatchScore`，没打过巅峰赛的号全是 1200（巅峰赛
    初始分）。照着直接显示，等于告诉模型「这人巅峰 1200」，而事实是他没打过。
    """
    peak_matches = [match for match in matches if "巅峰" in str(match.get("mapName") or "")]
    if not peak_matches:
        return None
    value = _latest_value(peak_matches, "newMasterMatchScore", "masterMatchScore")
    if value is None or value == _PEAK_INITIAL_SCORE:
        return None
    return value


def _recent_form(matches: list[dict[str, Any]], limit: int = 10) -> list[bool]:
    """最近 N 场的胜负，最新在前。"""
    return [_is_win(match) for match in matches[:limit]]


def streak_text(seq: list[bool]) -> str:
    """胜负序列折成一行字，如「胜胜负负胜」。"""
    return "".join("胜" if win else "负" for win in seq)


def _longest_win_streak(matches: list[dict[str, Any]]) -> int:
    longest = current = 0
    for match in matches:
        if _is_win(match):
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest


def _latest_value(matches: list[dict[str, Any]], *keys: str) -> float | None:
    """取最新一场里这几个键的值（场次是最新在前）。"""
    for match in matches:
        value = _optional_number(match, *keys)
        if value is not None:
            return value
    return None


# 奖牌图标地址里就带着等级与职业，如 `…/evaluateV3/silver_archer.png`。
# 这是实测出来的：40 场里金牌 12、银牌 18，职业词是 warrior/mage/assassin/archer/tank。
_MEDAL_IMAGE = re.compile(r"/(gold|silver|bronze)_([a-z]+)")

_MEDAL_TIERS = {"gold": "金牌", "silver": "银牌", "bronze": "铜牌"}
_ROLE_NAMES = {
    "warrior": "战士",
    "mage": "法师",
    "assassin": "刺客",
    "archer": "射手",
    "shooter": "射手",
    "tank": "坦克",
    "support": "辅助",
}


def _medal(match: dict[str, Any]) -> tuple[str, str] | None:
    """从奖牌图地址里解出 (等级, 职业)。没有奖牌返回 None。"""
    url = str(match.get("evaluateUrl") or match.get("evaluateUrlV2") or "")
    hit = _MEDAL_IMAGE.search(url)
    if not hit:
        return None
    tier = _MEDAL_TIERS.get(hit.group(1))
    if not tier:
        return None
    return tier, _ROLE_NAMES.get(hit.group(2), hit.group(2))


def _count_flag(matches: list[dict[str, Any]], key: str) -> int:
    """数一数有多少场带这个 0/1 标记。"""
    return sum(1 for match in matches if int(match.get(key, 0) or 0))


# 巅峰赛分数。列表接口每场都带 newMasterMatchScore，没打过巅峰赛的号全是 1200
# （巅峰赛初始分），直接显示会把「没打过」说成「1200 分」。
_PEAK_INITIAL_SCORE = 1200.0


def summarize(matches: list[dict[str, Any]]) -> dict[str, Any]:
    """把一场次列表折成统计结论。"""
    total = len(matches)
    if total == 0:
        return {
            "总场次": 0,
            "胜场": 0,
            "负场": 0,
            "胜率": 0.0,
            "平均击杀": 0.0,
            "平均死亡": 0.0,
            "平均助攻": 0.0,
            "KDA": 0.0,
            "mvp次数": 0,
            "svp次数": 0,
            "平均评分": 0.0,
            "平均时长分钟": 0.0,
            "模式分布": [],
            "常用英雄": [],
            "当前连胜": 0,
            "当前连败": 0,
            "最长连胜": 0,
            "最近走势": [],
            "走势文本": "",
            "奖牌": {},
            "奖牌位置": [],
            "高光": {},
            "局内评价": [],
            "星数": None,
            "巅峰分": None,
        }

    wins = sum(1 for match in matches if _is_win(match))

    # 场次按时间倒序（最新在前），所以当前连胜要从头数连续同结果的场。
    streak = 0
    for match in matches:
        if _is_win(match):
            streak += 1
        else:
            break
    losing_streak = 0
    for match in matches:
        if not _is_win(match):
            losing_streak += 1
        else:
            break

    hero_groups: dict[str, list[dict[str, Any]]] = {}
    for match in matches:
        hero_groups.setdefault(_hero_name(match), []).append(match)

    hero_stats = sorted(
        (
            (
                name,
                len(group),
                _round1(sum(1 for match in group if _is_win(match)) / len(group) * 100),
            )
            for name, group in hero_groups.items()
        ),
        key=lambda x: -x[1],
    )

    # 场均 KDA 与各项均值。死亡为 0 时按击杀+助攻计，不写成无穷大——
    # 文本里出现「inf」比数字不好看，语义上也是「没死过，KDA 拉满」。
    kills = _mean(matches, "killcnt")
    deaths = _mean(matches, "deadcnt")
    assists = _mean(matches, "assistcnt")
    kda = (kills + assists) / deaths if deaths else kills + assists

    avg_minutes = _mean(matches, "usedTime") / 60

    form = _recent_form(matches)
    mvp_count = _count_flag(matches, "mvpcnt")

    # 奖牌：等级计数 + 拿奖最多的职业。
    medal_counts: dict[str, int] = {}
    role_counts: dict[str, int] = {}
    for match in matches:
        outcome = _medal(match)
        if outcome is None:
            continue
        medal_counts[outcome[0]] = medal_counts.get(outcome[0], 0) + 1
        role_counts[outcome[1]] = role_counts.get(outcome[1], 0) + 1

    return {
        "总场次": total,
        "胜场": wins,
        "负场": total - wins,
        "胜率": _round1(wins / total * 100),
        "平均击杀": _round1(kills),
        "平均死亡": _round1(deaths),
        "平均助攻": _round1(assists),
        "KDA": _round1(kda),
        "mvp次数": mvp_count,
        # 败方 MVP 就是 SVP，字段是 losemvp。别按名字猜成 svp。
        "svp次数": _count_flag(matches, "losemvp"),
        "平均评分": _round1(_mean(matches, "gradeGame")),
        "平均时长分钟": _round1(avg_minutes),
        "模式分布": _distribution(matches, lambda match: match.get("mapName", "")),
        "常用英雄": hero_stats[:_TOP_HEROES],
        "当前连胜": streak,
        "当前连败": losing_streak,
        "最长连胜": _longest_win_streak(matches),
        "最近走势": form,
        "走势文本": streak_text(form),
        "奖牌": medal_counts,
        "奖牌位置": sorted(role_counts.items(), key=lambda kv: -kv[1]),
        "高光": {
            "一血": _count_flag(matches, "firstBlood"),
            "超神": _count_flag(matches, "godLikeCnt"),
            "三杀": _count_flag(matches, "hero1TripleKillCnt"),
            "四杀": _count_flag(matches, "hero1UltraKillCnt"),
        },
        "局内评价": [
            (name, count)
            for name, count in _distribution(matches, lambda match: match.get("desc") or "")
            if name
        ],
        # 段位星数只看最新一场（场次倒序），比拿全期平均更贴近「现在」。
        "星数": _latest_value(matches, "stars"),
        "巅峰分": _peak_score(matches),
    }


def summary_text(summary: dict[str, Any], *, tier_label: str = "", peak: str = "") -> str:
    """把统计折成给模型读的紧凑文本。

    带不出值的维度直接不出现——营地接口各版本字段不一致，缺字段时宁可不写，
    也不要拿 0 充数让模型以为「这项是 0」。
    """
    if not summary["总场次"]:
        return "这个角色还没有可查的近期战绩。"

    lines = []

    segment = tier_label or "未定级"
    if summary.get("星数"):
        segment += f" {int(summary['星数'])}星"
    header = [f"段位 {segment}"]
    peak_text = peak or (f"{int(summary['巅峰分'])}" if summary.get("巅峰分") else "")
    if peak_text:
        header.append(f"巅峰分 {peak_text}")
    header.append(f"近{summary['总场次']}场 {summary['胜场']}胜{summary['负场']}负")
    header.append(f"胜率 {summary['胜率']}%")
    lines.append(" ｜ ".join(header))

    mode_items = [f"{name}{count}场" for name, count in summary["模式分布"][:3]]
    rest = sum(count for _, count in summary["模式分布"][3:])
    if rest:
        mode_items.append(f"其他{rest}场")
    if mode_items:
        lines.append(f"模式：{'、'.join(mode_items)}")

    heroes = "、".join(f"{name} {count}场 {rate}%" for name, count, rate in summary["常用英雄"])
    if heroes:
        lines.append(f"常用英雄：{heroes}")

    lines.append(
        f"场均 {summary['平均击杀']}/{summary['平均死亡']}/{summary['平均助攻']}"
        f"（击杀/死亡/助攻），KDA {summary['KDA']}，平均评分 {summary['平均评分']}，"
        f"平均时长 {summary['平均时长分钟']}分钟"
    )

    if summary["mvp次数"] or summary.get("svp次数"):
        honors = []
        # 场次够多时带上占比，一两次 MVP 在长样本里和短样本里含义完全不同。
        if summary["mvp次数"]:
            share = f"（{_round1(summary['mvp次数'] / summary['总场次'] * 100)}%）"
            honors.append(f"MVP {summary['mvp次数']} 次{share if summary['总场次'] >= 10 else ''}")
        if summary.get("svp次数"):
            honors.append(f"SVP {summary['svp次数']} 次")
        lines.append("、".join(honors))

    if summary.get("走势文本"):
        lines.append(f"最近 {min(summary['总场次'], 10)} 场：{summary['走势文本']}")

    # 最长连胜与当前连胜一样时就别重复报一遍，只在这种「以前也连胜过」的
    # 情况下才有单独说的价值。
    current_streak = max(summary["当前连胜"], summary["当前连败"])
    if summary.get("最长连胜", 0) >= 3 and summary["最长连胜"] > current_streak:
        lines.append(f"最长连胜 {summary['最长连胜']} 场")

    if summary["当前连胜"] >= 2:
        lines.append(f"当前连胜 {summary['当前连胜']} 场")
    elif summary["当前连败"] >= 2:
        lines.append(f"当前连败 {summary['当前连败']} 场")

    medals = summary.get("奖牌") or {}
    if medals:
        parts = [
            f"{tier} {medals[tier]} 次" for tier in ("金牌", "银牌", "铜牌") if medals.get(tier)
        ]
        positions = summary.get("奖牌位置") or []
        if positions:
            parts.append(f"多在{positions[0][0]}位")
        if parts:
            lines.append("奖牌：" + "、".join(parts))

    highlights = [
        f"{name} {count} 次" for name, count in (summary.get("高光") or {}).items() if count
    ]
    if highlights:
        lines.append("高光：" + "、".join(highlights))

    comments = [f"{name} {count} 场" for name, count in (summary.get("局内评价") or [])[:4]]
    if comments:
        lines.append("局内评价：" + "、".join(comments))

    return "\n".join(lines)


def contrast_points(
    name_a: str, stats_a: dict[str, Any], name_b: str, stats_b: dict[str, Any]
) -> list[dict[str, str]]:
    """逐项比出高低。

    返回 `[{"项": ..., "甲": ..., "乙": ..., "优": "甲" | "乙" | "持平"}]`。

    对比**由代码算死，不交给模型**：让模型自己比，它最省事的答案就是「各有千秋」
    这类端水话——实测 PK 出来就是 83 对 87 这种看不出输赢的分数。每项都算清
    谁占优、双方数字多少，模型的活只剩解说，端水就没地方藏。
    """
    points: list[dict[str, str]] = []

    # 有一方没场次就不比。空统计里各项都是 0，逐项比下来会得到一串「持平」，
    # 看着像「两人打得一样好」，其实是「没数据」。
    if not stats_a.get("总场次") or not stats_b.get("总场次"):
        return points

    def add_point(
        title: str,
        value_a: float | None,
        value_b: float | None,
        *,
        lower_is_better: bool = False,
        unit: str = "",
        digits: int = 1,
    ) -> None:
        if value_a is None or value_b is None:
            return
        template = f"{{:.{digits}f}}"
        text_a = template.format(value_a) + unit
        text_b = template.format(value_b) + unit
        if value_a == value_b:
            winner = "持平"
        else:
            a_wins = value_a < value_b if lower_is_better else value_a > value_b
            winner = "甲" if a_wins else "乙"
        points.append({"项": title, "甲": text_a, "乙": text_b, "优": winner})

    add_point("胜率", stats_a.get("胜率"), stats_b.get("胜率"), unit="%")
    add_point("KDA", stats_a.get("KDA"), stats_b.get("KDA"))
    add_point("平均评分", stats_a.get("平均评分"), stats_b.get("平均评分"))
    add_point("MVP 次数", stats_a.get("mvp次数"), stats_b.get("mvp次数"), unit=" 次", digits=0)
    add_point("场均击杀", stats_a.get("平均击杀"), stats_b.get("平均击杀"))
    add_point("场均死亡", stats_a.get("平均死亡"), stats_b.get("平均死亡"), lower_is_better=True)
    add_point(
        "最近 10 场胜场",
        float(sum(stats_a.get("最近走势") or [])),
        float(sum(stats_b.get("最近走势") or [])),
        unit=" 胜",
        digits=0,
    )
    return points


def contrast_text(points: list[dict[str, str]], name_a: str, name_b: str) -> str:
    """把对比要点折成给模型读的文本。每一行都直接说明谁占优。"""
    lines = []
    for item in points:
        if item["优"] == "持平":
            lines.append(f"{item['项']}：持平（{name_a} {item['甲']} / {name_b} {item['乙']}）")
        else:
            winner_name = name_a if item["优"] == "甲" else name_b
            lines.append(
                f"{item['项']}：{winner_name}占优（{name_a} {item['甲']} / {name_b} {item['乙']}）"
            )
    return "\n".join(lines)


def advantage_count(points: list[dict[str, str]], name_a: str, name_b: str) -> str:
    """「asd 5 项、老王 2 项」这样的汇总，写进提示里当参考。

    刻意**不**把它写成「占优多的一方必须赢」：项数是机械数出来的，而实际谁更强
    要看是哪几项——输赢判断留给模型，这里只提供事实。
    """
    count_a = sum(1 for item in points if item["优"] == "甲")
    count_b = sum(1 for item in points if item["优"] == "乙")
    return f"{name_a} {count_a} 项、{name_b} {count_b} 项"


def draw_outcome(summary: dict[str, Any], rng: Any = None) -> str:
    """按真实胜率抽这一局的胜负，返回「胜利」或「失败」。

    胜负不交给模型定：模型没有随机性，连开十局会给十次「超神带飞」，而一个
    45% 胜率的号不该这样。按他自己的胜率抽，既对得上水平又有变化。

    没有场次时按五成算；概率收到 0.1~0.9，免得出现「必赢」或「必输」。
    """
    rng_impl = rng or random
    win_rate = float(summary.get("胜率") or 0) if summary.get("总场次") else 50.0
    probability = min(max(win_rate / 100, 0.1), 0.9)
    return "胜利" if rng_impl.random() < probability else "失败"
