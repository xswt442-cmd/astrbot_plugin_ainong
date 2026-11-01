"""metadata.yaml 里市场可见的字段。

这些字段错了不会让安装失败，只会在插件详情页上显示成 `[MISSING: ...]` 或
落到默认分类里，而那要等市场索引刷新才看得到，本地和 CI 里都没有任何提示。
所以在这里校验。

分类的合法取值来自市场自己那套（ AstrBot Cloud 的分类枚举），从已上架的
两千多个插件反推出来的。九个中文分类：其他、工具、娱乐、三方集成、生活、
长期记忆、知识库库、AI 增强、语音。
"""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
METADATA_PATH = REPO_ROOT / "metadata.yaml"

# 市场自己用的分类枚举。填错的话市场不报错，只是归到「其他」或者显示
# [MISSING]，所以必须在这里拦。
valid_categories = {
    "其他",
    "工具",
    "娱乐",
    "三方集成",
    "生活",
    "长期记忆",
    "知识库",
    "AI 增强",
    "语音",
}


def _metadata() -> dict:
    with METADATA_PATH.open(encoding="utf-8") as file:
        return yaml.safe_load(file)


def test_metadata_parses():
    """YAML 写坏了这里就会炸，比等市场解析失败早。"""
    data = _metadata()
    assert isinstance(data, dict), "metadata.yaml 解析结果不是字典"
    assert data, "metadata.yaml 是空的"


def test_category_filled_and_valid():
    """不填会被默认成「其他」，详情页显示成 [MISSING: ...其他]。"""
    category = _metadata().get("category")
    assert category, "metadata.yaml 缺 category，市场会归到「其他」并在详情页显示 [MISSING]"
    assert category in valid_categories, (
        f"category={category!r} 不在市场分类里。可选：{sorted(valid_categories)}"
    )


def test_tags_are_list():
    """tags 要写成 YAML 列表。写成逗号分隔的字符串，市场不会拆。"""
    tags = _metadata().get("tags")
    assert tags, "metadata.yaml 缺 tags，市场搜索里不好找"
    assert isinstance(tags, list), f"tags 要是列表，现在是 {type(tags).__name__}"
    assert all(isinstance(t, str) and t.strip() for t in tags), f"标签得都是非空字符串：{tags}"


def test_tags_include_game():
    """游戏类插件的惯例是打「游戏」标签，搜索按标签过滤。"""
    assert "游戏" in (_metadata().get("tags") or []), "tags 里应有「游戏」"


def test_description_fields_complete():
    """界面上会显示这些，缺一个就少一块信息。"""
    data = _metadata()
    for field in ("name", "display_name", "short_desc", "desc", "version", "author", "repo"):
        assert data.get(field), f"metadata.yaml 缺 {field}"


def test_description_length_sane():
    """short_desc 显示在紧凑位置，塞太长会溢出或被截。"""
    short = _metadata().get("short_desc", "")
    assert len(short) <= 40, f"short_desc {len(short)} 字，太长了，建议控制在 40 字内"


# 取自 AstrBot 的 ADAPTER_NAME_2_TYPE（astrbot/core/star/filter/
# platform_adapter_type.py）。平台名拼错不会报错，只是标记不生效。
valid_platforms = {
    "aiocqhttp",
    "qq_official",
    "qq_official_webhook",
    "telegram",
    "wecom",
    "wecom_ai_bot",
    "lark",
    "dingtalk",
    "discord",
    "slack",
    "kook",
    "vocechat",
    "weixin_official_account",
    "satori",
    "misskey",
    "line",
    "matrix",
    "weixin_oc",
    "mattermost",
    "webchat",
}


def test_platform_name_valid():
    """拼错只是标记不生效，不会在任何地方报错，所以在这里拦。"""
    platform = _metadata().get("support_platforms")
    assert platform, "metadata.yaml 缺 support_platforms"
    assert isinstance(platform, list), (
        f"support_platforms 要是列表，现在是 {type(platform).__name__}"
    )
    invalid = [p for p in platform if p not in valid_platforms]
    assert not invalid, (
        f"这些平台名不在 AstrBot 的枚举里：{invalid}。可选：{sorted(valid_platforms)}"
    )


def test_declares_qq_official():
    """主要在 QQ 官方 bot 上用，漏了它市场页面上的平台标记就是错的。"""
    assert "qq_official" in (_metadata().get("support_platforms") or [])
