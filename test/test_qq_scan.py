"""QQ 扫码会话。

QQ 那条与微信的差别都在这里，所以值得单独测：

- **二维码两分钟就过期**，用户收到第一条消息到掏出手机要花掉大半。所以会话
  会反复换码，而且**每次换都必须推给用户**——不推的话用户盯着的是一张已经
  失效的图，扫多少次都没用。
- 授权码要从浏览器深链接里捞，中途还要换票换营地账号。

测试用假的浏览器会话驱动真实的 `QQ扫码会话`，不碰网络也不需要 playwright。
"""

from __future__ import annotations

import asyncio

import pytest

from ainong.auth.qq_login import QQScanSession


class FakeBrowser:
    """按脚本决定换页与取图的结果。

    `扫到第几次` 是"第几次换页时认为用户扫到了"——扫码要花时间，不会第一轮
    就中。设为 None 表示一直扫不到（测超时用）。
    """

    def __init__(self, reopen_script: list = (), scanned_at: int | None = None) -> None:
        self.reopen_script = list(reopen_script)
        self.scanned_at = scanned_at
        self.round = 0
        self.fetch_count = 0
        self.closed = False

    async def reopen_page(self, url: str) -> None:
        self.round += 1
        if self.reopen_script:
            result = self.reopen_script.pop(0)
            if isinstance(result, Exception):
                raise result

    async def get_qr(self) -> str:
        self.fetch_count += 1
        return f"图片-{self.fetch_count}"

    async def open(self, url: str) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.closed = True

    @property
    def auth_code(self) -> str | None:
        if self.scanned_at is None:
            return None
        if self.round >= self.scanned_at:
            return "CODE-1"
        return None


def _session(
    browser: FakeBrowser, refresh_seconds: int = 0, timeout_seconds: int = 5
) -> QQScanSession:
    session = QQScanSession("http://侧车:3000", timeout_seconds, refresh_seconds)
    session._browser = browser
    return session


async def _await_done(session: QQScanSession, tolerate: bool = False) -> None:
    task = session._pending
    assert task is not None, "还没开始等待"
    try:
        await task
    except BaseException:
        if not tolerate:
            raise
        session._pending = None


class TestQrRefreshNotify:
    async def test_each_refresh_pushes_new_qr(self):
        """这是 QQ 那条最关键的行为。

        不推的话，用户手上永远是第一张图，而那张早就过期了。
        """
        pushed = []

        async def reopen(url: str) -> None:
            pass

        async def on_refresh(image: str) -> None:
            pushed.append(image)

        async def on_done(credentials) -> None:
            return None

        # 扫到第 4 次才中：之前每次换完都要推一张新的
        browser = FakeBrowser(reopen_script=[None, None, None, None], scanned_at=4)
        session = _session(browser, refresh_seconds=0)
        session.start_waiting(on_done, on_refresh)
        await _await_done(session)

        assert len(pushed) >= 2, f"应多次推新码，实际 {len(pushed)} 次"
        assert len(set(pushed)) == len(pushed), "每次推的应是不同的码"

    async def test_no_immediate_second_qr(self):
        """`出码()` 已经给过用户一张，后台要等这张到期再换。

        原来循环体一进来就无条件换页 + 取图 + 推送：用户一次绑定连着收到两张
        码，而且那次换页会让 `出码()` 那张当场作废——扫第一张必然失败。所以
        这里用真实的刷新间隔，断言"间隔没到就既不推、也不取图"。
        """
        pushed = []

        async def on_refresh(image: str) -> None:
            pushed.append(image)

        async def on_done(credentials) -> None:
            return None

        browser = FakeBrowser(scanned_at=None)
        session = _session(browser, refresh_seconds=1, timeout_seconds=5)
        session.start_waiting(on_done, on_refresh)
        await asyncio.sleep(0.4)  # 远早于第一个刷新间隔

        assert pushed == [], f"刷新间隔未到就不该推码，实际推了 {len(pushed)} 张"
        assert browser.fetch_count == 0, "更不该在用户还没看第一张时就去取第二张"
        await session.close()

    async def test_stops_refreshing_after_scan(self):
        pushed = []

        async def reopen(url: str) -> None:
            pass

        async def on_refresh(image: str) -> None:
            pushed.append(image)

        async def on_done(credentials) -> None:
            return None

        browser = FakeBrowser(scanned_at=2)
        session = _session(browser, refresh_seconds=0)
        session.start_waiting(on_done, on_refresh)
        await _await_done(session)

        # 扫到就停，不再取图
        assert browser.fetch_count <= 2, f"扫到后不该继续取图，实际 {browser.fetch_count} 次"

    async def test_qr_fetch_failure_does_not_abort(self):
        """单次取图失败只是这一轮不行，不能让整场扫码崩掉。"""
        pushed = []
        done = []

        async def on_refresh(image: str) -> None:
            pushed.append(image)

        async def on_done(credentials) -> None:
            done.append(credentials)

        # 第一次换页报错，第二次正常且扫到了
        browser = FakeBrowser(reopen_script=[RuntimeError("页面还没渲染完")], scanned_at=2)
        session = _session(browser, refresh_seconds=0)
        session.start_waiting(on_done, on_refresh)
        await _await_done(session)

        assert done == ["CODE-1"], "取图失败后应继续重试，而不是整体失败"


