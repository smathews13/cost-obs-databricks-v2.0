#!/usr/bin/env python3
"""Run a command with a wall-clock timeout and whole-process-tree cleanup."""

from __future__ import annotations

import argparse
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HEARTBEAT_SECONDS = 30.0
TERMINATE_GRACE_SECONDS = 5.0


def _signal_tree(process: subprocess.Popen[bytes], sig: int) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(process.pid, sig)
        elif sig == signal.SIGTERM:
            process.terminate()
        else:
            process.kill()
    except ProcessLookupError:
        pass


def _stop_tree(process: subprocess.Popen[bytes]) -> None:
    _signal_tree(process, signal.SIGTERM)
    try:
        process.wait(timeout=TERMINATE_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        _signal_tree(process, signal.SIGKILL)
        process.wait()


def run(command: list[str], timeout_seconds: float) -> int:
    if not command or timeout_seconds <= 0:
        raise ValueError("A command and a positive timeout are required.")

    rendered = shlex.join(command)
    started = time.monotonic()
    deadline = started + timeout_seconds
    next_heartbeat = started + HEARTBEAT_SECONDS
    print(f"[INFO] Starting (timeout {timeout_seconds:g}s): {rendered}", flush=True)
    process = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        start_new_session=os.name == "posix",
    )
    interrupted: int | None = None

    def handle_signal(signum: int, _frame: object) -> None:
        nonlocal interrupted
        interrupted = signum

    handled = (signal.SIGINT, signal.SIGTERM)
    previous = {sig: signal.signal(sig, handle_signal) for sig in handled}
    try:
        while True:
            return_code = process.poll()
            now = time.monotonic()
            if return_code is not None:
                stream = sys.stdout if return_code == 0 else sys.stderr
                label = "OK" if return_code == 0 else "ERROR"
                print(
                    f"[{label}] Finished in {now - started:.1f}s "
                    f"(exit {return_code}): {rendered}",
                    file=stream,
                    flush=True,
                )
                return return_code
            if interrupted is not None:
                print(
                    f"[ERROR] Interrupted; terminating process tree: {rendered}",
                    file=sys.stderr,
                    flush=True,
                )
                _stop_tree(process)
                return 128 + interrupted
            if now >= deadline:
                print(
                    f"[ERROR] Timed out after {timeout_seconds:g}s; "
                    f"terminating process tree: {rendered}",
                    file=sys.stderr,
                    flush=True,
                )
                _stop_tree(process)
                return 124
            if now >= next_heartbeat:
                print(f"[INFO] Still running: {rendered}", flush=True)
                next_heartbeat = now + HEARTBEAT_SECONDS
            time.sleep(min(0.1, max(0.0, deadline - now)))
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        if process.poll() is None:
            _stop_tree(process)


def _is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    if os.name != "posix":
        return True
    state = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)],
        check=False,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return bool(state) and not state.startswith("Z")


def self_test() -> int:
    if os.name != "posix":
        print("[ERROR] Process cleanup self-test requires POSIX.", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="release-timeout-test.") as directory:
        pid_file = Path(directory) / "pids"
        child = "import time; time.sleep(60)"
        target = (
            "import os,pathlib,subprocess,sys,time;"
            f"p=subprocess.Popen([sys.executable,'-c',{child!r}]);"
            f"pathlib.Path({str(pid_file)!r}).write_text(f'{{os.getpid()}} {{p.pid}}');"
            "time.sleep(60)"
        )
        result = subprocess.run(
            [sys.executable, __file__, "1", sys.executable, "-c", target],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode != 124 or not pid_file.exists():
            sys.stdout.write(result.stdout)
            sys.stderr.write(result.stderr)
            return 1
        pids = [int(value) for value in pid_file.read_text().split()]
        deadline = time.monotonic() + 2
        while any(_is_alive(pid) for pid in pids) and time.monotonic() < deadline:
            time.sleep(0.05)
        leaked = [pid for pid in pids if _is_alive(pid)]
        if leaked:
            print(f"[ERROR] Leaked process(es): {leaked}", file=sys.stderr)
            return 1
    print("[OK] Timeout process-tree cleanup passed.")
    return 0


def main() -> int:
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    parser = argparse.ArgumentParser()
    parser.add_argument("timeout_seconds", type=float)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    return run(args.command, args.timeout_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
