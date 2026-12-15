"""独立复算脚本 —— 硬约束 4 的落地实现。

刻意**不 import src 下的任何东西**：所有公式在这里重写一遍。
如果直接调用主程序的函数，那就只是「同一段代码跑两次」，
证明不了「第三方拿到流水也能算出一样的数」。

输入（只需要三样）：
    results/panel.csv      每日价格
    results/trades_*.csv   逐笔成交
    results/run_meta.json  初始资金等常量
输出：
    与 results/nav_*.csv、results/metrics.csv 的逐项比对结果

用法：
    python verify.py
退出码 0 = 全部通过，1 = 有不一致。
"""
from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"

NAV_TOL_REL = 1e-9   # 净值相对误差（文件保留 10 位小数，理论上误差在 1e-12 量级）
NAV_TOL_ABS = 1e-6
METRIC_TOL = 1e-6    # 指标相对误差


def read_csv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_panel() -> tuple[list[str], dict[str, dict[str, float]]]:
    rows = read_csv(RESULTS / "panel.csv")
    dates = [r["date"] for r in rows]
    prices = {r["date"]: {"G": float(r["gold"]), "B": float(r["btc"])} for r in rows}
    return dates, prices


def replay(trades: list[dict], dates: list[str], prices: dict,
           initial: float) -> list[float]:
    """按交易流水逐日重放，返回每日收盘净值。"""
    by_day: dict[str, list[dict]] = {}
    for t in trades:
        by_day.setdefault(t["date"], []).append(t)

    cash = initial
    units = {"G": 0.0, "B": 0.0}
    navs: list[float] = []

    for day in dates:
        for t in by_day.get(day, []):
            notional = float(t["notional"])
            fee = float(t["fee"])
            qty = float(t["units"])
            if t["side"] == "buy":
                cash -= notional + fee
                units[t["asset"]] += qty
            elif t["side"] == "sell":
                cash += notional - fee
                units[t["asset"]] -= qty
            else:
                raise ValueError(f"未知方向 {t['side']}")
        p = prices[day]
        navs.append(cash + units["G"] * p["G"] + units["B"] * p["B"])

    return navs


def stdev(xs: list[float]) -> float:
    n = len(xs)
    mu = sum(xs) / n
    return math.sqrt(sum((x - mu) ** 2 for x in xs) / (n - 1))


def recompute_metrics(navs: list[float], dates: list[str],
                      initial: float, rf: float) -> dict:
    """全部指标在这里独立重写，与 src/metrics.py 无共享代码。"""
    years = (
        __import__("datetime").date.fromisoformat(dates[-1])
        - __import__("datetime").date.fromisoformat(dates[0])
    ).days / 365.25

    equity = [initial] + navs
    rets = [equity[i] / equity[i - 1] - 1.0 for i in range(1, len(equity))]

    total = equity[-1] / equity[0] - 1.0
    ann = (1.0 + total) ** (1.0 / years) - 1.0
    vol = stdev(rets) * math.sqrt(len(rets) / years)
    sharpe = (ann - rf) / vol if vol > 0 else float("nan")

    peak = equity[0]
    mdd = 0.0
    for v in equity:
        peak = max(peak, v)
        mdd = max(mdd, (peak - v) / peak if peak > 0 else 0.0)

    calmar = ann / mdd if mdd > 0 else float("nan")
    return {"total_return": total, "ann_return": ann, "ann_vol": vol,
            "sharpe": sharpe, "mdd": mdd, "calmar": calmar}


def main() -> int:
    meta = json.loads((RESULTS / "run_meta.json").read_text(encoding="utf-8"))
    dates, prices = load_panel()
    initial = meta["initial_capital"]
    rf = meta["rf"]

    declared = {r["name"]: r for r in read_csv(RESULTS / "metrics.csv")}
    failures = 0

    print(f"复算 {len(declared)} 个组合，共 {len(dates)} 个交易日")
    print(f"{'组合':<12}{'净值最大误差':>14}{'总收益差':>14}{'夏普差':>12}{'回撤差':>12}  结果")

    for name in sorted(declared):
        trades_path = RESULTS / f"trades_{name}.csv"
        nav_path = RESULTS / f"nav_{name}.csv"
        if not trades_path.exists() or not nav_path.exists():
            print(f"{name:<12} 缺少 trades 或 nav 文件")
            failures += 1
            continue

        trades = read_csv(trades_path)
        declared_nav = [float(r["nav"]) for r in read_csv(nav_path)]
        replayed = replay(trades, dates, prices, initial)

        if len(declared_nav) != len(replayed):
            print(f"{name:<12} 净值长度不一致 {len(declared_nav)} vs {len(replayed)}")
            failures += 1
            continue

        max_nav_err = max(abs(a - b) for a, b in zip(declared_nav, replayed))
        max_nav_rel = max(abs(a - b) / max(1.0, abs(a))
                          for a, b in zip(declared_nav, replayed))

        # 校验成交价确实是当日面板价，防止"用了别的日子的价格"
        bad_price = 0
        for t in trades:
            p = prices.get(t["date"])
            if p is None or abs(p[t["asset"]] - float(t["price"])) > 1e-6:
                bad_price += 1

        mine = recompute_metrics(replayed, dates, initial, rf)
        d = declared[name]
        d_total = abs(mine["total_return"] - float(d["total_return"]))
        d_sharpe = abs(mine["sharpe"] - float(d["sharpe"]))
        d_mdd = abs(mine["mdd"] - float(d["mdd"]))

        ok = ((max_nav_err < NAV_TOL_ABS or max_nav_rel < NAV_TOL_REL)
              and bad_price == 0
              and d_total < METRIC_TOL and d_sharpe < 1e-6 and d_mdd < METRIC_TOL)
        if not ok:
            failures += 1
        print(f"{name:<12}{max_nav_rel:>14.2e}{d_total:>14.2e}"
              f"{d_sharpe:>12.2e}{d_mdd:>12.2e}  "
              f"{'通过' if ok else '失败'}"
              + (f"（{bad_price} 笔成交价异常）" if bad_price else ""))

    print()
    if failures:
        print(f"✗ {failures} 个组合未通过复算")
        return 1
    print("✓ 全部通过：净值、收益、夏普、回撤均可由 trades + panel 独立重算")
    return 0


if __name__ == "__main__":
    sys.exit(main())