class TestFailureHandling:
    async def test_timeout_goes_to_error_callback(self):
        record = []

        async def reopen(url: str) -> None:
            pass

        async def on_refresh(image: str) -> None:
            pass

        browser = FakeBrowser()
        session = _session(browser, refresh_seconds=0, timeout_seconds=0)
        session.start_waiting(
            lambda code: None,
            on_refresh,
            lambda exc: record.append(exc),
        )
        await _await_done(session)
        assert len(record) == 1
        assert isinstance(record[0], TimeoutError)

    async def test_error_callback_failure_keeps_task_visible(self):
        async def reopen(url: str) -> None:
            pass

        async def on_refresh(image: str) -> None:
            pass

        async def on_error(exc) -> None:
            raise ValueError("通知又失败了")

        browser = FakeBrowser()
        session = _session(browser, refresh_seconds=0, timeout_seconds=0)
        session.start_waiting(lambda code: None, on_refresh, on_error)
        await _await_done(session)  # 不该抛

    async def test_cancel_is_not_failure(self):
        """关闭会话时主动取消，不该触发"扫码没走完"。"""
        triggered = []

        async def reopen(url: str) -> None:
            pass

        async def on_refresh(image: str) -> None:
            pass

        async def behavior(timeout_seconds, on_done):
            await asyncio.sleep(10)

        browser = FakeBrowser()
        session = _session(browser, refresh_seconds=1)

        # 造一个永远换不完的循环
        async def reopen_stuck(url: str) -> None:
            await asyncio.sleep(10)

        browser.reopen_page = reopen_stuck
        session.start_waiting(lambda code: None, on_refresh, lambda exc: triggered.append(exc))
        await asyncio.sleep(0)
        await session.close()
        assert triggered == [], "主动取消不该走失败分支"


class TestClose:
    async def test_close_closes_browser_and_clears(self):
        browser = FakeBrowser()
        session = _session(browser)
        await session.close()
        assert browser.closed
        assert session._browser is None

    async def test_double_close_is_safe(self):
        session = _session(FakeBrowser())
        await session.close()
        await session.close()

    async def test_can_close_before_qr(self):
        await QQScanSession("http://侧车:3000", 5).close()

    async def test_close_during_poll_is_safe(self):
        """取消是异步的，立刻关浏览器可能让正在取图的那一下抛连接错误。"""

        async def reopen_stuck(url: str) -> None:
            await asyncio.sleep(10)

        browser = FakeBrowser()
        browser.reopen_page = reopen_stuck
        session = _session(browser, refresh_seconds=1)

        async def on_refresh(image: str) -> None:
            pass

        session.start_waiting(lambda code: None, on_refresh, lambda exc: None)
        await asyncio.sleep(0)
        await session.close()  # 不该抛


class TestCreateQr:
    async def test_qr_fetch_failure_closes_browser(self, monkeypatch):
        """浏览器起来了但授权页没加载出来，不能把它留在后台跑着。

        每个会话独占一个浏览器上下文，漏关就等于漏一个 Chromium 页面。
        """
        closed = []

        class FailingBrowser:
            async def __aenter__(self):
                return self

            async def open(self, url: str) -> None:
                pass

            async def get_qr(self) -> str:
                raise RuntimeError("授权页没加载出来")

            async def __aexit__(self, *exc: object) -> None:
                closed.append(True)

        monkeypatch.setattr(
            "ainong.auth.qq_login.BrowserSession", lambda *a, **kw: FailingBrowser()
        )

        session = QQScanSession("http://侧车:3000", 5)
        with pytest.raises(RuntimeError, match="授权页没加载出来"):
            await session.create_qr()

        assert closed, "取图失败时必须把浏览器关掉"
        assert session._browser is None

    async def test_browser_start_failure_leaves_no_session(self, monkeypatch):
        """`__aenter__` 自己失败时不能把半启动的浏览器挂在会话上。

        每个会话独占一个 Chromium 上下文，挂在 `self._浏览器` 上却从没关过，
        就是漏一个。每发一次 `/爱农 绑定QQ` 漏一个。
        """

        class UnstartableBrowser:
            async def __aenter__(self):
                raise RuntimeError("连不上浏览器侧车")

            async def __aexit__(self, *exc: object) -> None:
                pass

        monkeypatch.setattr(
            "ainong.auth.qq_login.BrowserSession", lambda *a, **kw: UnstartableBrowser()
        )

        session = QQScanSession("http://不存在的侧车:9999", 5)
        with pytest.raises(RuntimeError, match="连不上浏览器侧车"):
            await session.create_qr()
        assert session._browser is None

    async def test_missing_playwright_error_is_clear(self):
        """playwright 在可选依赖组里。没装时要报「没装」，不是 ModuleNotFoundError。

        ModuleNotFoundError 直接透给用户的话，他看到的是英文的模块名，
        不知道该做什么。
        """
        session = QQScanSession("http://侧车:3000", 5)
        with pytest.raises(Exception) as captured:
            await session.create_qr()
        text = str(captured.value)
        assert "playwright" in text, f"错误消息要说清缺什么：{text}"
