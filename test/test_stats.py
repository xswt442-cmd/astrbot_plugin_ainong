"""战绩统计的测试。

统计要回答的问题很具体：这个玩家在打什么模式、什么位置、常用哪些英雄、
近期的表现如何。字段语义来自真实接口响应，不按字段名推测。
"""

import pytest

from ainong.stats import (
    advantage_count,
    contrast_points,
    contrast_text,
    draw_outcome,
    map_hero_names,
    summarize,
    summary_text,
)


def _match(
    *,
    win: bool = True,
    mode: str = "排位赛",
    hero: str = "镜",
    kills: int = 3,
    deaths: int = 2,
    assists: int = 5,
    MVP: int = 0,
    grade: float = 6.5,
    duration_seconds: int = 900,
) -> dict:
    return {
        "gameresult": 1 if win else 2,
        "mapName": mode,
        "heroName": hero,
        "killcnt": kills,
        "deadcnt": deaths,
        "assistcnt": assists,
        "mvpcnt": MVP,
        "gradeGame": grade,
        "usedTime": duration_seconds,
    }


class TestMapHeroNames:
    table = {105: "廉颇", 168: "牛魔"}

    def test_lookup_name_by_id(self):
        assert map_hero_names([{"heroId": 105}], self.table)[0]["heroName"] == "廉颇"

    def test_maps_many_matches_at_once(self):
        result = map_hero_names([{"heroId": 105}, {"heroId": 105}], self.table)
        assert all(match["heroName"] == "廉颇" for match in result)

    def test_keeps_existing_fields(self):
        match = map_hero_names([{"heroId": 105, "killcnt": 3}], self.table)[0]
        assert match["killcnt"] == 3

    def test_no_name_field_when_unknown(self):
        assert "heroName" not in map_hero_names([{"heroId": 999}], self.table)[0]

    def test_existing_name_kept(self):
        assert map_hero_names([{"heroName": "自定义"}], self.table)[0]["heroName"] == "自定义"

    def test_source_list_not_mutated(self):
        matches = [{"heroId": 105}]
        map_hero_names(matches, self.table)
        assert "heroName" not in matches[0]

    def test_empty_table_returns_unchanged(self):
        assert map_hero_names([{"heroId": 105}], {}) == [{"heroId": 105}]

    def test_empty_list_returns(self):
        assert map_hero_names([], self.table) == []


class TestFetchHeroTable:
    def test_lookup_by_id_after_fetch(self):
        import asyncio

        from ainong.stats import fetch_hero_table

        table = asyncio.run(fetch_hero_table())
        if table:  # 网络不可用时跳过实质断言，只确认不抛异常
            assert all(isinstance(v, str) for v in table.values())
            assert all(isinstance(k, int) for k in table)

    def test_second_call_uses_cache(self):
        import asyncio

        from ainong.stats import fetch_hero_table

        asyncio.run(fetch_hero_table())
        assert asyncio.run(fetch_hero_table()) is asyncio.run(fetch_hero_table())


