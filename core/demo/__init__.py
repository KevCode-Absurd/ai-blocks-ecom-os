"""Demo brands: a seeded generator that writes the same raw files the real connectors write, so the real pipeline
(core.connect.sync, the engines, the console) can be seen end to end on a brand with no live accounts.

Every brand fact lives in clients/<brand>/demo_spec.yaml. Nothing here names a real brand. Every number the generator
writes is made up and the console says so (workspace.yaml demo: true).

    python -m core.demo build clients/<brand> [--no-sync] [--today YYYY-MM-DD]
"""
