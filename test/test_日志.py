"""日志出口。

插件规范要求 logger **只能从 `astrbot.api` 取**，不许用内置 `logging`；而
`ainong/auth/` 与 `ainong/camp/` 刻意不 import astrbot——本地单测要能直接跑它们。
两边靠一个钩子接起来，这里钉住钩子的行为，也钉住「真出问题时确实会写一条」。

上线被驳回就是因为这两个模块用了内置 `logging`，所以这些用例不只是行为测试。
"""

from __future__ import annotations

import pytest

from ainong.auth.scan_session import ScanSession
from ainong.log import log_msg, set_log_hook


class _FakeQrSession:
    def __init__(self, behavior) -> None:
        self.behavior = behavior

    async def wait_for_code(self, timeout_seconds: int, on_done) -> None:
        await self.behavior(timeout_seconds, on_done)

    async def close(self) -> None:
        pass


@pytest.fixture(autouse=True)
def _remove_hook_after_use():
    """钩子是模块级全局，用例之间不能互相污染。"""
    yield
    set_log_hook(None)


class TestLogMsg:
    def test_silent_without_hook(self):
        """本地单测就是这种情况：没有 astrbot，也没有钩子。"""
        log_msg("warning", "没人听")

    def test_hook_receives_level_and_text(self):
        received = []
        set_log_hook(lambda level, line: received.append((level, line)))

        log_msg("error", "出事了")

        assert received == [("error", "出事了")]

    def test_hook_can_be_removed(self):
        received = []
        set_log_hook(lambda level, line: received.append(line))
        set_log_hook(None)

        log_msg("warning", "没人听")

        assert received == []


class TestLoggingOnRealFailure:
    """这几条是钩子存在的理由：出错处理自己炸了的时候，只有日志能留线索。"""

    async def test_error_logged_when_error_callback_fails(self):
        received = []
        set_log_hook(lambda level, line: received.append((level, line)))

        async def behavior(timeout_seconds, on_done):
            raise RuntimeError("二维码已失效")

        async def on_error(exc):
            raise ValueError("通知又失败了")

        session = ScanSession(5)
        session._session = _FakeQrSession(behavior)
        session.start_waiting(_ignore, on_error)
        await session._pending

        assert [level for level, _ in received] == ["error"]
        assert "通知又失败了" in received[0][1]

    async def test_warning_logged_without_error_callback(self):
        received = []
        set_log_hook(lambda level, line: received.append((level, line)))

        async def behavior(timeout_seconds, on_done):
            raise TimeoutError("扫码超时")

        session = ScanSession(5)
        session._session = _FakeQrSession(behavior)
        session.start_waiting(_ignore, None)
        with pytest.raises(TimeoutError):
            await session._pending

        assert [level for level, _ in received] == ["warning"]
        assert "扫码超时" in received[0][1]


async def _ignore(*_args) -> None:
    """空回调。必须是协程——`等授权码` 会 await 它。"""