class TestSummarize:
    def test_empty_list_no_crash(self):
        result = summarize([])
        assert result["总场次"] == 0
        assert result["胜场"] == 0
        assert result["胜率"] == 0.0

    def test_counts_matches_and_wins(self):
        matches = [_match(win=True), _match(win=True), _match(win=False)]
        result = summarize(matches)
        assert result["总场次"] == 3
        assert result["胜场"] == 2
        assert result["负场"] == 1

    def test_win_rate_as_percent(self):
        matches = [_match(win=True)] * 7 + [_match(win=False)] * 3
        result = summarize(matches)
        assert result["胜率"] == pytest.approx(70.0)

    def test_win_rate_rounded(self):
        matches = [_match(win=True)] * 2 + [_match(win=False)]
        assert summarize(matches)["胜率"] == pytest.approx(66.7)

    def test_computes_average_kda(self):
        matches = [_match(kills=3, deaths=2, assists=5), _match(kills=7, deaths=4, assists=1)]
        result = summarize(matches)
        assert result["平均击杀"] == pytest.approx(5.0)
        assert result["平均死亡"] == pytest.approx(3.0)
        assert result["平均助攻"] == pytest.approx(3.0)

    def test_counts_mvp(self):
        result = summarize([_match(MVP=1), _match(MVP=0), _match(MVP=1)])
        assert result["mvp次数"] == 2

    def test_computes_average_grade(self):
        result = summarize([_match(grade=6.0), _match(grade=7.0)])
        assert result["平均评分"] == pytest.approx(6.5)

    def test_computes_average_minutes(self):
        result = summarize([_match(duration_seconds=600), _match(duration_seconds=1200)])
        assert result["平均时长分钟"] == pytest.approx(15.0)

    def test_modes_sorted_by_matches(self):
        matches = [_match(mode="排位赛")] * 5 + [_match(mode="巅峰赛")] * 2
        result = summarize(matches)
        assert [name for name, _ in result["模式分布"]] == ["排位赛", "巅峰赛"]
        assert result["模式分布"][0][1] == 5

    def test_common_heroes_sorted_by_matches(self):
        matches = [_match(hero="镜")] * 4 + [_match(hero="赵云")] * 2 + [_match(hero="李白")]
        result = summarize(matches)
        assert [name for name, _, _ in result["常用英雄"]] == ["镜", "赵云", "李白"]

    def test_hero_stats_include_win_rate(self):
        matches = [_match(hero="镜", win=True), _match(hero="镜", win=False)]
        result = summarize(matches)
        name, match_count, win_rate = result["常用英雄"][0]
        assert (name, match_count) == ("镜", 2)
        assert win_rate == pytest.approx(50.0)

    def test_hero_list_has_limit(self):
        matches = [_match(hero=f"英雄{i}") for i in range(20)]
        result = summarize(matches)
        assert len(result["常用英雄"]) == 5

    def test_hero_id_used_as_placeholder(self):
        match = _match()
        del match["heroName"]
        match["heroId"] = 105
        result = summarize([match])
        assert result["常用英雄"][0][0] == "105"

    def test_streaks_from_latest(self):
        # 场次按时间倒序，最新在最前
        matches = [_match(win=False)] * 2 + [_match(win=True)] * 3
        result = summarize(matches)
        assert result["当前连胜"] == 0
        assert result["当前连败"] == 2

    def test_counts_win_streak_from_latest(self):
        matches = [_match(win=True)] * 3 + [_match(win=False)] * 2
        result = summarize(matches)
        assert result["当前连胜"] == 3
        assert result["当前连败"] == 0

    def test_all_wins_means_no_losing_streak(self):
        result = summarize([_match(win=True)] * 4)
        assert result["当前连胜"] == 4
        assert result["当前连败"] == 0

    def test_zero_kill_matches_counted(self):
        result = summarize([_match(kills=0), _match(kills=0)])
        assert result["平均击杀"] == pytest.approx(0.0)


class TestSummaryText:
    def test_includes_tier_and_matches(self):
        text = summary_text(summarize([_match()]), tier_label="至尊星耀V", peak="2100")
        assert "至尊星耀V" in text
        assert "1" in text

    def test_compact_text_for_model(self):
        text = summary_text(summarize([_match()] * 4), tier_label="至尊星耀V")
        assert len(text) < 400

    def test_empty_stats_explains(self):
        text = summary_text(summarize([]), tier_label="未定级")
        assert "没有" in text or "暂无" in text

    def test_includes_common_heroes(self):
        text = summary_text(summarize([_match(hero="镜")] * 3))
        assert "镜" in text

    def test_no_stars_or_emojis(self):
        text = summary_text(summarize([_match()]))
        assert "*" not in text


