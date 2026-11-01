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


class 假浏览器:
    """按脚本决定换页与取图的结果。

    `扫到第几次` 是"第几次换页时认为用户扫到了"——扫码要花时间，不会第一轮
    就中。设为 None 表示一直扫不到（测超时用）。
    """

    def __init__(self, 换页脚本: list = (), 扫到第几次: int | None = None) -> None:
        self.换页脚本 = list(换页脚本)
        self.扫到第几次 = 扫到第几次
        self.轮次 = 0
        self.取图次数 = 0
        self.已关 = False

    async def reopen_page(self, url: str) -> None:
        self.轮次 += 1
        if self.换页脚本:
            结果 = self.换页脚本.pop(0)
            if isinstance(结果, Exception):
                raise 结果

    async def get_qr(self) -> str:
        self.取图次数 += 1
        return f"图片-{self.取图次数}"

    async def open(self, url: str) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.已关 = True

    @property
    def auth_code(self) -> str | None:
        if self.扫到第几次 is None:
            return None
        if self.轮次 >= self.扫到第几次:
            return "CODE-1"
        return None


def _会话(browser: 假浏览器, refresh_seconds: int = 0, timeout_seconds: int = 5) -> QQScanSession:
    session = QQScanSession("http://侧车:3000", timeout_seconds, refresh_seconds)
    session._browser = browser
    return session


async def _等结束(session: QQScanSession, 容忍异常: bool = False) -> None:
    task = session._pending
    assert task is not None, "还没开始等待"
    try:
        await task
    except BaseException:
        if not 容忍异常:
            raise
        session._pending = None


class Test换码通知:
    async def test_每次换码都推一张新图(self):
        """这是 QQ 那条最关键的行为。

        不推的话，用户手上永远是第一张图，而那张早就过期了。
        """
        推出去的 = []

        async def 换页(url: str) -> None:
            pass

        async def on_refresh(image: str) -> None:
            推出去的.append(image)

        async def on_done(凭据) -> None:
            return None

        # 扫到第 4 次才中：之前每次换完都要推一张新的
        browser = 假浏览器(换页脚本=[None, None, None, None], 扫到第几次=4)
        session = _会话(browser, refresh_seconds=0)
        session.start_waiting(on_done, on_refresh)
        await _等结束(session)

        assert len(推出去的) >= 2, f"应多次推新码，实际 {len(推出去的)} 次"
        assert len(set(推出去的)) == len(推出去的), "每次推的应是不同的码"

    async def test_出码之后不会立刻再推一张(self):
        """`出码()` 已经给过用户一张，后台要等这张到期再换。

        原来循环体一进来就无条件换页 + 取图 + 推送：用户一次绑定连着收到两张
        码，而且那次换页会让 `出码()` 那张当场作废——扫第一张必然失败。所以
        这里用真实的刷新间隔，断言"间隔没到就既不推、也不取图"。
        """
        推出去的 = []

        async def on_refresh(image: str) -> None:
            推出去的.append(image)

        async def on_done(凭据) -> None:
            return None

        browser = 假浏览器(扫到第几次=None)
        session = _会话(browser, refresh_seconds=1, timeout_seconds=5)
        session.start_waiting(on_done, on_refresh)
        await asyncio.sleep(0.4)  # 远早于第一个刷新间隔

        assert 推出去的 == [], f"刷新间隔未到就不该推码，实际推了 {len(推出去的)} 张"
        assert browser.取图次数 == 0, "更不该在用户还没看第一张时就去取第二张"
        await session.close()

    async def test_扫到就停不再换码(self):
        推出去的 = []

        async def 换页(url: str) -> None:
            pass

        async def on_refresh(image: str) -> None:
            推出去的.append(image)

        async def on_done(凭据) -> None:
            return None

        browser = 假浏览器(扫到第几次=2)
        session = _会话(browser, refresh_seconds=0)
        session.start_waiting(on_done, on_refresh)
        await _等结束(session)

        # 扫到就停，不再取图
        assert browser.取图次数 <= 2, f"扫到后不该继续取图，实际 {browser.取图次数} 次"

    async def test_取图失败不放弃整轮(self):
        """单次取图失败只是这一轮不行，不能让整场扫码崩掉。"""
        推出去的 = []
        完成的 = []

        async def on_refresh(image: str) -> None:
            推出去的.append(image)

        async def on_done(凭据) -> None:
            完成的.append(凭据)

        # 第一次换页报错，第二次正常且扫到了
        browser = 假浏览器(换页脚本=[RuntimeError("页面还没渲染完")], 扫到第几次=2)
        session = _会话(browser, refresh_seconds=0)
        session.start_waiting(on_done, on_refresh)
        await _等结束(session)

        assert 完成的 == ["CODE-1"], "取图失败后应继续重试，而不是整体失败"


