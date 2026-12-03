"""The always-on layer: an event inbox, timers, one worker, an outbox to the owner, and the agent's own memory.

    python -m core.alwayson init    <brand>           memory folder + the pack's default timers (always_on.yaml)
    python -m core.alwayson tick    <brand>           one pass (due timers -> events -> runs -> outbox), then exit:
                                                      for Task Scheduler, cron, launchd or a cloud scheduled job
    python -m core.alwayson serve   <brand> [--port 8790]   the same loop, kept running, with POST /events
    python -m core.alwayson status  <brand>           counts, next timer, last runs
    python -m core.alwayson waiting <brand>           timers, deferred events and undelivered messages
    python -m core.alwayson cancel  <brand> t3|e12|m7 cancel one of them (the record stays, marked cancelled)
    python -m core.alwayson say     <brand> "text"    put a question for the agent in the inbox
    python -m core.alwayson remember <brand> "text"   save a note to memory/notes
    python -m core.alwayson timer   <brand> <kind> --repeat daily --at 07:00 | --in 2h  [--note ...] [--name ...]
    python -m core.alwayson install <brand> [--every 5|15|30|60]   print the scheduler command (default 15 min); on
                                                  Windows also writes a hidden launcher and install_always_on.ps1 (at
                                                  log-on + every N min, on battery too); it installs nothing itself
    python -m core.alwayson feedback <brand> <kind> useful|not   teach the interrupt gate which findings are worth a ping
    python -m core.alwayson digest  <brand>           send what the gate kept back, now

What makes it proactive (all in this folder): watchers.py (code checks every 15 min) -> signals -> observer.py
(Claude looks on its own, read-only, builds on memory/progress) -> gate.py (ping now or the evening digest).

Design notes, install and knobs: docs/ALWAYS_ON.md.
"""
