"""PK 目标解析。

这块的坑全在「从哪拿到对手标识」上：群里 @ 一个人，多数平台给的是消息组件，
而 QQ 官方平台的适配器只把「@机器人」转成组件，@别人会原样留在正文里
（见 qqofficial_platform_adapter 的消息组装）。两条路都得走通。
"""

from __future__ import annotations

from ainong.pk import find_opponent

group_a = "6D3ECFCFEE847D22127AFEB5D8ABA171"
group_b = "2A8FDBA44C38D5B4863B0F49D76E744E"


class FakeAt:
    def __init__(self, qq) -> None:
        self.qq = qq


class FakePlain:
    """正文组件没有 qq 属性，不该被误当成提及。"""

    text = "PK"


class TestFindInComponents:
    def test_reads_qq_from_at(self):
        assert find_opponent([FakeAt(group_a)], "") == group_a

    def test_accepts_numeric_qq(self):
        assert find_opponent([FakeAt(123456789)], "") == "123456789"

    def test_component_without_qq_skipped(self):
        assert find_opponent([FakePlain(), FakeAt(group_a)], "") == group_a

    def test_component_wins_over_text(self):
        assert find_opponent([FakeAt(group_a)], f"<@!{group_b}>") == group_a


class TestFindInText:
    def test_extracts_qq_official_mention(self):
        """@别人在 QQ 官方平台就是一段纯文本，只能从这儿抠。"""
        assert find_opponent([], f"PK <@!{group_a}>") == group_a

    def test_accepts_without_bang(self):
        assert find_opponent([], f"PK <@{group_a}>") == group_a

    def test_too_short_mention_ignored(self):
        assert find_opponent([], "PK <@1>") is None

    def test_text_is_identifier(self):
        assert find_opponent([], f" {group_a} ") == group_a

    def test_chinese_nickname_not_taken(self):
        assert find_opponent([], "PK 小明") is None

    def test_empty_text_returns_none(self):
        assert find_opponent([], "") is None
        assert find_opponent([], None) is None


class TestExcluded:
    def test_excludes_bot(self):
        """群里 @机器人 也会生成 At 组件，不排掉就会拿机器人当 PK 对象。"""
        bot_id = "BOTIDENTITY1234567890AAAA"
        opponent = find_opponent([FakeAt(bot_id)], f"<@!{bot_id}> PK <@!{group_a}>", bot_id=bot_id)
        assert opponent == group_a

    def test_excludes_sender(self):
        assert find_opponent([], f"<@!{group_a}>", me=group_a) is None

    def test_excludes_qq_official_placeholder(self):
        assert find_opponent([FakeAt("qq_official")], "") is None
        assert find_opponent([FakeAt("all")], "") is None
        assert find_opponent([FakeAt("unknown_selfid")], "") is None

    def test_finds_next_after_exclusion(self):
        assert find_opponent([FakeAt("qq_official"), FakeAt(group_a)], "") == group_a
