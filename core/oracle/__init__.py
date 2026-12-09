"""Oracle: the forecast engine that checks itself (docs/prds/19-PRD-ORACLE.md).

panel     one daily grid per level from the warehouse, channel-agnostic, with as-of rules
model     the layered forecast (recency, shrinkage, calendar, fatigue, budget)
backtest  rolling-origin backtest, hill climb, honest ranges, ablation
budget    the budget curve learned from logged budget changes vs the rest of the pool
train     train, check, and promote only when a challenger wins
live      live forecasts, what-ifs, keep or cut, optimization bounds, the daily ledger
store     the Oracle's own database (outputs/oracle/oracle.duckdb)
creative  new-creative forecasts and concepts
"""
