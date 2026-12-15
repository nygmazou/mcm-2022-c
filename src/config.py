"""全局参数。所有可调常量集中在此，模块内不出现裸数字。

改动这里的任何一个值，都会改变回测结果，因此每一次改动都必须
同步更新 docs/REQUIREMENTS.md 的 §10 并单独提交。
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, replace
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

GOLD = "G"
BTC = "B"
CASH = "C"

CHECK_FREQS = ("weekly", "monthly")


@dataclass(frozen=True)
class Config:
    # 回测区间（含端点）
    start: dt.date = dt.date(2016, 9, 11)
    end: dt.date = dt.date(2021, 9, 10)

    # 资金与成本
    initial_capital: float = 1000.0
    fee_gold: float = 0.01
    fee_btc: float = 0.02

    # 信号
    lookback: int = 60          # 动量回看的观测数
    check_freq: str = "weekly"  # weekly = 每周最后一个观测

    # 风控
    dd_cap: float = 0.30        # 对外承诺的最大回撤（验收线）
    dd_trigger: float = 0.25    # 熔断拉闸点，只装在双动量上
    hard_stop: bool = False     # 触及 dd_cap 是否永久出局，默认关闭，见 NOTES §4.3

    # 评估
    rf: float = 0.0

    # 路径
    data_dir: Path = PROJECT_ROOT / "data"
    results_dir: Path = PROJECT_ROOT / "results"

    @property
    def fees(self) -> dict[str, float]:
        return {GOLD: self.fee_gold, BTC: self.fee_btc}

    @property
    def panel_csv(self) -> Path:
        return self.results_dir / "panel.csv"

    @property
    def quality_json(self) -> Path:
        return self.results_dir / "quality.json"

    def validate(self) -> None:
        if self.start >= self.end:
            raise ValueError(f"区间非法: {self.start} >= {self.end}")
        if self.initial_capital <= 0:
            raise ValueError("初始资金必须为正")
        for name, fee in (("fee_gold", self.fee_gold), ("fee_btc", self.fee_btc)):
            if not (0 <= fee < 1):
                raise ValueError(f"{name} 必须是 [0,1) 的比例，不是百分数")
        if self.lookback < 2:
            raise ValueError("回看窗口至少 2 个观测")
        if self.check_freq not in CHECK_FREQS:
            raise ValueError(f"未知检查频率 {self.check_freq}，可选 {CHECK_FREQS}")
        if not (0 < self.dd_trigger < self.dd_cap < 1):
            raise ValueError("必须满足 0 < 拉闸点 < 承诺上限 < 1")

    def with_overrides(self, **kwargs) -> "Config":
        cfg = replace(self, **kwargs)
        cfg.validate()
        return cfg


DEFAULT_CONFIG = Config()