class TestFinerDimensions:
    """升级后新增的统计项。

    营地接口各版本字段不一致，取不到的项**不能拿 0 充数**——0 是个合法的
    数据，「这一项没有」不是。所以下面一半的测试在盯「缺字段时不出现」。
    """

    def test_kda_with_deaths(self):
        matches = [_match(kills=3, deaths=3, assists=6), _match(kills=3, deaths=3, assists=6)]
        assert summarize(matches)["KDA"] == pytest.approx(3.0)

    def test_kda_not_infinite(self):
        """一场没死过，KDA 记作击杀+助攻，别让文本里冒出 inf。"""
        result = summarize([_match(kills=4, deaths=0, assists=3)])
        assert result["KDA"] == pytest.approx(7.0)

    def test_form_newest_first(self):
        matches = [_match(win=True), _match(win=True), _match(win=False), _match(win=True)]
        result = summarize(matches)
        assert result["最近走势"] == [True, True, False, True]
        assert result["走势文本"] == "胜胜负胜"

    def test_form_takes_ten(self):
        result = summarize([_match()] * 25)
        assert len(result["最近走势"]) == 10

    def test_longest_streak_counts_across_loss(self):
        matches = [_match(win=True)] * 2 + [_match(win=False)] + [_match(win=True)] * 5
        result = summarize(matches)
        assert result["最长连胜"] == 5
        assert result["当前连胜"] == 2

    def test_stars_from_latest_match(self):
        matches = [{**_match(), "stars": 3}, {**_match(), "stars": 1}]
        assert summarize(matches)["星数"] == pytest.approx(3.0)

    def test_peak_score_from_latest(self):
        matches = [
            {**_match(), "mapName": "巅峰赛", "newMasterMatchScore": 1652},
            {**_match(), "mapName": "巅峰赛", "newMasterMatchScore": 1600},
        ]
        assert summarize(matches)["巅峰分"] == pytest.approx(1652.0)

    def test_no_peak_without_peak_matches(self):
        """列表接口每场都带 newMasterMatchScore，没打过的号全是 1200 初始分。

        照直显示等于告诉模型「这人巅峰 1200」，而事实是他根本没打过。
        """
        matches = [{**_match(), "newMasterMatchScore": 1200, "mapName": "排位赛 五排"}]
        assert summarize(matches)["巅峰分"] is None

    def test_peak_only_with_peak_matches(self):
        matches = [
            {**_match(), "mapName": "巅峰赛", "newMasterMatchScore": 1652},
            {**_match(), "mapName": "排位赛 五排", "newMasterMatchScore": 1200},
        ]
        assert summarize(matches)["巅峰分"] == pytest.approx(1652.0)

    def test_medal_parsed_from_image_url(self):
        """奖牌图地址形如 `.../evaluateV3/silver_archer.png`，等级与职业都写在里面。"""
        matches = [
            {**_match(), "evaluateUrl": "http://x/evaluate-v2/gold_warrior_1.png"},
            {**_match(), "evaluateUrl": "http://x/evaluate-v2/silver_archer_1.png"},
            {**_match(), "evaluateUrl": "http://x/evaluate-v2/gold_warrior_1.png"},
        ]
        result = summarize(matches)
        assert result["奖牌"] == {"金牌": 2, "银牌": 1}
        assert result["奖牌位置"][0] == ("战士", 2)

    def test_no_fabricated_medals(self):
        result = summarize([_match()])
        assert result["奖牌"] == {}
        assert result["奖牌位置"] == []

    def test_counts_highlight_flags(self):
        matches = [
            {**_match(), "firstBlood": 1, "hero1TripleKillCnt": 1},
            {**_match(), "godLikeCnt": 1, "hero1UltraKillCnt": 1},
            _match(),
        ]
        assert summarize(matches)["高光"] == {"一血": 1, "超神": 1, "三杀": 1, "四杀": 1}

    def test_comments_sorted_without_empty_names(self):
        matches = [
            _match(),
            _match(),
            _match(),
            {**_match(), "desc": "实力局"},
            {**_match(), "desc": "实力局"},
        ]
        comments = summarize(matches)["局内评价"]
        assert comments[0] == ("实力局", 2)
        assert all(name for name, _ in comments), "评价为空的行不该进列表"

    def test_missing_fields_are_none(self):
        result = summarize([_match()])
        assert result["星数"] is None
        assert result["巅峰分"] is None

    def test_empty_list_has_same_keys(self):
        result = summarize([])
        for key in ("KDA", "最长连胜", "最近走势", "奖牌", "高光", "局内评价", "星数", "巅峰分"):
            assert key in result

    def test_loser_mvp_counted_as_svp(self):
        """接口里没有 svp 字段，败方 MVP 叫 losemvp（实测与 mvpUrlV2 里的 svp 图一致）。"""
        matches = [{**_match(), "losemvp": 1}, _match(), {**_match(), "losemvp": 1}]
        assert summarize(matches)["svp次数"] == 2


