"""扫码会话的后台等待。

这个环节出过两个用户可见的问题，都在下面钉住：

1. **回调参数个数对不上。** `等授权码` 拿到授权码后 `await 完成(授权码)`，
   只传一个参数；而绑定时直接把 `_收到授权码(用户, 授权码)` 传了进去，
   它要两个。调用即 TypeError，异常发生在没人看的 task 里，用户看到微信提示
   "扫码已登上"但绑定没成功，日志里只有一行 Traceback。
2. **失败后会话不清理。** 超时或二维码失效时异常从 task 里抛走，
   调用方的会话字典里条目还在，用户再发绑定只会一直看到"扫码已经在进行中"，
   而他其实什么都没在扫。

测试用假的出码会话驱动真实的 `扫码会话`，不碰网络也不需要 astrbot。
pyproject 里 pytest-asyncio 是 auto 模式，async 测试直接写。
"""

from __future__ import annotations

import asyncio

import pytest

from ainong.auth.scan_session import ScanSession


class FakeQrSession:
    """替身：按脚本决定等授权码时发生什么。"""

    def __init__(self, behavior) -> None:
        self.behavior = behavior
        self.closed = False

    async def wait_for_code(self, timeout_seconds: int, on_done) -> None:
        await self.behavior(timeout_seconds, on_done)

    async def close(self) -> None:
        self.closed = True


async def _record(exc: BaseException, collected: list) -> None:
    collected.append(exc)


async def _ignore(*_args) -> None:
    """空回调。必须是协程——`等授权码` 会 await 它，返回 None 的同步回调会
    直接 TypeError。"""


def _session(behavior, timeout_seconds: int = 180) -> ScanSession:
    session = ScanSession(timeout_seconds)
    session._session = FakeQrSession(behavior)
    return session


async def _await_done(session: ScanSession, tolerate: bool = False) -> None:
    task = session._pending
    assert task is not None, "还没开始等待"
    try:
        await task
    except BaseException:
        if not tolerate:
            raise
        session._pending = None


class TestCallbackArgs:
    async def test_single_arg_async_callback_receives_code(self):
        """回调必须是协程：`等授权码` 会 `await 完成(...)`，返回 None 的同步
        回调会直接 TypeError。原先签名标的 `Callable[[str], Any]` 太松。"""
        received = []

        async def behavior(timeout_seconds, on_done):
            await on_done("授权码-XYZ")

        async def on_done(auth_code: str) -> None:
            received.append(auth_code)

        session = _session(behavior)
        session.start_waiting(on_done)
        await _await_done(session)
        assert received == ["授权码-XYZ"]

    async def test_sync_callback_error_not_silent(self):
        """传了同步回调会 TypeError。要能被出错回调接住，而不是无声蒸发。"""
        record = []

        async def behavior(timeout_seconds, on_done):
            await on_done("授权码-XYZ")

        session = _session(behavior)
        session.start_waiting(lambda code: record.append(code), lambda exc: _record(exc, record))
        await _await_done(session)
        assert any(isinstance(x, TypeError) for x in record), (
            f"同步回调的 TypeError 应该被出错回调接住，实际收到：{record}"
        )

    async def test_full_bind_flow(self):
        """按 main.py 里的接法跑一遍：闭包把用户绑掉，只留单参回调。

        原先是直接传双参的 `_收到授权码`，而 `等授权码` 只传一个。
        """
        call = []

        async def received_code(user: str, auth_code: str) -> None:
            call.append((user, auth_code))

        def on_done(auth_code: str):
            return received_code("用户-1", auth_code)

        async def behavior(timeout_seconds, callback):
            await callback("授权码-OK")

        session = _session(behavior)
        session.start_waiting(on_done, _ignore)
        await _await_done(session)
        assert call == [("用户-1", "授权码-OK")]

    async def test_cannot_wait_before_qr(self):
        """顺序错了要当场报错，别等到后台 task 里才发现。"""
        session = ScanSession(180)
        with pytest.raises(RuntimeError, match="还没出码"):
            session.start_waiting(_ignore)


class TestFailureHandling:
    async def test_exception_goes_to_error_callback(self):
        record = []

        async def behavior(timeout_seconds, on_done):
            raise TimeoutError("扫码超时")

        session = _session(behavior, 1)
        session.start_waiting(_ignore, lambda exc: _record(exc, record))
        await _await_done(session)
        assert len(record) == 1
        assert isinstance(record[0], TimeoutError)

    @pytest.mark.parametrize("error", [TimeoutError("超时"), RuntimeError("二维码已失效")])
    async def test_both_failures_go_to_error_callback(self, error: BaseException):
        async def behavior(timeout_seconds, on_done):
            raise error

        record = []
        session = _session(behavior, 1)
        session.start_waiting(_ignore, lambda exc: _record(exc, record))
        await _await_done(session)
        assert record == [error]

    async def test_error_callback_failure_keeps_task_visible(self):
        """出错处理自己失败时不能连它一起蒸发，至少要留下异常。"""

        async def behavior(timeout_seconds, on_done):
            raise RuntimeError("二维码已失效")

        async def on_error(exc):
            raise ValueError("通知又失败了")

        session = _session(behavior, 1)
        session.start_waiting(_ignore, on_error)
        # 不该有异常逃出来
        await _await_done(session)

    async def test_error_callback_may_be_async(self):
        """清场和通知都要发网络请求，回调本身是协程。"""
        record = []

        async def behavior(timeout_seconds, on_done):
            raise RuntimeError("二维码已失效")

        async def on_error(exc):
            await asyncio.sleep(0)
            record.append(exc)

        session = _session(behavior, 1)
        session.start_waiting(_ignore, on_error)
        await _await_done(session)
        assert len(record) == 1


class TestCancelAndClose:
    async def test_cancel_is_not_failure(self):
        """主动关闭不该触发"扫码没走完"的通知。"""
        triggered = []

        async def behavior(timeout_seconds, on_done):
            await asyncio.sleep(10)

        session = _session(behavior)

        async def on_error(exc):
            triggered.append(exc)

        session.start_waiting(_ignore, on_error)
        await asyncio.sleep(0)
        await session.close()
        assert triggered == [], "主动取消不该走失败分支"

    async def test_close_awaits_task_and_closes_session(self):
        inner = FakeQrSession(lambda seconds, on_done: None)

        async def behavior(timeout_seconds, on_done):
            await asyncio.sleep(10)

        session = _session(behavior)
        session._session = inner
        session.start_waiting(_ignore, _ignore)
        await asyncio.sleep(0)

        await session.close()
        assert inner.closed, "http 会话应该被关掉"
        assert session._session is None
        assert session._pending is None

    async def test_double_close_is_safe(self):
        session = _session(lambda seconds, on_done: None)
        session.start_waiting(_ignore, _ignore)
        await session.close()
        await session.close()

    async def test_can_close_before_qr(self):
        await ScanSession(180).close()

    async def test_close_during_poll_is_safe(self):
        """取消是异步的，立刻关 http 可能让正在轮询的那一下抛连接错误。"""

        async def behavior(timeout_seconds, on_done):
            await asyncio.sleep(10)

        session = _session(behavior)
        session.start_waiting(_ignore, _ignore)
        await asyncio.sleep(0)
        await session.close()  # 不该抛
