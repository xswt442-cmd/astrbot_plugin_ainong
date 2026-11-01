"""凭据存储的测试。

凭据属于营地账号，不属于 Bot 用户也不属于游戏角色，所以按 Bot 用户
分文件存：一个用户一个文件，里面记他绑定的营地账号和当前选中的角色。

解绑要真的删掉文件：凭据等同账号凭证，留着没有用途还多一份泄露面。
"""

import json
from pathlib import Path

import pytest

from ainong.storage import CredentialStore, clean_nickname

_CAMP = {
    "营地ID": "1234567890",
    "令牌": "t" * 104,
    "对称密钥": "k" * 16,
}


@pytest.fixture
def store(tmp_path: Path) -> CredentialStore:
    return CredentialStore(tmp_path)


class TestStorage:
    def test_read_back_after_write(self, store):
        store.write("用户A", _CAMP)
        assert store.read("用户A")["营地ID"] == "1234567890"

    def test_unbound_reads_none(self, store):
        assert store.read("用户B") is None

    def test_files_split_by_user(self, store):
        store.write("用户A", _CAMP)
        store.write("用户B", {**_CAMP, "营地ID": "999"})
        assert store.read("用户A")["营地ID"] == "1234567890"
        assert store.read("用户B")["营地ID"] == "999"

    def test_write_creates_dir(self, tmp_path: Path):
        target = tmp_path / "深层" / "目录"
        store = CredentialStore(target)
        store.write("用户A", _CAMP)
        assert store.read("用户A") is not None

    def test_overwrites_same_user(self, store):
        store.write("用户A", _CAMP)
        store.write("用户A", {**_CAMP, "营地ID": "888"})
        assert store.read("用户A")["营地ID"] == "888"

    def test_filename_has_no_raw_user_id(self, store):
        # QQ 号可能带特殊字符，不能直接当文件名
        store.write("12/34:56@qq.com", _CAMP)
        assert store.read("12/34:56@qq.com") is not None
        for file in store.data_dir.iterdir():
            assert "/" not in file.name


class TestRoleSelection:
    def test_no_role_selected_by_default(self, store):
        store.write("用户A", _CAMP)
        assert store.current_role("用户A") == ""

    def test_can_select_role(self, store):
        store.write("用户A", _CAMP)
        store.select_role("用户A", "432879689")
        assert store.current_role("用户A") == "432879689"

    def test_role_saved_with_binding(self, store):
        store.write("用户A", _CAMP)
        store.select_role("用户A", "432879689")
        assert store.read("用户A")["角色ID"] == "432879689"

    def test_select_role_unbound_noop(self, store):
        store.select_role("用户B", "123")
        assert store.current_role("用户B") == ""


class TestUnbind:
    def test_read_after_delete_is_none(self, store):
        store.write("用户A", _CAMP)
        assert store.delete("用户A") is not None
        assert store.read("用户A") is None

    def test_delete_returns_record(self, store):
        store.write("用户A", _CAMP)
        assert store.delete("用户A")["营地ID"] == "1234567890"

    def test_delete_missing_returns_none(self, store):
        assert store.delete("用户C") is None

    def test_delete_keeps_others(self, store):
        store.write("用户A", _CAMP)
        store.write("用户B", _CAMP)
        store.delete("用户A")
        assert store.read("用户B") is not None


class TestCorruptFile:
    def test_non_json_counts_as_unbound(self, store):
        store.write("用户A", _CAMP)
        store.path_for("用户A").write_text("这不是 JSON", encoding="utf-8")
        assert store.read("用户A") is None

    def test_missing_field_counts_as_unbound(self, store):
        store.write("用户A", _CAMP)
        store.path_for("用户A").write_text(json.dumps({"别的": 1}), encoding="utf-8")
        assert store.read("用户A") is None


class TestFilePermissions:
    def test_credential_file_permissions(self, store):
        import os

        store.write("用户A", _CAMP)
        if os.name == "posix":
            pattern = store.path_for("用户A").stat().st_mode & 0o777
            assert pattern == 0o600


