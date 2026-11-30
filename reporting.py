"""
Raporty i metryki: winrate, profit factor, max drawdown, avg R, Sharpe.

Dodatkowo: suma opłat, expectancy na trade oraz ile z wypracowanego MFE
pozycje oddały (mfe_giveback_pct) — to pokazuje "chciwość" wyjść.
"""
import math
import logging
from typing import List, Dict

log = logging.getLogger("reporting")


def _trade_r(t: Dict) -> float:
    """R trade'a: pnl / ryzyko początkowe (initial_risk * size)."""
    risk = abs(float(t.get("initial_risk") or 0.0)) * abs(float(t.get("size") or 0.0))
    if risk <= 0:
        return 0.0
    return float(t.get("pnl") or 0.0) / risk


def compute_metrics(trades: List[Dict]) -> Dict:
    if not trades:
        return {"trades": 0, "fees": 0.0, "expectancy": 0.0, "avg_r": 0.0,
                "mfe_giveback_pct": 0.0}
    pnls = [float(t.get("pnl") or 0.0) for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    total = sum(pnls)
    winrate = len(wins) / len(pnls) if pnls else 0
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else float("inf")
    # max drawdown na podstawie skumulowanego PnL
    cum = 0
    peak = 0
    max_dd = 0
    for p in pnls:
        cum += p
        if cum > peak:
            peak = cum
        dd = peak - cum
        if dd > max_dd:
            max_dd = dd
    avg_win = (sum(wins) / len(wins)) if wins else 0
    avg_loss = (sum(losses) / len(losses)) if losses else 0
    rs = [_trade_r(t) for t in trades]
    avg_r = sum(rs) / len(rs) if any(abs(r) > 0 for r in rs) else 0.0
    fees = sum(float(t.get("fee") or 0.0) for t in trades)
    # ile oddaliśmy z MFE: dla trade'ów, które były na plusie
    givebacks = []
    for t in trades:
        mfe = float(t.get("mfe_r") or 0.0)
        if mfe >= 0.8:
            r = _trade_r(t)
            givebacks.append(max(0.0, (mfe - r) / mfe))
    mfe_giveback_pct = (sum(givebacks) / len(givebacks) * 100.0) if givebacks else 0.0
    # sharpe (uproszczony, bez rf)
    mean = total / len(pnls)
    var = sum((p - mean) ** 2 for p in pnls) / len(pnls)
    std = math.sqrt(var) if var > 0 else 1e-9
    sharpe = (mean / std) * math.sqrt(252) if std > 0 else 0
    return {
        "trades": len(pnls),
        "wins": len(wins),
        "losses": len(losses),
        "winrate": round(winrate * 100, 2),
        "total_pnl": round(total, 4),
        "gross_profit": round(gross_profit, 4),
        "gross_loss": round(gross_loss, 4),
        "profit_factor": round(profit_factor, 3) if profit_factor != float("inf") else "inf",
        "avg_win": round(avg_win, 4),
        "avg_loss": round(avg_loss, 4),
        "avg_r": round(avg_r, 3),
        "expectancy": round(total / len(pnls), 4),
        "fees": round(fees, 4),
        "mfe_giveback_pct": round(mfe_giveback_pct, 1),
        "max_drawdown": round(max_dd, 4),
        "sharpe": round(sharpe, 3),
    }


def format_report(metrics: Dict, equity: float, open_pos: int) -> str:
    lines = [
        "=" * 50,
        f"RAPORT  equity={equity:.2f} USDT  open={open_pos}",
        "-" * 50,
    ]
    for k, v in metrics.items():
        lines.append(f"{k:18s}: {v}")
    lines.append("=" * 50)
    return "\n".join(lines)
