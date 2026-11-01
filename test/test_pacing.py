"""频控退避的测试。

营地对账号维度限流：最小请求间隔 1200ms，命中频控后冷却 12 小时。冷却
期间再发请求会把冷却重新计时，所以不能靠重试碰运气。

这些数值来自参考实现记录的实测经验，不是腾讯公布的限额。
"""

import time

import pytest

from ainong.camp.pacing import AccountRateGate, RateGate, cooldown_until


class Test频率闸:
    def test_第一次放行(self):
        gate = AccountRateGate(min_interval_seconds=0.0)
        assert gate.can_send() is True

    def test_刚发过就再发要等(self):
        gate = AccountRateGate(min_interval_seconds=5.0)
        gate.record_sent()
        assert gate.can_send() is False

    def test_间隔到了放行(self, monkeypatch):
        gate = AccountRateGate(min_interval_seconds=1.0)
        gate.record_sent()
        当前 = time.monotonic()
        monkeypatch.setattr(time, "monotonic", lambda: 当前 + 1.5)
        assert gate.can_send() is True

    def test_重复发不重置计时(self, monkeypatch):
        """冷却期间再请求不应把计时推后，否则永远过不去。"""
        gate = AccountRateGate(min_interval_seconds=10.0)
        gate.record_sent()
        当前 = time.monotonic()
        monkeypatch.setattr(time, "monotonic", lambda: 当前 + 3.0)
        gate.record_sent()
        monkeypatch.setattr(time, "monotonic", lambda: 当前 + 11.0)
        assert gate.can_send() is True

    def test_剩余等待随时间减少(self, monkeypatch):
        gate = AccountRateGate(min_interval_seconds=10.0)
        gate.record_sent()
        当前 = time.monotonic()
        monkeypatch.setattr(time, "monotonic", lambda: 当前 + 4.0)
        assert gate.wait_seconds() == pytest.approx(6.0, abs=0.1)

    def test_没发过时不需要等(self):
        assert AccountRateGate(min_interval_seconds=5.0).wait_seconds() == 0.0


class Test冷却:
    def test_初始不在冷却(self):
        gate = AccountRateGate(min_interval_seconds=0.0, cooldown_seconds=100.0)
        assert gate.in_cooldown() is False

    def test_命中频控后进入冷却(self):
        gate = AccountRateGate(min_interval_seconds=0.0, cooldown_seconds=100.0)
        gate.mark_rate_limited()
        assert gate.in_cooldown() is True

    def test_冷却期间不再放行(self):
        gate = AccountRateGate(min_interval_seconds=0.0, cooldown_seconds=100.0)
        gate.mark_rate_limited()
        assert gate.can_send() is False

    def test_冷却过了自动放行(self, monkeypatch):
        gate = AccountRateGate(min_interval_seconds=0.0, cooldown_seconds=10.0)
        gate.mark_rate_limited()
        当前 = time.monotonic()
        monkeypatch.setattr(time, "monotonic", lambda: 当前 + 11.0)
        assert gate.can_send() is True

    def test_冷却剩余随时间减少(self, monkeypatch):
        gate = AccountRateGate(min_interval_seconds=0.0, cooldown_seconds=100.0)
        gate.mark_rate_limited()
        当前 = time.monotonic()
        monkeypatch.setattr(time, "monotonic", lambda: 当前 + 40.0)
        assert gate.cooldown_remaining() == pytest.approx(60.0, abs=0.1)


class Test按账号隔离:
    def test_一个账号频控不影响另一个(self):
        """账号池场景：某个号被频控时换号，而不是让所有用户一起等。"""
        gate = RateGate()
        甲 = gate.gate_for("账号A")
        乙 = gate.gate_for("账号B")
        甲.mark_rate_limited()
        assert 甲.can_send() is False
        assert 乙.can_send() is True

    def test_同一账号拿到同一个闸(self):
        gate = RateGate()
        assert gate.gate_for("账号A") is gate.gate_for("账号A")

    def test_账号名不出现在错误信息里(self):
        gate = RateGate(min_interval_seconds=0.0, cooldown_seconds=100.0)
        gate.gate_for("secret-token-abc").mark_rate_limited()
        提示 = gate.gate_for("secret-token-abc").readable_hint()
        assert "secret-token-abc" not in 提示
        assert "冷却" in 提示


class Test冷却已过:
    def test_从明起到期的时刻(self):
        当前 = time.monotonic()
        到期 = cooldown_until(当前, cooldown_seconds=10.0)
        assert 到期 == pytest.approx(当前 + 10.0, abs=0.1)

    def test_冷却为零时就是当前(self):
        当前 = time.monotonic()
        assert cooldown_until(当前, 0.0) == 当前
