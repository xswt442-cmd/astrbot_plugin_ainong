"""指令落空时的兜底。

`/爱农 <任意内容>` 时，如果没有子命令匹配上，`CommandGroupFilter.filter`
会返回 False，指令被跳过，**消息原样进模型**。于是模型把它当成一句提问，
自己编答案——爱完美实测过：用户发一个 Steam 主页链接，模型回「打不开Steam，
你发链接干嘛」，还自称「我又没权限爬Steam」，它并不在查数据，它在编。

用户没打错指令，是这条指令没接住。所以组里要挂一个兜底过滤器：匹配了组名
但没匹配任何子命令时，自己回一句提示，不让消息落到模型手上。

这些测试不 import `main.py`（它顶层 import astrbot，本地跑不了），只测本模块
里的纯函数。
"""

from __future__ import annotations

import pytest

from ainong.fallback import (
    SUBCOMMANDS,
    is_command_miss,
    leftover_arg,
    miss_hint,
    starts_with_group,
)


class TestLeftoverArg:
    def test_extracts_arg_after_group(self):
        assert leftover_arg("/爱农 老王", "爱农") == "老王"

    def test_leading_slash_and_spaces(self):
        assert leftover_arg("/爱农    老王", "爱农") == "老王"

    def test_bare_group_is_bare(self):
        assert leftover_arg("/爱农", "爱农") == ""

    def test_accepts_missing_slash(self):
        """有些平台的消息不会带 `/`。"""
        assert leftover_arg("爱农 战绩", "爱农") == "战绩"

    def test_uses_first_group_occurrence(self):
        assert leftover_arg("/爱农 /爱农 战绩", "爱农") == "/爱农 战绩"


class TestSubcommands:
    def test_knows_every_subcommand(self):
        for name in ("战绩", "锐评", "开一局", "PK", "昵称", "角色", "解绑", "状态", "帮助"):
            assert name in SUBCOMMANDS

    def test_knows_both_bind_commands(self):
        """绑定拆成微信与 QQ 两条，两条都得认。"""
        assert "绑定微信" in SUBCOMMANDS
        assert "绑定QQ" in SUBCOMMANDS

    def test_knows_aliases(self):
        """别名也要认，否则用户打 `/爱农 绑定` 或 `/爱农 开一局排位` 照样落空。"""
        for alias in ("绑定", "绑定qq", "开一局排位", "pk", "对战", "help", "菜单", "status"):
            assert alias in SUBCOMMANDS

    def test_case_insensitive(self):
        assert "PK" in SUBCOMMANDS
        assert "pk" in SUBCOMMANDS


class TestMissHint:
    def test_no_arg_points_to_help(self):
        """只留一句出口，不再复述一份迷你菜单。"""
        hint = miss_hint("")

        assert "/爱农 帮助" in hint

    def test_echoes_arg_back(self):
        """用户不用重新打字。"""
        assert "老王" in miss_hint("老王")

    def test_too_long_is_truncated(self):
        hint = miss_hint("王" * 200)

        assert len(hint) <= 80

    def test_short_is_kept(self):
        """落空说明要短，太长就成了第二份帮助文本。"""
        assert len(miss_hint("老王")) <= 120

    def test_empty_arg_no_raise(self):
        assert miss_hint("").strip()


class TestScope:
    @pytest.mark.parametrize(
        ("message", "expect_miss"),
        [
            ("/爱农 战绩", False),
            ("/爱农 锐评", False),
            ("/爱农 开一局", False),
            ("/爱农 开一局排位", False),
            ("/爱农 PK 老王", False),
            ("/爱农 pk 老王", False),
            ("/爱农 昵称 老王", False),
            ("/爱农 角色", False),
            ("/爱农 绑定微信", False),
            ("/爱农 绑定", False),
            ("/爱农 绑定QQ", False),
            ("/爱农 绑定qq", False),
            ("/爱农 帮助", False),
            ("/爱农 help", False),
            # 这些才是真的落空
            ("/爱农 老王", True),
            ("/爱农 我的战绩怎么样", True),
        ],
    )
    def test_only_real_miss_counts(self, message, expect_miss):
        """正常子命令与别名都走各自指令，别被兜底吃掉。

        顺带验「该拦」本身——只断言前半段的话，把后半段改成永远 False
        测试也不红，等于没钉。
        """
        assert is_command_miss(message, "爱农") is expect_miss

    def test_without_slash_still_counts(self):
        """有些平台的消息不带 `/`，只按带斜杠的形式判会漏掉。"""
        arg = leftover_arg("爱农 老王", "爱农")

        assert arg == "老王"
        assert not any(arg.startswith(name) for name in SUBCOMMANDS)

    def test_other_plugin_not_ours(self):
        """`/爱瓦 绑定` 是另一个插件的，不能被这里抢走。

        注意：这个 filter **会**被调用。`CommandGroupFilter.filter` 的执行
        顺序是先跑 `custom_filter_ok()`、之后才检查组名是否匹配，所以挂在
        指令组上的过滤器对每一条消息都执行。原实现里 `取落空参数` 对非本组
        消息「原样返回」，于是别人的指令被判定成「爱农的子命令落空」，
        `stop_event()` 把整条掐死——爱瓦因此从能用变成完全没反应。
        所以非本组消息必须返回**空串**，让调用方一眼看出不归自己管。
        """
        assert leftover_arg("/爱瓦 绑定", "爱农") == ""
        assert not is_command_miss("/爱瓦 绑定", "爱农")
        assert not is_command_miss("爱完美 PK 老王", "爱农")

    @pytest.mark.parametrize(
        "message",
        ["在吗", "", "今天天气不错", "爱瓦 绑定", "爱完美 战绩", "/help"],
    )
    def test_foreign_message_passes(self, message):
        assert not is_command_miss(message, "爱农"), f"{message!r} 被误判成爱农的落空"

    @pytest.mark.parametrize(
        "message",
        ["/爱农 绑定微信", "爱农 绑定", "/爱农 战绩", "爱农 PK 老王", "/爱农 help"],
    )
    def test_valid_command_passes(self, message):
        assert not is_command_miss(message, "爱农"), f"{message!r} 是正常指令，不该判成落空"

    def test_starts_with_group(self):
        assert starts_with_group("爱农 绑定", "爱农")
        assert starts_with_group("/爱农 绑定", "爱农")
        assert not starts_with_group("爱瓦 绑定", "爱农")
        assert not starts_with_group("在吗", "爱农")
        assert not starts_with_group("", "爱农")
