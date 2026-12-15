"""信号层：动量计算、交易检查日、三态目标。

时间语义（对应 REQUIREMENTS §5）：
    第 i 天的决策只允许使用第 i-1 天及之前的价格。
    因此在第 i 天调用 target(i)，内部引用的是 mom[i-1]，
    而 mom[j] 只用到 prices[j] 与 prices[j-lookback]。

这是"无未来函数"的实现级保证：任何一天的目标都不可能读到当天收盘价。
"""
from __future__ import annotations

import datetime as dt

from .config import BTC, CASH, GOLD


def momentum(prices: list[float], lookback: int) -> list[float | None]:
    """mom[i] = prices[i] / prices[i-lookback] - 1；样本不足时为 None。"""
    out: list[float | None] = []
    for i in range(len(prices)):
        if i < lookback:
            out.append(None)
        else:
            out.append(prices[i] / prices[i - lookback] - 1.0)
    return out


def simple_target(mom_g: float | None, mom_b: float | None) -> str:
    """简单动量：谁过去涨得多就全仓谁，永远满仓，没有现金态。"""
    if mom_g is None or mom_b is None:
        return CASH          # 预热期无历史可用，只能持现金
    return GOLD if mom_g >= mom_b else BTC


def dual_target(mom_g: float | None, mom_b: float | None) -> str:
    """双动量：先选强者（相对），再要求强者自己是上涨的（绝对）。

    绝对动量为负时退到现金——这是简单动量结构上做不到的动作，
    也是唯一能把最大回撤压到 30% 以下的机制。
    """
    if mom_g is None or mom_b is None:
        return CASH
    if mom_g >= mom_b:
        return GOLD if mom_g > 0 else CASH
    return BTC if mom_b > 0 else CASH


def weekly_check_flags(days: list[dt.date]) -> list[bool]:
    """每个 ISO 周最后一个观测日打标。"""
    flags = [False] * len(days)
    for i, day in enumerate(days):
        if i == len(days) - 1:
            flags[i] = True
            break
        nxt = days[i + 1]
        same_week = (
            day.isocalendar()[0] == nxt.isocalendar()[0]
            and day.isocalendar()[1] == nxt.isocalendar()[1]
        )
        if not same_week:
            flags[i] = True
    return flags


def monthly_check_flags(days: list[dt.date]) -> list[bool]:
    """每个自然月第一个观测日打标。"""
    flags = [False] * len(days)
    for i, day in enumerate(days):
        if i == 0:
            flags[i] = True
            continue
        prev = days[i - 1]
        if (day.year, day.month) != (prev.year, prev.month):
            flags[i] = True
    return flags


def check_flags(days: list[dt.date], freq: str) -> list[bool]:
    if freq == "weekly":
        return weekly_check_flags(days)
    if freq == "monthly":
        return monthly_check_flags(days)
    raise ValueError(f"未知检查频率 {freq}")