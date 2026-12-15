"""主流程：数据 → 回测 → 指标 → 归因 → 落盘。

用法：
    python -m src.pipeline              # 全部跑一遍
    python -m src.pipeline --rf 0.01    # 换无风险利率
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from . import attribution, data, metrics, signals
from .backtest import BuyHold, Momentum, Result, Scheduled, run
from .config import BTC, CASH, DEFAULT_CONFIG, GOLD, Config

NO_FEE = {GOLD: 0.0, BTC: 0.0}


def build_results(panel: data.Panel, cfg: Config) -> dict[str, Result]:
    mom_g = signals.momentum(panel.gold, cfg.lookback)
    mom_b = signals.momentum(panel.btc, cfg.lookback)
    weekly = signals.check_flags(panel.days, cfg.check_freq)
    monthly = signals.check_flags(panel.days, "monthly")

    fees = cfg.fees
    out: dict[str, Result] = {}

    def add(name: str, policy, fee_map) -> None:
        out[name] = run(panel, policy, fee_map, cfg.initial_capital, name)

    # 基准：买入持有
    for tag, fee_map in (("gross", NO_FEE), ("net", fees)):
        add(f"B1_{tag}", BuyHold(1.0, 0.0), fee_map)     # 全金
        add(f"B2_{tag}", BuyHold(0.0, 1.0), fee_map)     # 全币

    # 基准：50/50 月度再平衡（只有净口径，毛口径没有实际意义）
    add("B3_net", Scheduled(0.5, 0.5, monthly), fees)

    # S1 简单动量：只有相对动量，永远满仓
    for tag, fee_map in (("gross", NO_FEE), ("net", fees)):
        add(f"S1_{tag}", Momentum("simple", mom_g, mom_b, weekly,
                                  signals.simple_target), fee_map)

    # S2 双动量：相对 + 绝对，装软熔断
    for tag, fee_map in (("gross", NO_FEE), ("net", fees)):
        add(f"S2_{tag}", Momentum("dual", mom_g, mom_b, weekly,
                                  signals.dual_target,
                                  fuse=cfg.dd_trigger,
                                  dd_cap=cfg.dd_cap if cfg.hard_stop else None),
            fee_map)

    # S2n 双动量不装熔断：只为量化"熔断到底帮了忙还是帮了倒忙"
    for tag, fee_map in (("gross", NO_FEE), ("net", fees)):
        add(f"S2n_{tag}", Momentum("dual", mom_g, mom_b, weekly,
                                   signals.dual_target), fee_map)

    return out


def write_nav(result: Result, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["date", "nav"])
        for i, day in enumerate(result.dates):
            w.writerow([day.isoformat(), f"{result.equity[i + 1]:.10f}"])


def write_trades(result: Result, path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["date", "asset", "side", "units", "price",
                    "notional", "fee", "reason"])
        for t in result.trades:
            w.writerow(t.as_row())


def write_metrics(rows: list[dict], path: Path) -> None:
    cols = [k for k, _ in metrics.HEADERS]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(cols)
        for r in rows:
            w.writerow([r[c] if isinstance(r[c], str) else f"{r[c]:.10f}"
                        for c in cols])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.pipeline")
    parser.add_argument("--rf", type=float, default=None,
                        help="无风险利率，默认取 config 里的 0")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    cfg = DEFAULT_CONFIG
    if args.rf is not None:
        cfg = cfg.with_overrides(rf=args.rf)
    cfg.validate()

    # ---- 数据 ----
    panel, report = data.build_panel(cfg)
    cfg.results_dir.mkdir(parents=True, exist_ok=True)
    data.write_panel(panel, cfg.panel_csv)
    data.write_quality(report, cfg.quality_json)

    years = metrics.years_between(panel.days[0], panel.days[-1])
    # 运行元数据：verify.py 只靠它 + panel + trades 就能完整重算
    meta = {
        "initial_capital": cfg.initial_capital,
        "fee_gold": cfg.fee_gold,
        "fee_btc": cfg.fee_btc,
        "rf": cfg.rf,
        "lookback": cfg.lookback,
        "check_freq": cfg.check_freq,
        "dd_trigger": cfg.dd_trigger,
        "dd_cap": cfg.dd_cap,
        "hard_stop": cfg.hard_stop,
        "start": panel.days[0].isoformat(),
        "end": panel.days[-1].isoformat(),
        "years": years,
        "rows": len(panel),
    }
    (cfg.results_dir / "run_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.quiet:
        cal = report["calendar"]
        print(f"[data] 交易日 {len(panel)}  区间 {panel.days[0]} ~ {panel.days[-1]}"
              f"  ({years:.3f} 年)")
        print(f"[data] 观测间隔中位数 {cal['median_span_days']} 天，"
              f"跨多日 {cal['multi_day_spans']} 根，最长 {cal['max_span_days']} 天")
        print(f"[data] 黄金空价格行 {report['inputs']['gold']['empty_value_days']} 个"
              f"（已显式记账，未插值）")

    # ---- 回测 ----
    results = build_results(panel, cfg)
    for name, res in results.items():
        write_nav(res, cfg.results_dir / f"nav_{name}.csv")
        write_trades(res, cfg.results_dir / f"trades_{name}.csv")

    # ---- 指标 ----
    row_map = {name: metrics.compute(res, cfg.rf, years)
               for name, res in results.items()}
    ordered = [row_map[k] for k in results]
    write_metrics(ordered, cfg.results_dir / "metrics.csv")

    if not args.quiet:
        print()
        print(metrics.table(ordered))

    # ---- 归因 ----
    attr = attribution.decompose(row_map)
    (cfg.results_dir / "attribution.txt").write_text(
        attribution.render(attr), encoding="utf-8")
    with open(cfg.results_dir / "attribution.csv", "w", newline="",
              encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["item", "value"])
        for k, v in attr.items():
            w.writerow([k, v if isinstance(v, str) else f"{v:.12f}"])

    if not args.quiet:
        print()
        print(attribution.render(attr))

    # ---- 自查：熔断是否守住承诺上限 ----
    s2 = row_map["S2_net"]
    if s2["mdd"] > cfg.dd_cap:
        print(f"\n[警告] S2 最大回撤 {s2['mdd']:.2%} 超过承诺上限 {cfg.dd_cap:.0%}")
    elif not args.quiet:
        print(f"\n[检查] S2 最大回撤 {s2['mdd']:.2%} ≤ 承诺上限 "
              f"{cfg.dd_cap:.0%}，熔断触发 {s2['fuse_triggers']} 次")

    return 0


if __name__ == "__main__":
    sys.exit(main())