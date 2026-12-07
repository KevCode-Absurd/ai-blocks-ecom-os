"""Run TLC model checker on every Golden Path TLA+ spec and its broken config (ADR-005).

Every valid `.cfg` MUST pass TLC with 0 invariant violations.
Every `_broken.cfg` MUST fail TLC with an invariant violation (proving the spec catches bugs).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
REGISTRY = REPO / "specs" / "registry.json"
DEFAULT_JAR = REPO / "tools" / "tla" / "tla2tools.jar"


def find_java() -> str:
    """Locate a Java executable from TLC_JAVA, JAVA_HOME, or PATH."""
    for env_key in ("TLC_JAVA", "JAVA_HOME"):
        val = os.environ.get(env_key, "").strip()
        if not val:
            continue
        p = Path(val)
        if p.is_file():
            return str(p)
        exe = p / "bin" / ("java.exe" if os.name == "nt" else "java")
        if exe.is_file():
            return str(exe)
    on_path = shutil.which("java")
    if on_path:
        return on_path
    raise RuntimeError(
        "Java runtime not found for TLC. Fix: install OpenJDK 17+ or set TLC_JAVA=/path/to/java."
    )


def run_tlc(java_bin: str, jar: Path, spec: Path, cfg: Path) -> tuple[int, str]:
    """Invoke TLC in an isolated temp metadata directory and return (exit_code, output)."""
    with tempfile.TemporaryDirectory(prefix="tlc_") as tmp:
        cmd = [
            java_bin,
            "-XX:+UseParallelGC",
            "-cp",
            str(jar),
            "tlc2.TLC",
            "-deadlock",
            "-cleanup",
            "-workers",
            "1",
            "-metadir",
            tmp,
            "-config",
            str(cfg),
            str(spec),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
        return proc.returncode, (proc.stdout or "") + "\n" + (proc.stderr or "")


def verify_paths(path_ids: set[str] | None = None) -> int:
    data = json.loads(REGISTRY.read_text(encoding="utf-8"))
    if not DEFAULT_JAR.is_file():
        print(
            f"ERROR: Missing {DEFAULT_JAR}. Fix: download tla2tools.jar to tools/tla/tla2tools.jar.",
            file=sys.stderr,
        )
        return 2
    java_bin = find_java()
    failures: list[str] = []
    checked = 0

    for entry in data["paths"]:
        pid = str(entry["id"])
        if path_ids and pid not in path_ids:
            continue
        spec = REPO / str(entry["tla_spec"])
        good_cfg = REPO / str(entry["tla_cfg"])
        broken_cfg = REPO / str(entry["tla_broken_cfg"])

        rc_good, out_good = run_tlc(java_bin, DEFAULT_JAR, spec, good_cfg)
        if rc_good != 0 or "No error has been found" not in out_good:
            failures.append(
                f"{pid} GOOD SPEC FAILED ({spec.name}): fix invariant or state transition.\n"
                + out_good[-800:]
            )
        else:
            print(f"[PASS] {pid} valid spec verified: {spec.name}")

        rc_bad, out_bad = run_tlc(java_bin, DEFAULT_JAR, spec, broken_cfg)
        if rc_bad == 0 or "Invariant Safety is violated" not in out_bad:
            failures.append(
                f"{pid} BROKEN CONFIG DID NOT FAIL ({broken_cfg.name}): "
                "spec failed to catch injected bug! Strengthen Safety invariant."
            )
        else:
            print(f"[PASS] {pid} broken config caught bug as required: {broken_cfg.name}")
        checked += 1

    if failures:
        print("\n=== TLA+ VERIFICATION FAILED ===", file=sys.stderr)
        for msg in failures:
            print(msg, file=sys.stderr)
        return 1
    print(f"\nVerified {checked} Golden Path specs ({checked * 2} TLC runs: {checked} PASS, {checked} BROKEN-CAUGHT).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify Golden Path TLA+ specs and negative broken configs.")
    parser.add_argument("--paths", nargs="*", help="Optional subset of Golden Path IDs (e.g. GP-1 GP-3)")
    args = parser.parse_args(argv)
    wanted = {p.upper() for p in args.paths} if args.paths else None
    return verify_paths(wanted)


if __name__ == "__main__":
    raise SystemExit(main())
