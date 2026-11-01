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
        self.已关 = False

    async def wait_for_code(self, timeout_seconds: int, on_done) -> None:
        await self.behavior(timeout_seconds, on_done)

    async def close(self) -> None:
        self.已关 = True


async def _记下(exc: BaseException, 收集: list) -> None:
    收集.append(exc)


async def _忽略(*_args) -> None:
    """空回调。必须是协程——`等授权码` 会 await 它，返回 None 的同步回调会
    直接 TypeError。"""


def _session(behavior, timeout_seconds: int = 180) -> ScanSession:
    session = ScanSession(timeout_seconds)
    session._session = FakeQrSession(behavior)
    return session


async def _等结束(session: ScanSession, 容忍异常: bool = False) -> None:
    task = session._pending
    assert task is not None, "还没开始等待"
    try:
        await task
    except BaseException:
        if not 容忍异常:
            raise
        session._pending = None


class Test回调参数:
    async def test_单参异步回调能正常收到授权码(self):
        """回调必须是协程：`等授权码` 会 `await 完成(...)`，返回 None 的同步
        回调会直接 TypeError。原先签名标的 `Callable[[str], Any]` 太松。"""
        收到 = []

        async def behavior(timeout_seconds, on_done):
            await on_done("授权码-XYZ")

        async def on_done(授权码: str) -> None:
            收到.append(授权码)

        session = _session(behavior)
        session.start_waiting(on_done)
        await _等结束(session)
        assert 收到 == ["授权码-XYZ"]

    async def test_同步回调的报错不会静默(self):
        """传了同步回调会 TypeError。要能被出错回调接住，而不是无声蒸发。"""
        记下 = []

        async def behavior(timeout_seconds, on_done):
            await on_done("授权码-XYZ")

        session = _session(behavior)
        session.start_waiting(lambda 码: 记下.append(码), lambda exc: _记下(exc, 记下))
        await _等结束(session)
        assert any(isinstance(x, TypeError) for x in 记下), (
            f"同步回调的 TypeError 应该被出错回调接住，实际收到：{记下}"
        )

    async def test_完整绑定流程能走通(self):
        """按 main.py 里的接法跑一遍：闭包把用户绑掉，只留单参回调。

        原先是直接传双参的 `_收到授权码`，而 `等授权码` 只传一个。
        """
        调用 = []

        async def 收到授权码(用户: str, 授权码: str) -> None:
            调用.append((用户, 授权码))

        def on_done(授权码: str):
            return 收到授权码("用户-1", 授权码)

        async def behavior(timeout_seconds, 回调):
            await 回调("授权码-OK")

        session = _session(behavior)
        session.start_waiting(on_done, _忽略)
        await _等结束(session)
        assert 调用 == [("用户-1", "授权码-OK")]

    async def test_没出码不能开始等待(self):
        """顺序错了要当场报错，别等到后台 task 里才发现。"""
        session = ScanSession(180)
        with pytest.raises(RuntimeError, match="还没出码"):
            session.start_waiting(_忽略)


class Test失败处理:
    async def test_异常会交给出错回调(self):
        记下 = []

        async def behavior(timeout_seconds, on_done):
            raise TimeoutError("扫码超时")

        session = _session(behavior, 1)
        session.start_waiting(_忽略, lambda exc: _记下(exc, 记下))
        await _等结束(session)
        assert len(记下) == 1
        assert isinstance(记下[0], TimeoutError)

    @pytest.mark.parametrize("异常", [TimeoutError("超时"), RuntimeError("二维码已失效")])
    async def test_两种失败都交给出错回调(self, 异常: BaseException):
        async def behavior(timeout_seconds, on_done):
            raise 异常

        记下 = []
        session = _session(behavior, 1)
        session.start_waiting(_忽略, lambda exc: _记下(exc, 记下))
        await _等结束(session)
        assert 记下 == [异常]

    async def test_出错回调抛异常不会让任务消失(self):
        """出错处理自己失败时不能连它一起蒸发，至少要留下异常。"""

        async def behavior(timeout_seconds, on_done):
            raise RuntimeError("二维码已失效")

        async def on_error(exc):
            raise ValueError("通知又失败了")

        session = _session(behavior, 1)
        session.start_waiting(_忽略, on_error)
        # 不该有异常逃出来
        await _等结束(session)

    async def test_出错回调可以是异步的(self):
        """清场和通知都要发网络请求，回调本身是协程。"""
        记下 = []

        async def behavior(timeout_seconds, on_done):
            raise RuntimeError("二维码已失效")

        async def on_error(exc):
            await asyncio.sleep(0)
            记下.append(exc)

        session = _session(behavior, 1)
        session.start_waiting(_忽略, on_error)
        await _等结束(session)
        assert len(记下) == 1


class Test取消与关闭:
    async def test_取消不当成失败处理(self):
        """主动关闭不该触发"扫码没走完"的通知。"""
        触发 = []

        async def behavior(timeout_seconds, on_done):
            await asyncio.sleep(10)

        session = _session(behavior)

        async def on_error(exc):
            触发.append(exc)

        session.start_waiting(_忽略, on_error)
        await asyncio.sleep(0)
        await session.close()
        assert 触发 == [], "主动取消不该走失败分支"

    async def test_关闭会等_task_收尾并关掉会话(self):
        内部 = FakeQrSession(lambda 秒, on_done: None)

        async def behavior(timeout_seconds, on_done):
            await asyncio.sleep(10)

        session = _session(behavior)
        session._session = 内部
        session.start_waiting(_忽略, _忽略)
        await asyncio.sleep(0)

        await session.close()
        assert 内部.已关, "http 会话应该被关掉"
        assert session._session is None
        assert session._pending is None

    async def test_重复关闭不报错(self):
        session = _session(lambda 秒, on_done: None)
        session.start_waiting(_忽略, _忽略)
        await session.close()
        await session.close()

    async def test_没出码也能关闭(self):
        await ScanSession(180).close()

    async def test_关闭时会话仍在轮询也不报错(self):
        """取消是异步的，立刻关 http 可能让正在轮询的那一下抛连接错误。"""

        async def behavior(timeout_seconds, on_done):
            await asyncio.sleep(10)

        session = _session(behavior)
        session.start_waiting(_忽略, _忽略)
        await asyncio.sleep(0)
        await session.close()  # 不该抛
