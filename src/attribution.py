"""四层归因。

最初设计的是三层（相对动量 / 绝对动量 / 成本），实际跑完发现三层分不开：
S2 同时装了绝对动量和熔断，两者被算成一笔，无法回答「熔断到底帮了忙没有」。
因此拆成四项，每一项对应一个可以单独开关的机制：

    Δ_rel  = ln(S1毛)  − ln(B2毛)      相对动量：在两资产间选强的
    Δ_abs  = ln(S2n毛) − ln(S1毛)      绝对动量：敢空仓（S2n = 双动量，不装熔断）
    Δ_fuse = ln(S2毛)  − ln(S2n毛)     熔断：触及 25% 就清仓
    Δ_cost = ln(S2净)  − ln(S2毛)      手续费

    ln(S2净) − ln(B2毛) = Δ_rel + Δ_abs + Δ_fuse + Δ_cost

用对数收益的理由：区间内比特币涨 76 倍，百分比相减会出现
「-988% 的贡献」这种既正确又读不懂的数字；对数可加，且能直接换回倍数。
"""
from __future__ import annotations

import math

TOL = 1e-9


def _log_total(total_return: float) -> float:
    growth = 1.0 + total_return
    if growth <= 0:
        return float("-inf")
    return math.log(growth)


def decompose(m: dict[str, dict]) -> dict:
    try:
        b2g = _log_total(m["B2_gross"]["total_return"])
        s1g = _log_total(m["S1_gross"]["total_return"])
        s2ng = _log_total(m["S2n_gross"]["total_return"])
        s2g = _log_total(m["S2_gross"]["total_return"])
        s2n = _log_total(m["S2_net"]["total_return"])
    except KeyError as exc:
        raise KeyError(f"归因缺少组合 {exc}") from exc

    rel = s1g - b2g
    absolute = s2ng - s1g
    fuse = s2g - s2ng
    cost = s2n - s2g
    net = s2n - b2g
    residual = net - (rel + absolute + fuse + cost)

    return {
        "benchmark": "B2（全仓比特币，零费率）",
        "rel_log": rel,
        "abs_log": absolute,
        "fuse_log": fuse,
        "cost_log": cost,
        "net_log": net,
        "residual": residual,
        "closes": abs(residual) < TOL,
    }


def render(a: dict) -> str:
    def line(label: str, log_v: float) -> str:
        mult = math.exp(log_v)
        return f"{label:<30}{mult:>8.3f}×    (对数 {log_v:+.4f})"

    lines = [
        f"基准：{a['benchmark']}",
        "",
        "各项为「乘数」：1.000 表示不改变结果，0.870 表示只剩 87%。",
        "可加性在对数上成立，四行相乘即最后一行。",
        "",
        line("相对动量（S1 ÷ B2）", a["rel_log"]),
        line("绝对动量（S2n ÷ S1）", a["abs_log"]),
        line("熔断（S2 ÷ S2n）", a["fuse_log"]),
        line("手续费（S2净 ÷ S2毛）", a["cost_log"]),
        "-" * 62,
        line("合计（S2净 ÷ B2毛）", a["net_log"]),
        "",
        f"归因残差 {a['residual']:.3e}  "
        f"{'✓ 闭合' if a['closes'] else '✗ 未闭合'}",
    ]
    return "\n".join(lines)