"""Test-wide settings: no test ever calls a real model to write copy (core/engine/ai_writer.py).

Tests that cover AI writing inject writer= / checker= callables instead."""

import os

os.environ.setdefault("ECOMOS_AI_OFF", "1")
