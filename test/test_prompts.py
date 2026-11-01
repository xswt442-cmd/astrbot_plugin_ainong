"""提示词的措辞。

这些不是「文案好不好」的审美测试，而是**格式与反端水约束**：

- 称号那一行要以「你最近是个」开头，四段小标题不能并成一段；
- PK 必须给出胜者、必须要求分差、必须列出不许说的端水词。

模型很爱把这些约束自由发挥掉（实测 PK 出过 83 对 87 这种看不出输赢的分），
改了提示就靠这几条兜住。
"""

from __future__ import annotations

from ainong.prompts import (
    FLUFF_WORDS,
    SIMULATION_NOTICE,
    TITLE_PREFIX,
    match_prompt,
    pk_prompt,
    review_prompt,
)

data = "段位 至尊星耀V 3星 ｜ 近40场 27胜13负 ｜ 胜率 67.5%"

_contrast = "胜率：asd占优（asd 67.5% / 老王 52.1%）\nKDA：asd占优（asd 3.0 / 老王 2.1）"
_advantage = "asd 2 项、老王 0 项"


class TestReviewPrompt:
    prompt = review_prompt(data)

    def test_includes_data(self):
        assert data in self.prompt

    def test_title_has_fixed_prefix(self):
        assert TITLE_PREFIX in self.prompt, "称号必须固定以「你最近是个」开头"
        assert TITLE_PREFIX == "你最近是个"

    def test_has_four_sections(self):
        for section in ("打得好：", "问题：", "建议："):
            assert section in self.prompt, f"缺小标题 {section}"

    def test_requires_no_preamble(self):
        assert "不要前言" in self.prompt

    def test_requires_specific_numbers(self):
        assert "至少出现 3 个具体数字" in self.prompt

    def test_problem_section_grounded(self):
        assert "多注意意识" in self.prompt, "要点名不许写这种没落到数据上的空话"

    def test_bans_fluff_words(self):
        for word in FLUFF_WORDS:
            assert word in self.prompt, f"端水词「{word}」应该写进禁令里"

    def test_forbids_inventing_data(self):
        assert "只说数据支撑得住的话" in self.prompt
        assert "宁可少说一句，也不要编一句" in self.prompt

    def test_has_length_range(self):
        assert "180 到 260 字" in self.prompt


class TestPkPrompt:
    prompt = pk_prompt(
        "asd", "老王", _contrast, _advantage, data, "段位 永恒钻石I ｜ 近40场 20胜20负"
    )

    def test_contains_both_names_and_data(self):
        assert "asd" in self.prompt
        assert "老王" in self.prompt
        assert "永恒钻石I" in self.prompt

    def test_includes_computed_contrast(self):
        assert "asd 67.5%" in self.prompt, "逐项对比要原样带进提示"
        assert "KDA" in self.prompt

    def test_includes_advantage_count(self):
        assert "asd 2 项、老王 0 项" in self.prompt

    def test_forbids_overriding_contrast(self):
        assert "不要重算" in self.prompt
        assert "不要推翻对比结论" in self.prompt

    def test_scores_have_scale(self):
        """分差要跟实际差距相符。

        写「要敢于给大的分数差距」时，两个数据接近的人也会被硬拉开三十分，
        看起来像在制造对立而不是在打分。
        """
        assert "0-100 的整数" in self.prompt, "分数要有量纲"
        assert "分差要跟两人的实际差距相符" in self.prompt
        assert "敢于给大的分数差距" not in self.prompt

    def test_winner_matches_score(self):
        """分数与胜者由模型各写各的，不钉住就会出现 88 分输给 70 分。"""
        assert "胜者那一行写分数更高的那个人" in self.prompt

    def test_does_not_force_advantage_winner(self):
        """项数是机械数出来的，哪几项占优才决定强弱，判断留给模型。"""
        assert "占优项更多的一方不一定分数更高" in self.prompt
        assert "一切从实际出发" in self.prompt
        assert "必须分数更高" not in self.prompt, "别把项数变成硬结论"

    def test_requires_winner(self):
        assert "胜者：" in self.prompt

    def test_requires_numbers_per_item(self):
        assert "逐项：" in self.prompt

    def test_roast_targets_loser(self):
        """两边都重点攻击等于没有倾向，反而像端水。"""
        assert "主要攻击输的一方最难看的那一项" in self.prompt
        assert "赢的一方顺带攻击一下" in self.prompt
        assert "不要两边都重点攻击" in self.prompt

    def test_forbids_inventing_data(self):
        assert "只说数据支撑得住的话" in self.prompt
        assert "宁可少说一句，也不要编一句" in self.prompt

    def test_bans_fluff_words(self):
        for word in FLUFF_WORDS:
            assert word in self.prompt, f"端水词「{word}」应该写进禁令里"

    def test_forbids_praising_both(self):
        assert "不要两边都给好评" in self.prompt

    def test_roast_has_min_length(self):
        assert "至少 90 字" in self.prompt

    def test_data_labeled_per_player(self):
        assert "【asd】" in self.prompt
        assert "【老王】" in self.prompt


class TestMatchPrompt:
    prompt = match_prompt(data, "失败")

    def test_includes_data(self):
        assert data in self.prompt

    def test_has_six_labels(self):
        for section in ("选人：", "经过：", "亮点：", "问题：", "复盘：", "结算："):
            assert section in self.prompt, f"缺结构 {section}"

    def test_marks_as_simulation(self):
        """用户看到一串 K/D/A 看不出真假，第一行那句话是唯一的提示。"""
        assert self.prompt.count(SIMULATION_NOTICE) >= 2, "推演声明要在骨架与硬要求里各出现一次"
        assert f"第一行必须是「{SIMULATION_NOTICE}」" in self.prompt
        assert "不要复述数据原文" in self.prompt

    def test_outcome_written_and_locked(self):
        assert "胜负已经定了：失败" in self.prompt
        assert "必须原样写「失败」" in self.prompt

    def test_win_case_included(self):
        assert "胜负已经定了：胜利" in match_prompt(data, "胜利")

    def test_agent_from_common_heroes(self):
        assert "常用英雄" in self.prompt

    def test_forbids_inventing_data(self):
        assert "只说数据支撑得住的话" in self.prompt

    def test_has_max_length(self):
        assert "240 字" in self.prompt
