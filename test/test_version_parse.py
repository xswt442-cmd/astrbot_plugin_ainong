"""版本号解析逻辑。

`release` 工作流要在 runner 上核对三处版本号。这套逻辑已经因为「本地写法
与实际文件格式不符」失败过一次：

    pkgver=$(grep '^version:' pyproject.toml | awk '{print $2}')

`:` 是 YAML 的写法，`pyproject.toml` 是 TOML、用 `=`，所以匹配不到；又
因为工作流里开了 `pipefail`，grep 一失败整步直接退出，日志里只剩
`Process completed with exit code 1`，看不出是哪错了。

这里用 Python 复刻同一套解析，本机就能验证，不依赖 runner。工作流里那几行
shell 保持与此处一致，`test_工作流与本文件一致` 会盯住。
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# YAML：version: v0.1.4
_metadata = re.compile(r"^version:\s*(v[0-9][0-9.]*)\s*$", re.MULTILINE)
# TOML：version = "0.1.4"，等号两侧空格可有可无
_packaged = re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)
# 更新日志：## [0.1.4] - 2026-10-12
_section = re.compile(r"^## \[([0-9][^\]]*)\] - ", re.MULTILINE)


class version_mismatch(Exception):
    """版本号对不上。消息要能直接指出是哪个文件、两边各是什么。"""


def read_metadata_version() -> str:
    """读 metadata.yaml 的 version，带 v 前缀。"""
    text = (REPO_ROOT / "metadata.yaml").read_text(encoding="utf-8")
    matched = _metadata.search(text)
    if not matched:
        raise version_mismatch("metadata.yaml 里读不到 version 字段")
    return matched.group(1)


def read_packaged_version() -> str:
    """读 pyproject.toml 的 version，不带 v。

    用 `=` 匹配而不是 `:`：TOML 不是 YAML。写成 `:` 会静默匹配不到，
    在开了 pipefail 的 shell 里表现为整步无输出地失败。
    """
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    matched = _packaged.search(text)
    if not matched:
        raise version_mismatch(
            "pyproject.toml 里读不到 version 字段。"
            '注意它是 TOML，字段写成 version = "0.1.4"，等号不是冒号'
        )
    return matched.group(1)


def read_changelog_section() -> list[str]:
    return _section.findall((REPO_ROOT / "docs" / "CHANGELOG.md").read_text(encoding="utf-8"))


def validate_consistent(expected: str) -> str:
    """核对三处版本号，全对才返回不带 v 的版本号。"""
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", expected):
        raise version_mismatch(f"版本号格式不对：{expected}。要像 v0.1.4 这样，带 v 前缀")

    metadata = read_metadata_version()
    if metadata != expected:
        raise version_mismatch(f"metadata.yaml 是 {metadata}，要 {expected}")

    bare = expected.removeprefix("v")
    if bare not in read_changelog_section():
        raise version_mismatch(
            f"docs/CHANGELOG.md 里没有 [{bare}] 的小节，要写成 ## [{bare}] - YYYY-MM-DD"
        )

    packaged = read_packaged_version()
    if packaged != bare:
        raise version_mismatch(f"pyproject.toml 是 {packaged}，要 {bare}（两处都不带 v）")

    return bare


def test_three_versions_agree():
    expected = read_metadata_version()
    assert validate_consistent(expected) == expected.removeprefix("v")


def test_metadata_has_v_prefix():
    """市场按带 v 的形式认这个字段；PEP 440 不允许 v，所以只有这一处有。"""
    assert read_metadata_version().startswith("v")


def test_changelog_versions_unique():
    """同一个版本出现两次，说明改版时复制小节忘了删旧的。"""
    section = read_changelog_section()
    duplicate = {v for v in section if section.count(v) > 1}
    assert not duplicate, f"CHANGELOG 里这些版本有小节重复：{sorted(duplicate)}"


def test_changelog_versions_monotonic():
    """倒序排列的更新日志里，新版本必须在最前。"""
    section = read_changelog_section()

    def _key(v: str) -> tuple:
        return tuple(int(x) for x in re.findall(r"[0-9]+", v))

    key = [_key(v) for v in section]
    assert key == sorted(key, reverse=True), f"更新日志的版本顺序不对：{section}"


def test_workflow_reads_pyproject_with_equals():
    """工作流里那行 grep 必须匹配 TOML 的写法。

    这是实际踩过的坑：`^version:` 匹配不到 TOML，pipefail 让整步无声失败。
    """
    workflow = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "version[[:space:]]*=" in workflow, (
        "工作流读 pyproject.toml 的版本号要用 = （TOML），用 : 匹配不到"
    )
    assert re.search(r"grep\s+'\^version:'", workflow) is None, (
        "工作流里不该再出现 ^version: 去读 pyproject.toml，那是 YAML 写法"
    )


def test_git_identity_configured():
    """checkout 只配认证凭据，不配 user.name 与 user.email。

    打标签要生成 tagger，是写操作，缺身份直接报 "Committer identity unknown"
    退出 128。已实际踩过一次。
    """
    workflow = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "git config user.name" in workflow, "打标签前必须配 user.name"
    assert "git config user.email" in workflow, "打标签前必须配 user.email"
    # 顺序：配置必须在 tag 命令之前
    assert workflow.index("git config user.name") < workflow.index("git tag -a")


def test_bad_format_raises():
    for bad in ("0.1.4", "v0.1", "vx.y.z", "", "v1.2.3-rc1"):
        try:
            validate_consistent(bad)
        except version_mismatch:
            continue
        raise AssertionError(f"{bad!r} 应该被判为格式不对")


def test_error_names_the_file():
    """只说"不一致"没用，日志里得知道去改哪。"""
    try:
        validate_consistent("v9.9.9")
    except version_mismatch as e:
        text = str(e)
        assert "metadata.yaml" in text, text
        assert "v9.9.9" in text, text
    else:
        raise AssertionError("版本对不上时应该抛异常")
