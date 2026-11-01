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


class _假出码会话:
    def __init__(self, behavior) -> None:
        self.behavior = behavior

    async def wait_for_code(self, timeout_seconds: int, on_done) -> None:
        await self.behavior(timeout_seconds, on_done)

    async def close(self) -> None:
        pass


@pytest.fixture(autouse=True)
def _用完摘钩子():
    """钩子是模块级全局，用例之间不能互相污染。"""
    yield
    set_log_hook(None)


class Test记:
    def test_没挂钩子时静默(self):
        """本地单测就是这种情况：没有 astrbot，也没有钩子。"""
        log_msg("warning", "没人听")

    def test_挂钩子后收到级别与内容(self):
        收到 = []
        set_log_hook(lambda 级别, 一句: 收到.append((级别, 一句)))

        log_msg("error", "出事了")

        assert 收到 == [("error", "出事了")]

    def test_可以摘掉钩子(self):
        收到 = []
        set_log_hook(lambda 级别, 一句: 收到.append(一句))
        set_log_hook(None)

        log_msg("warning", "没人听")

        assert 收到 == []


class Test真出问题时留得下日志:
    """这几条是钩子存在的理由：出错处理自己炸了的时候，只有日志能留线索。"""

    async def test_出错回调失败时写一条_error(self):
        收到 = []
        set_log_hook(lambda 级别, 一句: 收到.append((级别, 一句)))

        async def behavior(timeout_seconds, on_done):
            raise RuntimeError("二维码已失效")

        async def on_error(exc):
            raise ValueError("通知又失败了")

        session = ScanSession(5)
        session._session = _假出码会话(behavior)
        session.start_waiting(_忽略, on_error)
        await session._pending

        assert [级别 for 级别, _ in 收到] == ["error"]
        assert "通知又失败了" in 收到[0][1]

    async def test_没有出错回调时写一条_warning(self):
        收到 = []
        set_log_hook(lambda 级别, 一句: 收到.append((级别, 一句)))

        async def behavior(timeout_seconds, on_done):
            raise TimeoutError("扫码超时")

        session = ScanSession(5)
        session._session = _假出码会话(behavior)
        session.start_waiting(_忽略, None)
        with pytest.raises(TimeoutError):
            await session._pending

        assert [级别 for 级别, _ in 收到] == ["warning"]
        assert "扫码超时" in 收到[0][1]


async def _忽略(*_args) -> None:
    """空回调。必须是协程——`等授权码` 会 await 它。"""