class TestSummaryTextNewDimensions:
    def test_includes_form(self):
        text = summary_text(summarize([_match(win=True), _match(win=False)]))
        assert "最近 2 场：胜负" in text

    def test_tier_with_stars(self):
        text = summary_text(summarize([{**_match(), "stars": 3}]), tier_label="至尊星耀V")
        assert "至尊星耀V 3星" in text

    def test_peak_score_shown(self):
        matches = [{**_match(), "mapName": "巅峰赛", "newMasterMatchScore": 1652}]
        assert "1652" in summary_text(summarize(matches))

    def test_initial_peak_score_hidden(self):
        text = summary_text(summarize([{**_match(), "newMasterMatchScore": 1200}]))
        assert "巅峰分" not in text

    def test_medals_and_highlights_separate_lines(self):
        matches = [
            {**_match(), "evaluateUrl": "http://x/gold_warrior_1.png", "firstBlood": 1},
            {**_match(), "evaluateUrl": "http://x/silver_mage_1.png", "godLikeCnt": 1},
        ]
        text = summary_text(summarize(matches))
        assert "奖牌：金牌 1 次、银牌 1 次" in text
        assert "高光：一血 1 次、超神 1 次" in text

    def test_comments_in_text(self):
        matches = [{**_match(), "desc": "实力局"}] * 3 + [{**_match(), "desc": "翻车局"}]
        text = summary_text(summarize(matches))
        assert "局内评价：实力局 3 场、翻车局 1 场" in text

    def test_missing_fields_absent_from_text(self):
        text = summary_text(summarize([_match()]))
        for wording in ("参团", "分均", "奖牌", "高光", "局内评价", "巅峰分", "星"):
            assert wording not in text, f"没有这项数据，不该出现「{wording}」"

    def test_extra_modes_merged(self):
        # 模式按场次降序，前三是 巅峰赛5 / 五排4 / 双排3，剩下的三排2 归入「其他」。
        matches = (
            [_match(mode="排位赛 五排")] * 4
            + [_match(mode="排位赛 双排")] * 3
            + [_match(mode="排位赛 三排")] * 2
            + [_match(mode="巅峰赛")] * 5
        )
        text = summary_text(summarize(matches))
        assert "其他2场" in text
        assert "三排" not in text.split("模式：")[1].split("\n")[0]

    def test_no_duplicate_longest_streak(self):
        text = summary_text(summarize([_match(win=True)] * 6))
        assert "当前连胜 6 场" in text
        assert "最长连胜" not in text

    def test_longest_streak_only_when_larger(self):
        matches = [_match(win=True)] * 2 + [_match(win=False)] * 2 + [_match(win=True)] * 5
        text = summary_text(summarize(matches))
        assert "最长连胜 5 场" in text
        assert "当前连胜 2 场" in text

    def test_mvp_has_share(self):
        text = summary_text(summarize([{**_match(MVP=1)}] * 10))
        assert "MVP 10 次（100.0%）" in text

    def test_no_mvp_share_on_small_sample(self):
        """三场里两次 MVP 不代表 66% 的 MVP 率，别误导模型。"""
        text = summary_text(summarize([{**_match(MVP=1)}, {**_match(MVP=1)}, _match()]))
        assert "MVP 2 次" in text
        assert "（" not in text.split("MVP")[1].split("\n")[0]


