"""营地请求的频率控制。

营地对账号维度限流，参考实现记录的实测数值：最小请求间隔 1200ms、
超时 10 秒、普通网络错误重试 2 次并指数退避、命中频控后冷却 12 小时。

这些是经验值不是腾讯公布的限额，但冷却时长这个量级说明一件事：不能靠
重试碰运气。冷却期间再发请求会把冷却重新计时，所以冷却中的账号要直接
跳过，换下一个可用账号。

账号维度隔离：一个号被频控不影响其他号。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

__all__ = ["cooldown_until", "RateGate", "AccountRateGate"]

_MIN_INTERVAL_SECONDS = 1.2
_COOLDOWN_SECONDS = 12 * 3600


def cooldown_until(start_at: float, cooldown_seconds: float) -> float:
    """从起算时刻算出的冷却到期时刻。"""
    return start_at + cooldown_seconds


@dataclass
class AccountRateGate:
    """单个营地账号的请求闸。"""

    min_interval_seconds: float = _MIN_INTERVAL_SECONDS
    cooldown_seconds: float = _COOLDOWN_SECONDS
    _last_sent: float | None = field(default=None, init=False)
    _cooldown_until: float = field(default=0.0, init=False)

    def can_send(self) -> bool:
        if self.in_cooldown():
            return False
        return not self._needs_wait()

    def record_sent(self) -> None:
        """记一次请求。

        已经发出过、还在间隔里的请求不再重置计时：那会把间隔一直往后推，
        让密集调用方永远过不去。冷却期间同样不记。
        """
        if self.in_cooldown() or self._needs_wait():
            return
        self._last_sent = time.monotonic()

    def mark_rate_limited(self) -> None:
        self._cooldown_until = time.monotonic() + self.cooldown_seconds

    def in_cooldown(self) -> bool:
        return time.monotonic() < self._cooldown_until

    def cooldown_remaining(self) -> float:
        return max(0.0, self._cooldown_until - time.monotonic())

    def wait_seconds(self) -> float:
        """距下次可发请求还需多少秒。"""
        if self._last_sent is None:
            return 0.0
        return max(0.0, self._last_sent + self.min_interval_seconds - time.monotonic())

    def _needs_wait(self) -> bool:
        return self.wait_seconds() > 0

    def readable_hint(self) -> str:
        """给用户看的说明。不含账号标识——那是凭据的一部分。"""
        if self.in_cooldown():
            hours = self.cooldown_remaining() / 3600
            return f"这个营地账号正在限流冷却中，约{hours:.1f} 小时后再试"
        if self._needs_wait():
            return f"请求太频繁，{self.wait_seconds():.1f} 秒后再试"
        return "可以请求"


class RateGate:
    """按账号维度管理的请求闸集合。"""

    def __init__(
        self,
        min_interval_seconds: float = _MIN_INTERVAL_SECONDS,
        cooldown_seconds: float = _COOLDOWN_SECONDS,
    ) -> None:
        self._MIN_INTERVAL_SECONDS = min_interval_seconds
        self._COOLDOWN_SECONDS = cooldown_seconds
        self._accounts: dict[str, AccountRateGate] = {}

    def gate_for(self, account_id: str) -> AccountRateGate:
        gate = self._accounts.get(account_id)
        if gate is None:
            gate = AccountRateGate(
                min_interval_seconds=self._MIN_INTERVAL_SECONDS,
                cooldown_seconds=self._COOLDOWN_SECONDS,
            )
            self._accounts[account_id] = gate
        return gate

    def available_account(self, account_ids: list[str]) -> str | None:
        """返回第一个不在冷却的账号。全在冷却时返回 None。"""
        for identifier in account_ids:
            if self.gate_for(identifier).can_send():
                return identifier
        return None
