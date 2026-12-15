"""数据层：加载 → 清洗 → 对齐 → 质量报告。

只用标准库。理由：硬约束要求第三方脚本能复算，零依赖最省审计成本。

对齐口径为 intersection：只保留两侧都有原生报价的日期。
这样每个成交价都是真实的，不存在"用填充价成交"的作弊空间。
代价是 262 根收益跨了多个自然日（最长 6 天），所有按观测计数的窗口
（如 60 观测动量）在自然日上并不等长，这一点必须写进文档。
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from .config import BTC, CASH, GOLD, Config

GOLD_FILE = "LBMA-GOLD.csv"
GOLD_COL = "USD (PM)"
BTC_FILE = "BCHAIN-MKPRU.csv"
BTC_COL = "Value"
DATE_FMT = "%m/%d/%y"       # 原始数据形如 9/12/16


@dataclass
class RawSeries:
    name: str
    path: Path
    sha256: str
    days: list[dt.date] = field(default_factory=list)
    values: list[float] = field(default_factory=list)
    empty_value_days: list[dt.date] = field(default_factory=list)
    unparsable: list[tuple[int, str]] = field(default_factory=list)
    duplicate_days: list[dt.date] = field(default_factory=list)
    sorted_ascending: bool = True

    @property
    def n(self) -> int:
        return len(self.days)


@dataclass
class Panel:
    days: list[dt.date]
    gold: list[float]
    btc: list[float]
    gold_native: list[bool]
    btc_native: list[bool]

    def __len__(self) -> int:
        return len(self.days)

    def price(self, asset: str, i: int) -> float:
        if asset == GOLD:
            return self.gold[i]
        if asset == BTC:
            return self.btc[i]
        raise KeyError(asset)

    def spans(self) -> list[int]:
        """相邻观测相隔的自然日数，首项为 1。"""
        out = [1]
        for prev, cur in zip(self.days, self.days[1:]):
            out.append((cur - prev).days)
        return out


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_series(path: Path, col: str, name: str) -> RawSeries:
    if not path.exists():
        raise FileNotFoundError(f"找不到数据文件 {path}")
    series = RawSeries(name=name, path=path, sha256=sha256_of(path))
    raw: list[tuple[dt.date, float]] = []

    # newline="" 交给 csv 模块处理换行，数据是 CRLF 也能正确解析
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None or col not in reader.fieldnames:
            raise ValueError(f"{path.name} 缺少列 {col!r}，实际列 {reader.fieldnames}")
        for lineno, rec in enumerate(reader, start=2):
            d_raw = (rec.get("Date") or "").strip()
            if not d_raw:
                series.unparsable.append((lineno, "空日期"))
                continue
            try:
                day = dt.datetime.strptime(d_raw, DATE_FMT).date()
            except ValueError:
                series.unparsable.append((lineno, f"日期无法解析 {d_raw!r}"))
                continue

            v_raw = rec.get(col)
            v_raw = "" if v_raw is None else v_raw.strip()
            if v_raw == "":
                # 有日期无价格：显式记账，绝不当作 0 或静默跳过
                series.empty_value_days.append(day)
                continue
            try:
                value = float(v_raw)
            except ValueError:
                series.unparsable.append((lineno, f"价格无法解析 {v_raw!r}"))
                continue
            if not math.isfinite(value) or value <= 0:
                series.unparsable.append((lineno, f"非正或非有限价格 {v_raw!r}"))
                continue
            raw.append((day, value))

    series.sorted_ascending = all(a[0] < b[0] for a, b in zip(raw, raw[1:]))
    raw.sort(key=lambda x: x[0])

    seen: set[dt.date] = set()
    for day, value in raw:
        if day in seen:
            series.duplicate_days.append(day)
            continue
        seen.add(day)
        series.days.append(day)
        series.values.append(value)

    if not series.days:
        raise ValueError(f"{path.name} 未解析出任何有效数据")
    return series


def align_intersection(gold: RawSeries, btc: RawSeries,
                       start: dt.date, end: dt.date) -> Panel:
    g = dict(zip(gold.days, gold.values))
    b = dict(zip(btc.days, btc.values))
    days = sorted(set(g) & set(b))
    days = [d for d in days if start <= d <= end]
    if not days:
        raise ValueError("对齐后没有交易日，检查区间与文件")

    return Panel(
        days=days,
        gold=[g[d] for d in days],
        btc=[b[d] for d in days],
        gold_native=[True] * len(days),
        btc_native=[True] * len(days),
    )


def _stdev(xs: list[float]) -> float:
    n = len(xs)
    if n < 2:
        return float("nan")
    mu = sum(xs) / n
    return math.sqrt(sum((x - mu) ** 2 for x in xs) / (n - 1))


def quality_report(panel: Panel, gold: RawSeries, btc: RawSeries,
                   cfg: Config) -> dict:
    spans = panel.spans()
    years = (panel.days[-1] - panel.days[0]).days / 365.25
    n = len(panel)

    def block(prices: list[float]) -> dict:
        rets = [b / a - 1.0 for a, b in zip(prices, prices[1:])]
        return {
            "vol_ann": _stdev(rets) * math.sqrt(len(rets) / years),
            "total_return": prices[-1] / prices[0] - 1.0,
        }

    span_hist: dict[str, int] = {}
    for s in spans:
        span_hist[str(s)] = span_hist.get(str(s), 0) + 1

    return {
        "window": {
            "start": cfg.start.isoformat(),
            "end": cfg.end.isoformat(),
            "years": years,
        },
        "rows": n,
        "rows_per_year": n / years,
        "inputs": {
            "gold": {
                "file": gold.path.name,
                "sha256": gold.sha256,
                "rows": gold.n,
                "empty_value_days": len(gold.empty_value_days),
                "empty_value_dates": [d.isoformat() for d in gold.empty_value_days],
                "unparsable": gold.unparsable,
                "duplicates": len(gold.duplicate_days),
                "sorted_ascending": gold.sorted_ascending,
                "first": gold.days[0].isoformat(),
                "last": gold.days[-1].isoformat(),
            },
            "btc": {
                "file": btc.path.name,
                "sha256": btc.sha256,
                "rows": btc.n,
                "empty_value_days": len(btc.empty_value_days),
                "unparsable": btc.unparsable,
                "duplicates": len(btc.duplicate_days),
                "sorted_ascending": btc.sorted_ascending,
                "first": btc.days[0].isoformat(),
                "last": btc.days[-1].isoformat(),
            },
        },
        "calendar": {
            "median_span_days": sorted(spans)[n // 2],
            "max_span_days": max(spans),
            "multi_day_spans": sum(1 for s in spans if s > 1),
            "span_hist": span_hist,
        },
        "gold": block(panel.gold),
        "btc": block(panel.btc),
        "coverage": {
            "gold_quoted_days": len(gold.days),
            "btc_quoted_days": len(btc.days),
            "intersection_days": n,
        },
    }


def build_panel(cfg: Config) -> tuple[Panel, dict]:
    gold = load_series(cfg.data_dir / GOLD_FILE, GOLD_COL, GOLD)
    btc = load_series(cfg.data_dir / BTC_FILE, BTC_COL, BTC)
    panel = align_intersection(gold, btc, cfg.start, cfg.end)
    return panel, quality_report(panel, gold, btc, cfg)


def write_panel(panel: Panel, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["date", "gold", "btc", "gold_native", "btc_native"])
        for i, day in enumerate(panel.days):
            w.writerow([
                day.isoformat(),
                f"{panel.gold[i]:.6f}",
                f"{panel.btc[i]:.6f}",
                int(panel.gold_native[i]),
                int(panel.btc_native[i]),
            ])


def write_quality(report: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")