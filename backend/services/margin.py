"""One margin for a catalogue item, everywhere it is shown (owner decision, group 5 bug 6).

margin % = (sell price − unit cost) / sell price × 100, one decimal.
Unit cost is the moving average cost; a product never bought in (no average yet) falls back to
its cost price. No sell price means no margin (None), never 0 or a markup on cost.
The job / line guard (routers/pricing.py) and the profit reports use the same shape: profit
divided by what the customer pays.
"""
from typing import Optional


def unit_margin_pct(sell_price, avg_cost=None, cost_price=None) -> Optional[float]:
    sell = float(sell_price or 0)
    if sell <= 0:
        return None
    cost = float(avg_cost or 0) or float(cost_price or 0)
    return round((sell - cost) / sell * 100, 1)