class Test失败处理:
    async def test_超时交给出错回调(self):
        记下 = []

        async def 换页(url: str) -> None:
            pass

        async def on_refresh(image: str) -> None:
            pass

        browser = 假浏览器()
        session = _会话(browser, refresh_seconds=0, timeout_seconds=0)
        session.start_waiting(
            lambda 码: None,
            on_refresh,
            lambda exc: 记下.append(exc),
        )
        await _等结束(session)
        assert len(记下) == 1
        assert isinstance(记下[0], TimeoutError)

    async def test_出错回调抛异常不会让任务消失(self):
        async def 换页(url: str) -> None:
            pass

        async def on_refresh(image: str) -> None:
            pass

        async def on_error(exc) -> None:
            raise ValueError("通知又失败了")

        browser = 假浏览器()
        session = _会话(browser, refresh_seconds=0, timeout_seconds=0)
        session.start_waiting(lambda 码: None, on_refresh, on_error)
        await _等结束(session)  # 不该抛

    async def test_取消不当成失败(self):
        """关闭会话时主动取消，不该触发"扫码没走完"。"""
        触发 = []

        async def 换页(url: str) -> None:
            pass

        async def on_refresh(image: str) -> None:
            pass

        async def 行为(timeout_seconds, on_done):
            await asyncio.sleep(10)

        browser = 假浏览器()
        session = _会话(browser, refresh_seconds=1)

        # 造一个永远换不完的循环
        async def 换页卡住(url: str) -> None:
            await asyncio.sleep(10)

        browser.reopen_page = 换页卡住
        session.start_waiting(lambda 码: None, on_refresh, lambda exc: 触发.append(exc))
        await asyncio.sleep(0)
        await session.close()
        assert 触发 == [], "主动取消不该走失败分支"


class Test关闭:
    async def test_关闭会关掉浏览器并清空(self):
        browser = 假浏览器()
        session = _会话(browser)
        await session.close()
        assert browser.已关
        assert session._browser is None

    async def test_重复关闭不报错(self):
        session = _会话(假浏览器())
        await session.close()
        await session.close()

    async def test_没出码也能关闭(self):
        await QQScanSession("http://侧车:3000", 5).close()

    async def test_关闭时会话仍在轮询也不报错(self):
        """取消是异步的，立刻关浏览器可能让正在取图的那一下抛连接错误。"""

        async def 换页卡住(url: str) -> None:
            await asyncio.sleep(10)

        browser = 假浏览器()
        browser.reopen_page = 换页卡住
        session = _会话(browser, refresh_seconds=1)

        async def on_refresh(image: str) -> None:
            pass

        session.start_waiting(lambda 码: None, on_refresh, lambda exc: None)
        await asyncio.sleep(0)
        await session.close()  # 不该抛


class Test出码:
    async def test_取图失败会把浏览器关掉(self, monkeypatch):
        """浏览器起来了但授权页没加载出来，不能把它留在后台跑着。

        每个会话独占一个浏览器上下文，漏关就等于漏一个 Chromium 页面。
        """
        已关 = []

        class 会失败的浏览器:
            async def __aenter__(self):
                return self

            async def open(self, url: str) -> None:
                pass

            async def get_qr(self) -> str:
                raise RuntimeError("授权页没加载出来")

            async def __aexit__(self, *exc: object) -> None:
                已关.append(True)

        monkeypatch.setattr(
            "ainong.auth.qq_login.BrowserSession", lambda *a, **kw: 会失败的浏览器()
        )

        session = QQScanSession("http://侧车:3000", 5)
        with pytest.raises(RuntimeError, match="授权页没加载出来"):
            await session.create_qr()

        assert 已关, "取图失败时必须把浏览器关掉"
        assert session._browser is None

    async def test_浏览器启动失败也不留下会话(self, monkeypatch):
        """`__aenter__` 自己失败时不能把半启动的浏览器挂在会话上。

        每个会话独占一个 Chromium 上下文，挂在 `self._浏览器` 上却从没关过，
        就是漏一个。每发一次 `/爱农 绑定QQ` 漏一个。
        """

        class 起不来的浏览器:
            async def __aenter__(self):
                raise RuntimeError("连不上浏览器侧车")

            async def __aexit__(self, *exc: object) -> None:
                pass

        monkeypatch.setattr(
            "ainong.auth.qq_login.BrowserSession", lambda *a, **kw: 起不来的浏览器()
        )

        session = QQScanSession("http://不存在的侧车:9999", 5)
        with pytest.raises(RuntimeError, match="连不上浏览器侧车"):
            await session.create_qr()
        assert session._browser is None

    async def test_没装_playwright_时错误要说清楚(self):
        """playwright 在可选依赖组里。没装时要报「没装」，不是 ModuleNotFoundError。

        ModuleNotFoundError 直接透给用户的话，他看到的是英文的模块名，
        不知道该做什么。
        """
        session = QQScanSession("http://侧车:3000", 5)
        with pytest.raises(Exception) as 捕获:
            await session.create_qr()
        文本 = str(捕获.value)
        assert "playwright" in 文本, f"错误消息要说清缺什么：{文本}"
