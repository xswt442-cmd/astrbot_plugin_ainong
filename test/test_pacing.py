"""频控退避的测试。

营地对账号维度限流：最小请求间隔 1200ms，命中频控后冷却 12 小时。冷却
期间再发请求会把冷却重新计时，所以不能靠重试碰运气。

这些数值来自参考实现记录的实测经验，不是腾讯公布的限额。
"""

import time

import pytest

from ainong.camp.pacing import AccountRateGate, RateGate, cooldown_until


class TestRateGate:
    def test_first_send_allowed(self):
        gate = AccountRateGate(min_interval_seconds=0.0)
        assert gate.can_send() is True

    def test_second_request_waits(self):
        gate = AccountRateGate(min_interval_seconds=5.0)
        gate.record_sent()
        assert gate.can_send() is False

    def test_allows_after_interval(self, monkeypatch):
        gate = AccountRateGate(min_interval_seconds=1.0)
        gate.record_sent()
        now = time.monotonic()
        monkeypatch.setattr(time, "monotonic", lambda: now + 1.5)
        assert gate.can_send() is True

    def test_repeat_send_does_not_reset_timer(self, monkeypatch):
        """冷却期间再请求不应把计时推后，否则永远过不去。"""
        gate = AccountRateGate(min_interval_seconds=10.0)
        gate.record_sent()
        now = time.monotonic()
        monkeypatch.setattr(time, "monotonic", lambda: now + 3.0)
        gate.record_sent()
        monkeypatch.setattr(time, "monotonic", lambda: now + 11.0)
        assert gate.can_send() is True

    def test_wait_seconds_decreases(self, monkeypatch):
        gate = AccountRateGate(min_interval_seconds=10.0)
        gate.record_sent()
        now = time.monotonic()
        monkeypatch.setattr(time, "monotonic", lambda: now + 4.0)
        assert gate.wait_seconds() == pytest.approx(6.0, abs=0.1)

    def test_no_wait_before_first_send(self):
        assert AccountRateGate(min_interval_seconds=5.0).wait_seconds() == 0.0


class TestCooldown:
    def test_initially_not_in_cooldown(self):
        gate = AccountRateGate(min_interval_seconds=0.0, cooldown_seconds=100.0)
        assert gate.in_cooldown() is False

    def test_mark_rate_limited_enters_cooldown(self):
        gate = AccountRateGate(min_interval_seconds=0.0, cooldown_seconds=100.0)
        gate.mark_rate_limited()
        assert gate.in_cooldown() is True

    def test_blocks_during_cooldown(self):
        gate = AccountRateGate(min_interval_seconds=0.0, cooldown_seconds=100.0)
        gate.mark_rate_limited()
        assert gate.can_send() is False

    def test_allows_after_cooldown(self, monkeypatch):
        gate = AccountRateGate(min_interval_seconds=0.0, cooldown_seconds=10.0)
        gate.mark_rate_limited()
        now = time.monotonic()
        monkeypatch.setattr(time, "monotonic", lambda: now + 11.0)
        assert gate.can_send() is True

    def test_cooldown_remaining_decreases(self, monkeypatch):
        gate = AccountRateGate(min_interval_seconds=0.0, cooldown_seconds=100.0)
        gate.mark_rate_limited()
        now = time.monotonic()
        monkeypatch.setattr(time, "monotonic", lambda: now + 40.0)
        assert gate.cooldown_remaining() == pytest.approx(60.0, abs=0.1)


class TestPerAccountIsolation:
    def test_one_account_limit_does_not_affect_other(self):
        """账号池场景：某个号被频控时换号，而不是让所有用户一起等。"""
        gate = RateGate()
        a = gate.gate_for("账号A")
        b = gate.gate_for("账号B")
        a.mark_rate_limited()
        assert a.can_send() is False
        assert b.can_send() is True

    def test_same_account_gets_same_gate(self):
        gate = RateGate()
        assert gate.gate_for("账号A") is gate.gate_for("账号A")

    def test_account_id_not_in_error_text(self):
        gate = RateGate(min_interval_seconds=0.0, cooldown_seconds=100.0)
        gate.gate_for("secret-token-abc").mark_rate_limited()
        hint = gate.gate_for("secret-token-abc").readable_hint()
        assert "secret-token-abc" not in hint
        assert "冷却" in hint


class TestCooldownUntil:
    def test_expiry_from_start(self):
        now = time.monotonic()
        expiry = cooldown_until(now, cooldown_seconds=10.0)
        assert expiry == pytest.approx(now + 10.0, abs=0.1)

    def test_zero_cooldown_means_now(self):
        now = time.monotonic()
        assert cooldown_until(now, 0.0) == now
