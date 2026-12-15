"""指标计算。所有公式与 docs/REQUIREMENTS.md §6 一一对应。

本模块只吃 equity 序列和交易流水，不碰价格、不碰策略，
因此 verify.py 可以用完全相同的代码路径复算——但为了做到"独立"，
verify.py 会另写一份更朴素的实现，而不是 import 这里的函数。
"""
from __future__ import annotations

import datetime as dt
import math

from .backtest import Result


def stdev(xs: list[float]) -> float:
    n = len(xs)
    if n < 2:
        return float("nan")
    mu = sum(xs) / n
    return math.sqrt(sum((x - mu) ** 2 for x in xs) / (n - 1))


def max_drawdown(equity: list[float]) -> tuple[float, int, int]:
    """返回 (最大回撤, 峰值下标, 谷值下标)，下标对应 equity。"""
    peak = equity[0]
    peak_i = 0
    best = 0.0
    best_peak = 0
    best_trough = 0
    for i, v in enumerate(equity):
        if v > peak:
            peak = v
            peak_i = i
        dd = (peak - v) / peak if peak > 0 else 0.0
        if dd > best:
            best = dd
            best_peak = peak_i
            best_trough = i
    return best, best_peak, best_trough


def compute(result: Result, rf: float, years: float) -> dict:
    equity = result.equity
    n = len(equity) - 1
    rets = [equity[i] / equity[i - 1] - 1.0 for i in range(1, len(equity))]

    total = equity[-1] / equity[0] - 1.0
    ann = (1.0 + total) ** (1.0 / years) - 1.0 if years > 0 else float("nan")
    vol = stdev(rets) * math.sqrt(len(rets) / years) if years > 0 else float("nan")
    sharpe = (ann - rf) / vol if vol and vol > 0 else float("nan")

    mdd, peak_i, trough_i = max_drawdown(equity)
    calmar = ann / mdd if mdd > 0 else float("nan")

    traded = sum(abs(t.notional) for t in result.trades)
    avg_nav = sum(equity[1:]) / n if n else float("nan")
    turnover = traded / (avg_nav * years) if avg_nav > 0 else float("nan")

    fees = sum(t.fee for t in result.trades)
    exposure = sum(1 for w in result.weights if (w[0] + w[1]) > 0.5) / n if n else 0.0

    # 回撤区间用日期表示，便于报告
    dates = result.dates
    dd_peak_day = dates[max(peak_i - 1, 0)].isoformat() if peak_i > 0 else dates[0].isoformat()
    dd_trough_day = dates[max(trough_i - 1, 0)].isoformat() if trough_i > 0 else dates[0].isoformat()

    return {
        "name": result.name,
        "final_nav": equity[-1],
        "total_return": total,
        "ann_return": ann,
        "ann_vol": vol,
        "sharpe": sharpe,
        "mdd": mdd,
        "mdd_peak": dd_peak_day,
        "mdd_trough": dd_trough_day,
        "calmar": calmar,
        "turnover": turnover,
        "n_trades": len(result.trades),
        "total_fees": fees,
        "fee_ratio": fees / equity[0],
        "exposure": exposure,
        "fuse_triggers": result.triggers,
        "stop_out": result.stop_out_day.isoformat() if result.stop_out_day else "-",
    }


def years_between(d0: dt.date, d1: dt.date) -> float:
    return (d1 - d0).days / 365.25


HEADERS = [
    ("name", "组合"),
    ("final_nav", "期末净值"),
    ("total_return", "总收益"),
    ("ann_return", "年化"),
    ("ann_vol", "年化波动"),
    ("sharpe", "夏普"),
    ("mdd", "最大回撤"),
    ("calmar", "卡玛"),
    ("turnover", "年换手"),
    ("n_trades", "交易笔数"),
    ("total_fees", "手续费合计"),
    ("exposure", "持仓天数占比"),
    ("fuse_triggers", "熔断次数"),
    ("stop_out", "止损出局"),
]

PCT_FIELDS = {"total_return", "ann_return", "ann_vol", "mdd", "turnover",
              "fee_ratio", "exposure"}


def fmt(key: str, value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        return str(value)
    if key in PCT_FIELDS:
        return f"{value:.2%}"
    if key in ("final_nav", "total_fees"):
        return f"{value:.2f}"
    return f"{value:.4f}"


def table(rows: list[dict]) -> str:
    cols = [k for k, _ in HEADERS]
    titles = [t for _, t in HEADERS]
    body = [[fmt(k, r[k]) for k in cols] for r in rows]
    widths = [max(len(t), *(len(b[j]) for b in body)) for j, t in enumerate(titles)]
    lines = ["  ".join(t.ljust(w) for t, w in zip(titles, widths))]
    lines.append("  ".join("-" * w for w in widths))
    for b in body:
        lines.append("  ".join(c.ljust(w) for c, w in zip(b, widths)))
    return "\n".join(lines)