class TestFindByNickname:
    """PK 用这条路，因为 QQ 官方平台拿不到被 @ 的人的标识。

    适配器只把「@机器人」转成组件，@别人在事件里连痕迹都没有（实测组件是
    `['qq_official', None]`、正文是 `'爱农 PK'`）。所以群里 PK 只能按名字点人。
    """

    def test_write_stores_user_id(self, store):
        """文件名是标识的哈希，反推不回去，所以要显式存一份。"""
        store.write("用户A", _CAMP)
        assert store.read("用户A")["用户"] == "用户A"

    def test_lists_all_bindings(self, store):
        store.write("用户A", _CAMP)
        store.write("用户B", {**_CAMP, "营地ID": "999"})
        assert len(store.iter_all()) == 2

    def test_empty_dir_returns_empty(self, store):
        assert store.iter_all() == []

    def test_corrupt_file_skipped(self, store):
        store.write("用户A", _CAMP)
        (store.data_dir / "坏文件.json").write_text("不是 JSON", encoding="utf-8")
        assert len(store.iter_all()) == 1

    def test_exact_nickname_match(self, store):
        store.write("用户A", {**_CAMP, "昵称": "蕾蜜"})
        matched = store.find_by_nickname("蕾蜜")
        assert len(matched) == 1
        assert matched[0]["用户"] == "用户A"

    def test_case_insensitive(self, store):
        store.write("用户A", {**_CAMP, "昵称": "ZnNe"})
        assert len(store.find_by_nickname("znne")) == 1

    def test_exact_before_substring(self, store):
        store.write("用户A", {**_CAMP, "昵称": "蕾"})
        store.write("用户B", {**_CAMP, "营地ID": "999", "昵称": "蕾蜜"})
        matched = store.find_by_nickname("蕾")
        assert [record["用户"] for record in matched] == ["用户A"]

    def test_substring_when_no_exact(self, store):
        store.write("用户A", {**_CAMP, "昵称": "蕾蜜酱"})
        matched = store.find_by_nickname("蕾蜜")
        assert [record["用户"] for record in matched] == ["用户A"]

    def test_returns_multiple(self, store):
        # 没有精确命中时才走子串，这里两个都只是包含「小明」。
        store.write("用户A", {**_CAMP, "昵称": "小明A"})
        store.write("用户B", {**_CAMP, "营地ID": "999", "昵称": "小明B"})
        assert len(store.find_by_nickname("小明")) == 2

    def test_exact_match_stops_substring(self, store):
        store.write("用户A", {**_CAMP, "昵称": "小明"})
        store.write("用户B", {**_CAMP, "营地ID": "999", "昵称": "小明明"})
        assert [record["用户"] for record in store.find_by_nickname("小明")] == ["用户A"]

    def test_missing_returns_empty(self, store):
        store.write("用户A", {**_CAMP, "昵称": "蕾蜜"})
        assert store.find_by_nickname("张三") == []

    def test_empty_nickname_returns_empty(self, store):
        store.write("用户A", {**_CAMP, "昵称": "蕾蜜"})
        assert store.find_by_nickname("") == []
        assert store.find_by_nickname("   ") == []

    def test_old_record_without_nickname(self, store):
        store.write("用户A", _CAMP)
        assert store.find_by_nickname("蕾蜜") == []


class TestCleanNickname:
    """昵称会拼进 PK 提示词：换行能伪造指令，零宽字符能让两个名字看着一样。"""

    def test_strips_newline_and_tab(self):
        assert clean_nickname("老\n王\t") == "老王"

    def test_strips_zero_width(self):
        assert clean_nickname("老\u200b王") == "老王"

    def test_trims_whitespace(self):
        assert clean_nickname("  老王  ") == "老王"

    def test_empty_value_no_raise(self):
        assert clean_nickname("") == ""
        assert clean_nickname(None) == ""