class TestContrast:
    """PK 的对比由代码算死，不交给模型。

    线上实测：把两份数据丢给模型让它自己比，它给的分数是 83 对 87 —— 看不出
    输赢，点评也是「各有千秋」那一路。所以对比必须在这里算清楚。
    """

    def _a(self):
        return summarize(
            [
                {
                    "gameresult": 1,
                    "heroName": "牛魔",
                    "killcnt": 2,
                    "deadcnt": 4,
                    "assistcnt": 11,
                    "gradeGame": 7.6,
                    "usedTime": 900,
                    "mvpcnt": 1,
                }
            ]
            * 10
        )

    def _b(self):
        return summarize(
            [
                {
                    "gameresult": 2,
                    "heroName": "铠",
                    "killcnt": 6,
                    "deadcnt": 2,
                    "assistcnt": 3,
                    "gradeGame": 9.0,
                    "usedTime": 900,
                    "mvpcnt": 0,
                }
            ]
            * 10
        )

    def test_each_item_names_winner(self):
        points = contrast_points("甲", self._a(), "乙", self._b())
        assert points, "应该比出若干项"
        for line in points:
            assert line["优"] in ("甲", "乙", "持平"), line
            assert line["项"] and line["甲"] and line["乙"]

    def test_higher_win_rate_wins(self):
        points = {line["项"]: line for line in contrast_points("甲", self._a(), "乙", self._b())}
        assert points["胜率"]["优"] == "甲"

    def test_fewer_deaths_wins(self):
        """场均死亡越小越好，方向和胜率相反。"""
        points = {line["项"]: line for line in contrast_points("甲", self._a(), "乙", self._b())}
        assert points["场均死亡"]["优"] == "乙"

    def test_text_names_the_winner(self):
        text = contrast_text(contrast_points("甲", self._a(), "乙", self._b()), "甲", "乙")
        assert "甲占优" in text or "乙占优" in text
        assert "胜率" in text

    def test_tie_marked(self):
        same = self._a()
        text = contrast_text(contrast_points("甲", same, "乙", same), "甲", "乙")
        assert "持平" in text

    def test_advantage_count_can_be_asymmetric(self):
        points = contrast_points("甲", self._a(), "乙", self._b())
        summary = advantage_count(points, "甲", "乙")
        assert "甲" in summary and "乙" in summary
        assert " 0 项" not in summary.split("、")[0], "这场明显该有一方占优多项"

    def test_empty_summary_no_crash(self):
        empty = summarize([])
        assert contrast_points("甲", empty, "乙", empty) == []


class TestDrawOutcome:
    """胜负按真实胜率抽，不交给模型。

    模型没有随机性：让它定结果，连开十局就是十次「超神带飞」，而一个 45%
    胜率的号不该这样。
    """

    class fixed_random:
        def __init__(self, value: float) -> None:
            self.value = value

        def random(self) -> float:
            return self.value

    def test_high_win_rate_wins_more(self):
        stats = {"总场次": 40, "胜率": 80.0}
        assert draw_outcome(stats, self.fixed_random(0.5)) == "胜利"
        assert draw_outcome(stats, self.fixed_random(0.9)) == "失败"

    def test_low_win_rate_loses_more(self):
        stats = {"总场次": 40, "胜率": 30.0}
        assert draw_outcome(stats, self.fixed_random(0.5)) == "失败"
        assert draw_outcome(stats, self.fixed_random(0.2)) == "胜利"

    def test_no_matches_is_fifty_percent(self):
        empty = {"总场次": 0, "胜率": 0.0}
        assert draw_outcome(empty, self.fixed_random(0.4)) == "胜利"
        assert draw_outcome(empty, self.fixed_random(0.6)) == "失败"

    def test_full_win_rate_not_guaranteed(self):
        """概率收到 0.9 上限——100% 胜率的号照样会输，不然没意思。"""
        assert draw_outcome({"总场次": 10, "胜率": 100.0}, self.fixed_random(0.95)) == "失败"

    def test_zero_win_rate_not_guaranteed(self):
        assert draw_outcome({"总场次": 10, "胜率": 0.0}, self.fixed_random(0.05)) == "胜利"

    def test_returns_two_values(self):
        stats = {"总场次": 5, "胜率": 50.0}
        for value in (0.0, 0.3, 0.7, 0.99):
            assert draw_outcome(stats, self.fixed_random(value)) in ("胜利", "失败")
