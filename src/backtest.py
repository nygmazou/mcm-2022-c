"""回测内核：账本式逐笔记账。

为什么不用"权重 × 收益"的向量化写法：
    那样成本与成交价的关系会被藏进公式，多资产换手极易算错，
    而且没法给第三方一份可逐笔重放的交易流水。
    账本式虽然啰嗦，但每一分钱都能对上。

成本口径（REQUIREMENTS §6）：
    买入花费现金 C → 成交金额 N = C/(1+α)，佣金 αN
    卖出成交金额 N → 实收 N(1-α)
这是题干"佣金为成交金额的 α%"的字面实现。
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from .config import BTC, CASH, GOLD
from .data import Panel

EPS = 1e-12


@dataclass
class Trade:
    day: dt.date
    asset: str          # G / B
    side: str           # buy / sell
    units: float
    price: float
    notional: float     # 成交金额，不含佣金
    fee: float
    reason: str         # 下单原因，便于审计

    def as_row(self) -> list[str]:
        return [
            self.day.isoformat(), self.asset, self.side,
            f"{self.units:.10f}", f"{self.price:.6f}",
            f"{self.notional:.10f}", f"{self.fee:.10f}", self.reason,
        ]


@dataclass
class Result:
    name: str
    dates: list[dt.date]
    equity: list[float]                 # 长度 n+1，equity[0] 为初始资金
    weights: list[tuple[float, float]]  # 每日收盘后的 (黄金权重, 比特币权重)
    trades: list[Trade] = field(default_factory=list)
    triggers: int = 0                   # 熔断触发次数
    stop_out_day: dt.date | None = None  # 硬止损出局日

    @property
    def final_nav(self) -> float:
        return self.equity[-1]


def _weights_of(state: str) -> tuple[float, float]:
    if state == GOLD:
        return (1.0, 0.0)
    if state == BTC:
        return (0.0, 1.0)
    return (0.0, 0.0)


def _execute(i: int, target: tuple[float, float], cash: float,
             units: dict[str, float], nav_pre: float, fees: dict[str, float],
             panel: Panel, reason: str) -> tuple[float, dict[str, float], list[Trade]]:
    """把持仓调到目标权重。先卖后买，买入按可用现金等比缩放。"""
    prices = {GOLD: panel.gold[i], BTC: panel.btc[i]}
    day = panel.days[i]
    tg, tb = target
    desired = {GOLD: tg * nav_pre / prices[GOLD], BTC: tb * nav_pre / prices[BTC]}
    trades: list[Trade] = []

    # 1) 卖出：先释放现金
    for asset in (GOLD, BTC):
        delta = desired[asset] - units[asset]
        if delta < -EPS:
            qty = -delta
            notional = qty * prices[asset]
            fee = notional * fees[asset]
            cash += notional - fee
            units[asset] -= qty
            trades.append(Trade(day, asset, "sell", qty, prices[asset],
                                notional, fee, reason))

    # 2) 买入：算出总需求，现金不够就等比缩减
    plan = []
    need = 0.0
    for asset in (GOLD, BTC):
        delta = desired[asset] - units[asset]
        if delta > EPS:
            notional = delta * prices[asset]
            cost = notional * (1.0 + fees[asset])
            plan.append([asset, delta, notional, cost])
            need += cost

    scale = 1.0 if need <= cash or need <= EPS else cash / need
    for asset, qty, notional, cost in plan:
        qty *= scale
        notional *= scale
        fee = notional * fees[asset]
        cash -= notional + fee
        units[asset] += qty
        trades.append(Trade(day, asset, "buy", qty, prices[asset],
                            notional, fee, reason))

    if abs(cash) < 1e-9:
        cash = 0.0
    return cash, units, trades


def run(panel: Panel, policy, fees: dict[str, float],
        initial: float, name: str) -> Result:
    """按日推进。policy.decide(i, nav_pre, peak, units, cash) 返回目标权重或 None。"""
    cash = initial
    units = {GOLD: 0.0, BTC: 0.0}
    equity = [initial]
    weights: list[tuple[float, float]] = []
    trades: list[Trade] = []
    peak = initial

    for i in range(len(panel)):
        nav_pre = (cash + units[GOLD] * panel.gold[i]
                   + units[BTC] * panel.btc[i])
        peak = max(peak, nav_pre)

        target, reason = policy.decide(i, nav_pre, peak, units, cash)
        if target is not None:
            cash, units, new_trades = _execute(
                i, target, cash, units, nav_pre, fees, panel, reason)
            trades.extend(new_trades)

        nav_post = (cash + units[GOLD] * panel.gold[i]
                    + units[BTC] * panel.btc[i])
        equity.append(nav_post)
        weights.append((
            units[GOLD] * panel.gold[i] / nav_post if nav_post else 0.0,
            units[BTC] * panel.btc[i] / nav_post if nav_post else 0.0,
        ))

    stop_index = getattr(policy, "stop_index", None)
    stop_day = panel.days[stop_index] if stop_index is not None else None

    return Result(name=name, dates=list(panel.days), equity=equity,
                  weights=weights, trades=trades,
                  triggers=getattr(policy, "triggers", 0),
                  stop_out_day=stop_day)


# --------------------------------------------------------------------------
# 策略（只负责"什么时候把仓位调成什么"，不碰钱）
# --------------------------------------------------------------------------
class BuyHold:
    """首日全额买入，之后不再动。"""

    def __init__(self, wg: float, wb: float):
        self.w = (wg, wb)

    def decide(self, i, nav_pre, peak, units, cash):
        if i == 0:
            return self.w, "initial"
        return None, ""


class Scheduled:
    """按固定日程调回目标权重（用于 50/50 月度再平衡）。"""

    def __init__(self, wg: float, wb: float, flags: list[bool]):
        self.w = (wg, wb)
        self.flags = flags

    def decide(self, i, nav_pre, peak, units, cash):
        if self.flags[i]:
            return self.w, "rebalance"
        return None, ""


class Momentum:
    """动量策略。kind='simple' 只有相对动量，kind='dual' 再加绝对动量。

    熔断分两层，只装在双动量上：

    - 软熔断（fuse）：从**本次入场的局部峰值**起算，回撤达到 25% 就清仓。
      回场时把局部峰值重置为当时净值，否则「清仓后净值不动、回撤永远超标、
      回场第二天又被清仓」会形成死循环——这是第一次跑出来的真实 bug。
    - 硬止损（dd_cap）：从**全期最高净值**起算，触及 30% 就永久退出。
      软熔断只保证单次事故不超过 25%，无法保证累计回撤；要兑现
      「最大回撤不超过 30%」的承诺，只能靠这一道不可逆的闸门。
    """

    def __init__(self, kind: str, mom_g: list[float | None],
                 mom_b: list[float | None], flags: list[bool],
                 target_fn, fuse: float | None = None,
                 dd_cap: float | None = None):
        self.kind = kind
        self.mom_g = mom_g
        self.mom_b = mom_b
        self.flags = flags
        self.target_fn = target_fn
        self.fuse = fuse
        self.dd_cap = dd_cap
        self.state: str = CASH          # 起始全现金
        self.fused = False
        self.dead = False
        self.triggers = 0
        self.global_peak: float | None = None
        self.local_peak: float | None = None
        self.stop_index: int | None = None

    def decide(self, i, nav_pre, peak, units, cash):
        if self.global_peak is None:
            self.global_peak = nav_pre
            self.local_peak = nav_pre
        self.global_peak = max(self.global_peak, nav_pre)
        self.local_peak = max(self.local_peak, nav_pre)

        if self.dead:
            return None, ""

        # ---- 硬止损：全期回撤触及承诺上限，永久退出 ----
        if self.dd_cap is not None and self.global_peak > 0:
            gdd = (self.global_peak - nav_pre) / self.global_peak
            if gdd >= self.dd_cap:
                self.dead = True
                self.stop_index = i
                if self.state != CASH:
                    self.state = CASH
                    return (0.0, 0.0), "stop-out"
                return None, ""

        # ---- 软熔断：局部回撤触及拉闸点 ----
        if self.fuse is not None and self.local_peak and self.local_peak > 0:
            ldd = (self.local_peak - nav_pre) / self.local_peak
            if not self.fused and ldd >= self.fuse:
                self.fused = True
                self.triggers += 1
                if self.state != CASH:
                    self.state = CASH
                    return (0.0, 0.0), "fuse"
                return None, ""

        # ---- 目标只用 i-1 及之前的动量 ----
        j = i - 1
        if j < 0:
            return None, ""
        state = self.target_fn(self.mom_g[j], self.mom_b[j])

        if self.fused:
            # 回场条件：绝对动量转正，目标不再是现金
            if state != CASH:
                self.fused = False
                self.local_peak = nav_pre      # 重置局部基准，避免次日立刻再触发
                self.state = state
                return _weights_of(state), "re-entry"
            return None, ""

        if not self.flags[i]:
            return None, ""
        if state == self.state:
            return None, ""
        self.state = state
        return _weights_of(state), "signal"