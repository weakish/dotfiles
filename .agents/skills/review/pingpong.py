#!/usr/bin/env python3
"""Ping-pong bare-`t` reviews between two headless agents, without Herdr.

Run from the repo to review:  python3 <skill-dir>/pingpong.py

Config lives in pair.json next to this script (tracked in git) —
two agent entries (each either an argv list or a scheduled UTC object with
"default" and "peak" fields) whose final argument is the
`use the review skill: t` prompt, plus max_passes, timeout_seconds, an
optional soft_blacklist, and an optional worktree mode ("clean" default,
"cow", or "none"). Pass `--resolve-pair` to print the currently active pair
as JSON without running a review.
A soft_blacklist match is a warning; the driver continues.

Alternates agent A/B, starting with A, for up to max_passes passes.
Each pass runs with REVIEW_T_HEADLESS=1 so it ends its turn after the
bare-`t` flow (report, fix, amend) instead of attempting a Herdr handoff.
Refuses to start under REVIEW_T_HEADLESS=1 so a pass cannot spawn a
nested driver.
The driver stops early when a pass output reports no tree findings, and
also stops (exit code 2) when a pass asks for a user decision, including
when the temp worktree is retained. On that stop, if the temp worktree
was removed, verified amends are landed the same way as a clean finish
so a rerun does not drop them. The invoking agent then lands a saved tip
before relaying the questions to the human, applies the answers
out-of-band, and reruns. Exits nonzero if an agent fails, times out,
output cannot be drained after process-group cleanup, worktree cleanup
fails, or the pass limit is reached without a clean report. Prints the
hash chain from the reviewed tip to the final tip.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, NamedTuple

WorktreeMode = Literal["clean", "cow", "none"]
WORKTREE_MODES: tuple[WorktreeMode, ...] = ("clean", "cow", "none")
WEEKDAY_NAMES: dict[str, int] = {
    "mon": 0,
    "tue": 1,
    "wed": 2,
    "thu": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
}
ALL_WEEKDAYS: frozenset[int] = frozenset(WEEKDAY_NAMES.values())
HHMM_RE = re.compile(r"([0-9]{2}):([0-9]{2})")

SCRIPT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = SCRIPT_DIR / "pair.json"
REVIEW_T_PROMPT = "use the review skill: t"


def stop_marker_line_re(phrase: str) -> re.Pattern[str]:
    # Tolerate indentation, a Markdown list marker, and trailing spaces.
    return re.compile(rf"(?m)^[ \t]*(?:[-*+][ \t]+)?{re.escape(phrase)}\.[ \t]*$")


# Contract with SKILL.md: clean bare-`t` passes print the literal `No tree
# findings`, and passes that need a product/design choice print the literal
# `Need user decision.` (see "Report, then fix"); keep both in sync.
NO_TREE_FINDINGS_RE = stop_marker_line_re("No tree findings")
NEED_USER_DECISION_RE = stop_marker_line_re("Need user decision")


class PeakWindow(NamedTuple):
    """Half-open [start_minutes, end_minutes) UTC window; wraps when start > end."""

    start_minutes: int
    end_minutes: int


class SoftBlacklistEntry(NamedTuple):
    """One warn-only blacklist entry: agent plus optional model and reason."""

    agent: str
    model: str  # "" matches any model for the agent
    reason: str


class AgentPair(NamedTuple):
    """Resolved agent pair plus its run limits."""

    agents: list[list[str]]
    slot_variants: list[str | None]
    resolved_utc: datetime
    max_passes: int
    timeout_seconds: int
    soft_blacklist: list[SoftBlacklistEntry]
    worktree: WorktreeMode


class PingpongError(Exception):
    """Error raised when a ping-pong run cannot proceed."""


def _validate_agent_argv(argv: object, context: str) -> list[str]:
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(part, str) and part for part in argv)
    ):
        raise PingpongError(f"pair.json: {context} must be a non-empty argv list")
    if argv[-1] != REVIEW_T_PROMPT:
        raise PingpongError(f"pair.json: {context} must end with {REVIEW_T_PROMPT!r}")
    return list(argv)


def _parse_utc_hhmm(value: object, context: str, *, allow_24: bool) -> int:
    if not isinstance(value, str):
        raise PingpongError(f"pair.json: {context} must be an 'HH:MM' UTC string")
    match = HHMM_RE.fullmatch(value)
    if match is None:
        raise PingpongError(f"pair.json: {context} must be an 'HH:MM' UTC string")
    hour, minute = int(match.group(1)), int(match.group(2))
    if allow_24 and hour == 24 and minute == 0:
        return 24 * 60
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise PingpongError(f"pair.json: {context} has invalid UTC time {value!r}")
    return hour * 60 + minute


def _parse_peak_days(raw_days: object, context: str) -> frozenset[int]:
    if not isinstance(raw_days, list) or not raw_days:
        raise PingpongError(
            f"pair.json: {context} must be a non-empty list of weekday names"
        )
    days: set[int] = set()
    for item in raw_days:
        if not isinstance(item, str) or item.lower() not in WEEKDAY_NAMES:
            raise PingpongError(
                f"pair.json: {context} contains invalid weekday {item!r} "
                f"(expected one of {', '.join(WEEKDAY_NAMES)})"
            )
        days.add(WEEKDAY_NAMES[item.lower()])
    return frozenset(days)


def _parse_peak_windows(raw_windows: object, context: str) -> list[PeakWindow]:
    if not isinstance(raw_windows, list) or not raw_windows:
        raise PingpongError(
            f"pair.json: {context} must be a non-empty list of [start, end] pairs"
        )
    windows: list[PeakWindow] = []
    for index, raw_window in enumerate(raw_windows):
        window_ctx = f"{context}[{index}]"
        if not isinstance(raw_window, list) or len(raw_window) != 2:
            raise PingpongError(f"pair.json: {window_ctx} must be a [start, end] pair")
        start = _parse_utc_hhmm(raw_window[0], f"{window_ctx}[0]", allow_24=False)
        end = _parse_utc_hhmm(raw_window[1], f"{window_ctx}[1]", allow_24=True)
        if start == end:
            raise PingpongError(
                f"pair.json: {window_ctx} start and end cannot be identical"
            )
        windows.append(PeakWindow(start, end))
    return windows


def _is_peak_window_active(
    now_utc: datetime, days: frozenset[int], windows: list[PeakWindow]
) -> bool:
    minute_of_day = now_utc.hour * 60 + now_utc.minute
    weekday = now_utc.weekday()
    previous_weekday = (weekday - 1) % 7
    for start, end in windows:
        if start < end:
            if weekday in days and start <= minute_of_day < end:
                return True
        else:
            if (weekday in days and minute_of_day >= start) or (
                previous_weekday in days and minute_of_day < end
            ):
                return True
    return False


def _resolve_agent_slot(
    raw_slot: object, index: int, now_utc: datetime
) -> tuple[list[str], str | None]:
    context = f"agents[{index}]"
    if isinstance(raw_slot, list):
        return _validate_agent_argv(raw_slot, context), None
    if not isinstance(raw_slot, dict):
        raise PingpongError(
            f"pair.json: {context} must be an argv list or a scheduled object "
            "with 'default' and 'peak'"
        )
    unknown_slot_keys = set(raw_slot) - {"default", "peak"}
    if unknown_slot_keys:
        raise PingpongError(
            f"pair.json: {context} has unknown key(s): "
            f"{', '.join(sorted(unknown_slot_keys))}"
        )
    if "default" not in raw_slot or "peak" not in raw_slot:
        raise PingpongError(
            f"pair.json: {context} scheduled object requires 'default' and 'peak'"
        )
    default_argv = _validate_agent_argv(raw_slot["default"], f"{context}.default")
    raw_peak = raw_slot["peak"]
    if not isinstance(raw_peak, dict):
        raise PingpongError(f"pair.json: {context}.peak must be a JSON object")
    unknown_peak_keys = set(raw_peak) - {"windows", "argv", "days"}
    if unknown_peak_keys:
        raise PingpongError(
            f"pair.json: {context}.peak has unknown key(s): "
            f"{', '.join(sorted(unknown_peak_keys))}"
        )
    if "windows" not in raw_peak or "argv" not in raw_peak:
        raise PingpongError(f"pair.json: {context}.peak requires 'windows' and 'argv'")
    peak_argv = _validate_agent_argv(raw_peak["argv"], f"{context}.peak.argv")
    windows = _parse_peak_windows(raw_peak["windows"], f"{context}.peak.windows")
    days = (
        _parse_peak_days(raw_peak["days"], f"{context}.peak.days")
        if "days" in raw_peak
        else ALL_WEEKDAYS
    )
    if _is_peak_window_active(now_utc, days, windows):
        return peak_argv, "peak"
    return default_argv, "off-peak"


def load_agent_pair(config_path: Path, now: datetime | None = None) -> AgentPair:
    if not config_path.exists():
        raise PingpongError(
            f"pair.json not found at {config_path} (see the "
            "Headless ping-pong section of SKILL.md)"
        )
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise PingpongError(f"pair.json is not valid JSON: {error}") from error
    if not isinstance(config, dict):
        raise PingpongError("pair.json must contain a JSON object")
    raw_agents = config.get("agents")
    if not isinstance(raw_agents, list) or len(raw_agents) != 2:
        raise PingpongError("pair.json: 'agents' must be a list of two entries")
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    agents: list[list[str]] = []
    slot_variants: list[str | None] = []
    for index, raw_slot in enumerate(raw_agents):
        argv, variant = _resolve_agent_slot(raw_slot, index, now_utc)
        agents.append(argv)
        slot_variants.append(variant)
    max_passes = config.get("max_passes", 12)
    timeout_seconds = config.get("timeout_seconds", 3600)
    raw_blacklist = config.get("soft_blacklist", [])
    if not isinstance(raw_blacklist, list) or not all(
        isinstance(entry, dict) for entry in raw_blacklist
    ):
        raise PingpongError("pair.json: 'soft_blacklist' must be a list of objects")
    soft_blacklist: list[SoftBlacklistEntry] = []
    for entry in raw_blacklist:
        agent = entry.get("agent")
        model = entry.get("model", "")
        reason = entry.get("reason", "")
        if (
            not isinstance(agent, str)
            or not agent
            or not isinstance(model, str)
            or not isinstance(reason, str)
        ):
            raise PingpongError(
                "pair.json: each 'soft_blacklist' entry needs a non-empty "
                "string 'agent' plus optional string 'model'/'reason'"
            )
        soft_blacklist.append(SoftBlacklistEntry(agent, model, reason))
    if (
        not isinstance(max_passes, int)
        or isinstance(max_passes, bool)
        or max_passes < 1
    ):
        raise PingpongError("pair.json: 'max_passes' must be a positive integer")
    if (
        not isinstance(timeout_seconds, int)
        or isinstance(timeout_seconds, bool)
        or timeout_seconds < 1
    ):
        raise PingpongError("pair.json: 'timeout_seconds' must be a positive integer")
    worktree = config.get("worktree", "clean")
    if worktree not in WORKTREE_MODES:
        raise PingpongError(
            f"pair.json: 'worktree' must be one of {', '.join(WORKTREE_MODES)}"
        )
    return AgentPair(
        agents,
        slot_variants,
        now_utc,
        max_passes,
        timeout_seconds,
        soft_blacklist,
        worktree,
    )


def git_run(
    args: list[str], cwd: Path | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
    )


def git_head_sha(cwd: Path | None = None) -> str:
    result = git_run(["rev-parse", "HEAD"], cwd=cwd)
    if result.returncode != 0:
        raise PingpongError(
            "git rev-parse HEAD failed (run from inside a git repo): "
            f"{result.stderr.strip()}"
        )
    return result.stdout.strip()


def git_head_ref(cwd: Path | None = None) -> str:
    result = git_run(["symbolic-ref", "-q", "HEAD"], cwd=cwd)
    match result.returncode:
        case 0:
            return result.stdout.strip()
        case 1:
            return "HEAD"
        case _:
            raise PingpongError(
                f"git symbolic-ref HEAD failed: {result.stderr.strip()}"
            )


def git_parent_shas(sha: str, cwd: Path | None = None) -> list[str]:
    result = git_run(["rev-list", "--parents", "-n", "1", sha], cwd=cwd)
    if result.returncode != 0:
        raise PingpongError(
            f"git rev-list --parents failed for {sha}: {result.stderr.strip()}"
        )
    parts = result.stdout.strip().split()
    return parts[1:]


def git_repo_root(cwd: Path | None = None) -> Path:
    result = git_run(["rev-parse", "--show-toplevel"], cwd=cwd)
    if result.returncode != 0:
        raise PingpongError(
            f"git rev-parse --show-toplevel failed: {result.stderr.strip()}"
        )
    return Path(result.stdout.strip())


def git_common_dir(cwd: Path | None = None) -> Path:
    result = git_run(["rev-parse", "--git-common-dir"], cwd=cwd)
    if result.returncode != 0:
        raise PingpongError(
            f"git rev-parse --git-common-dir failed: {result.stderr.strip()}"
        )
    raw = Path(result.stdout.strip())
    base = cwd if cwd is not None else Path.cwd()
    return raw if raw.is_absolute() else (base / raw).resolve()


def git_checked_out_branches(cwd: Path | None = None) -> set[str]:
    result = git_run(["worktree", "list", "--porcelain"], cwd=cwd)
    if result.returncode != 0:
        raise PingpongError(f"git worktree list failed: {result.stderr.strip()}")
    branches: set[str] = set()
    for line in result.stdout.splitlines():
        if line.startswith("branch "):
            branches.add(line.removeprefix("branch ").strip())
    return branches


def format_ref_label(ref: str) -> str:
    return "HEAD (detached)" if ref == "HEAD" else ref


def validate_head_move(
    previous_sha: str, new_sha: str, seen_tips: set[str], cwd: Path, context: str
) -> None:
    """Raise PingpongError if new_sha is not a new amend of previous_sha."""
    if new_sha in seen_tips:
        raise PingpongError(
            f"{context}: HEAD returned to previously seen {new_sha[:7]} "
            f"(expected a new amend of {previous_sha[:7]})"
        )
    if git_parent_shas(new_sha, cwd) != git_parent_shas(previous_sha, cwd):
        raise PingpongError(
            f"{context}: HEAD moved from {previous_sha[:7]} to {new_sha[:7]} with "
            "different parents (expected amend of the same tip)"
        )


def read_worktree_head(worktree_path: Path) -> tuple[str, str]:
    """Return (symbolic ref or 'HEAD', sha)."""
    ref = git_head_ref(worktree_path)
    sha = git_head_sha(worktree_path)
    return ref, sha


def verify_expected_head(
    cwd: Path, expected_ref: str, expected_sha: str, context: str
) -> None:
    actual_ref = git_head_ref(cwd)
    actual_sha = git_head_sha(cwd)
    if actual_ref != expected_ref or actual_sha != expected_sha:
        raise PingpongError(
            f"{context}: expected {expected_sha[:7]} on "
            f"{format_ref_label(expected_ref)}, found {actual_sha[:7]} on "
            f"{format_ref_label(actual_ref)}"
        )


def _ensure_cow_destination_in_worktree(
    dst: Path, worktree_root: Path, rel_label: str
) -> None:
    root = worktree_root.resolve()
    try:
        candidate = dst.resolve()
    except OSError as error:
        raise PingpongError(
            f"CoW copy refused (path escapes worktree): {rel_label}"
        ) from error
    if not candidate.is_relative_to(root):
        raise PingpongError(f"CoW copy refused (path escapes worktree): {rel_label}")


def _cow_copy_path(
    src: Path, dst: Path, worktree_root: Path, cp_flags: list[str], rel_label: str
) -> None:
    _ensure_cow_destination_in_worktree(dst, worktree_root, rel_label)
    if src.is_dir() and not src.is_symlink() and dst.is_dir() and not dst.is_symlink():
        for child in src.iterdir():
            _cow_copy_path(
                child,
                dst / child.name,
                worktree_root,
                cp_flags,
                f"{rel_label}/{child.name}",
            )
        return
    # A symlink here would write through to its target. An existing path is
    # a tracked checkout file; do not drop the ignored source on the floor.
    if dst.exists() or dst.is_symlink():
        raise PingpongError(f"CoW copy refused (destination exists): {rel_label}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    _ensure_cow_destination_in_worktree(dst, worktree_root, rel_label)
    cp_result = subprocess.run(
        ["cp", *cp_flags, str(src), str(dst)],
        capture_output=True,
        text=True,
    )
    if cp_result.returncode != 0:
        raise PingpongError(
            f"CoW copy failed for {rel_label}: {cp_result.stderr.strip()}"
        )


def cow_clone_ignored_files(main_repo: Path, worktree_path: Path) -> None:
    result = subprocess.run(
        [
            "git",
            "ls-files",
            "--others",
            "--ignored",
            "--exclude-standard",
            "--directory",
            "-z",
        ],
        cwd=main_repo,
        capture_output=True,
    )
    if result.returncode != 0:
        raise PingpongError(
            "git ls-files (ignored) failed: "
            f"{result.stderr.decode('utf-8', errors='replace').strip()}"
        )
    raw_entries = [entry for entry in result.stdout.split(b"\0") if entry]
    cp_flags = ["-cR"] if sys.platform == "darwin" else ["--reflink=auto", "-a"]
    for raw_entry in raw_entries:
        rel_str = raw_entry.decode("utf-8", errors="surrogateescape").rstrip("/")
        if not rel_str or rel_str == ".git" or rel_str.startswith(".git/"):
            continue
        src = main_repo / rel_str
        dst = worktree_path / rel_str
        if not src.exists() and not src.is_symlink():
            continue
        _cow_copy_path(src, dst, worktree_path, cp_flags, rel_str)


def create_temp_worktree(main_repo: Path, start_sha: str, mode: WorktreeMode) -> Path:
    worktrees_parent = git_common_dir(main_repo) / "pingpong-worktrees"
    worktrees_parent.mkdir(parents=True, exist_ok=True)
    worktree_path = Path(tempfile.mkdtemp(prefix="run-", dir=worktrees_parent))
    result = git_run(
        ["worktree", "add", "--detach", str(worktree_path), start_sha],
        cwd=main_repo,
    )
    if result.returncode != 0:
        detail = result.stderr.strip()
        try:
            discard_temp_worktree(main_repo, worktree_path)
        except PingpongError as cleanup_error:
            detail = f"{detail}; cleanup failed: {cleanup_error}"
        raise PingpongError(f"git worktree add failed: {detail}")
    if mode == "cow":
        try:
            cow_clone_ignored_files(main_repo, worktree_path)
        except BaseException:
            try:
                discard_temp_worktree(main_repo, worktree_path)
            except PingpongError as cleanup_error:
                print(
                    f"pingpong: cleanup failed: {cleanup_error}",
                    file=sys.stderr,
                    flush=True,
                )
            raise
    return worktree_path


def remove_temp_worktree(main_repo: Path, worktree_path: Path) -> None:
    result = git_run(
        ["worktree", "remove", str(worktree_path)],
        cwd=main_repo,
    )
    if result.returncode != 0:
        raise PingpongError(
            f"could not remove worktree at {worktree_path}\n{result.stderr.strip()}"
        )


def discard_temp_worktree(main_repo: Path, worktree_path: Path) -> None:
    # `git worktree add` can exit non-zero after it has already registered
    # the worktree (a failing post-checkout hook). remove --force drops that
    # registration; rmtree only covers the empty directory add never registered.
    if (worktree_path / ".git").exists():
        result = git_run(
            ["worktree", "remove", "--force", str(worktree_path)],
            cwd=main_repo,
        )
        if result.returncode != 0:
            raise PingpongError(
                result.stderr.strip() or "git worktree remove --force failed"
            )
        return
    try:
        shutil.rmtree(worktree_path)
    except FileNotFoundError:
        return
    except OSError as error:
        raise PingpongError(str(error)) from error


def pingpong_ref_name(start_sha: str, end_sha: str) -> str:
    # Full SHAs: a 7-character prefix can collide and clobber another run's ref.
    return f"refs/pingpong/{start_sha}-to-{end_sha}"


def save_unlanded_ref(main_repo: Path, start_sha: str, end_sha: str) -> str:
    ref_name = pingpong_ref_name(start_sha, end_sha)
    result = git_run(["update-ref", ref_name, end_sha], cwd=main_repo)
    if result.returncode != 0:
        raise PingpongError(f"failed to save {ref_name}: {result.stderr.strip()}")
    return ref_name


def land_worktree_result(
    main_repo: Path,
    start_ref: str,
    start_sha: str,
    end_sha: str,
) -> str:
    if end_sha == start_sha:
        return "no changes to land"
    # Intentional tradeoff: auto-land via atomic update-ref when start_ref is
    # not checked out in any worktree (tiny same-branch checkout window is
    # accepted); otherwise save under refs/pingpong/ for manual landing.
    if start_ref != "HEAD" and start_ref not in git_checked_out_branches(main_repo):
        update_result = git_run(
            ["update-ref", start_ref, end_sha, start_sha],
            cwd=main_repo,
        )
        if update_result.returncode == 0:
            ref_name = pingpong_ref_name(start_sha, end_sha)
            delete_result = git_run(["update-ref", "-d", ref_name], cwd=main_repo)
            if delete_result.returncode != 0:
                print(
                    f"pingpong: landed on {start_ref} but could not delete "
                    f"{ref_name}: {delete_result.stderr.strip()}",
                    file=sys.stderr,
                    flush=True,
                )
            return f"landed on {start_ref} ({end_sha[:7]})"
    saved_ref = save_unlanded_ref(main_repo, start_sha, end_sha)
    current_result = git_run(["rev-parse", "--verify", start_ref], cwd=main_repo)
    if current_result.returncode == 0 and current_result.stdout.strip() == start_sha:
        return (
            f"saved reviewed tip at {saved_ref} ({end_sha[:7]}). "
            f"See the review skill for how to land it in {main_repo} "
            f"with {format_ref_label(start_ref)} at {start_sha}."
        )
    return (
        f"saved reviewed tip at {saved_ref} ({end_sha[:7]}); "
        f"{start_ref} moved — inspect and rebase/cherry-pick manually"
    )


def _kill_process_group(process: subprocess.Popen[str]) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def run_agent_pass(
    argv: list[str],
    pass_number: int,
    timeout_seconds: int,
    cwd: Path,
    expected_ref: str,
    expected_sha: str,
) -> tuple[int, str]:
    env = {
        **os.environ,
        "REVIEW_T_HEADLESS": "1",
        "REVIEW_T_EXPECTED_SHA": expected_sha,
        "REVIEW_T_EXPECTED_REF": expected_ref,
    }
    try:
        process = subprocess.Popen(
            argv,
            # Codex exec appends piped stdin to the review prompt.
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
            cwd=cwd,
            bufsize=1,
            start_new_session=True,
        )
    except FileNotFoundError as error:
        raise PingpongError(
            f"pass {pass_number}: agent command not found: {argv[0]}"
        ) from error
    assert process.stdout is not None
    collected: list[str] = []

    def echo_and_collect() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            collected.append(line)
            sys.stdout.write(line)
            sys.stdout.flush()

    reader = threading.Thread(target=echo_and_collect, daemon=True)
    try:
        reader.start()
        try:
            returncode = process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired as error:
            _kill_process_group(process)
            process.wait()
            reader.join(timeout=1)
            raise PingpongError(
                f"pass {pass_number} ({argv[0]}) timed out after {timeout_seconds}s"
            ) from error
        # The agent may exit while an orphaned grandchild keeps its end of the
        # pipe open; bound the drain and tear the group down like the timeout
        # path does.
        reader.join(timeout=1)
        if reader.is_alive():
            _kill_process_group(process)
            reader.join(timeout=1)
            if reader.is_alive():
                raise PingpongError(
                    f"pass {pass_number} ({argv[0]}) exited but stdout did not "
                    "close after process-group cleanup"
                )
        return returncode, "".join(collected)
    finally:
        # KeyboardInterrupt and other exits must not leave the agent running
        # in a temp worktree that the caller is about to remove.
        if process.poll() is None:
            _kill_process_group(process)
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        if reader.ident is not None:
            reader.join(timeout=1)


def normalize_blacklist_agent(name: str) -> str:
    return Path(name.strip()).name.lower()


def _config_reasoning_effort(override: str) -> str | None:
    key, sep, value = override.partition("=")
    if not sep or key.strip() != "model_reasoning_effort":
        return None
    stripped = value.strip().strip("\"'")
    return stripped or None


def agent_identity(argv: list[str]) -> tuple[str, str | None]:
    """Read the agent command and model identity, including explicit effort."""
    is_codex = normalize_blacklist_agent(argv[0]) == "codex"
    model: str | None = None
    effort: str | None = None
    index = 1
    while index < len(argv):
        part = argv[index]
        if part == "--":
            break
        if part in ("-m", "--model"):
            if index + 1 < len(argv):
                model = argv[index + 1]
                index += 2
                continue
        elif part.startswith("--model="):
            model = part.split("=", 1)[1]
        elif is_codex and part.startswith("-m"):
            model = part[2:].removeprefix("=")
        elif part in ("--effort", "--reasoning-effort", "--thinking"):
            if index + 1 < len(argv):
                effort = argv[index + 1]
                index += 2
                continue
        elif part.startswith(("--effort=", "--reasoning-effort=", "--thinking=")):
            effort = part.split("=", 1)[1]
        elif part in ("-c", "--config"):
            if index + 1 < len(argv):
                parsed = _config_reasoning_effort(argv[index + 1])
                if parsed is not None:
                    effort = parsed
                # `agy -c` is boolean `--continue`; only advance past the next
                # arg when `-c` takes a value (Codex / `--config` / key=val).
                if part == "--config" or is_codex or parsed is not None:
                    index += 2
                    continue
        elif part.startswith(("-c=", "--config=")):
            effort = _config_reasoning_effort(part.split("=", 1)[1]) or effort
        elif is_codex and part.startswith("-c"):
            effort = _config_reasoning_effort(part[2:]) or effort
        index += 1
    norm_effort = normalize_blacklist_model(effort) if effort else ""
    if model and norm_effort:
        provider, slash, name = model.rpartition("/")
        base, _ = split_model_effort(normalize_blacklist_model(name))
        _, colon, tag = name.rpartition(":")
        model = f"{provider}{slash}{base}-{norm_effort}"
        if colon:
            model += f"{colon}{tag}"
    return argv[0], model


def normalize_blacklist_model(name: str) -> str:
    # Same folding as SKILL.md Soft blacklist: case-fold, strip parens,
    # turn `_`/whitespace into hyphens, and drop provider prefixes
    # (everything up to the last "/") and trailing ":free"/":tag" suffixes
    # so e.g. "nemotron-3.5-super-vl" matches
    # "nvidia/nemotron-3.5-super-vl:free".
    cleaned = re.sub(r"[()]", "", name)
    cleaned = re.sub(r"[-_\s]+", "-", cleaned.strip().lower())
    if "/" in cleaned:
        cleaned = cleaned.rsplit("/", 1)[-1]
    if ":" in cleaned:
        cleaned = cleaned.rsplit(":", 1)[0]
    return cleaned


EFFORT_RANKS: dict[str, int] = {
    "none": 0,
    "off": 0,
    "minimal": 0,
    "low": 1,
    "medium": 2,
    "high": 3,
    "xhigh": 4,
    "extra-high": 4,
    "max": 5,
}

# Longest first so extra-high wins: "foo-extra-high" also endswith "-high".
_EFFORT_NAMES_LONGEST_FIRST = tuple(sorted(EFFORT_RANKS, key=len, reverse=True))


def split_model_effort(model_name: str) -> tuple[str, int | None]:
    for effort in _EFFORT_NAMES_LONGEST_FIRST:
        suffix = f"-{effort}"
        if model_name.endswith(suffix):
            base = model_name[: -len(suffix)]
            if base:
                return base, EFFORT_RANKS[effort]
    return model_name, None


def blacklist_match(entry: SoftBlacklistEntry, agent: str, model: str | None) -> bool:
    if normalize_blacklist_agent(entry.agent) != normalize_blacklist_agent(agent):
        return False
    # An entry without a model matches any model for that agent.
    if not entry.model:
        return True
    # Skip model-specific entries when candidate model is not visible in argv.
    if not model:
        return False
    entry_model = normalize_blacklist_model(entry.model)
    target_model = normalize_blacklist_model(model)
    if target_model == entry_model:
        return True
    entry_base, entry_rank = split_model_effort(entry_model)
    target_base, target_rank = split_model_effort(target_model)
    if entry_rank is not None and target_rank is not None:
        base_matches = target_base == entry_base or target_base.startswith(
            f"{entry_base}-"
        )
        return base_matches and target_rank <= entry_rank
    return target_model.startswith(f"{entry_model}-")


def find_soft_blacklist_matches(
    agents: list[list[str]], soft_blacklist: list[SoftBlacklistEntry]
) -> list[dict[str, str]]:
    matches: list[dict[str, str]] = []
    for index, argv in enumerate(agents):
        agent, model = agent_identity(argv)
        for entry in soft_blacklist:
            if blacklist_match(entry, agent, model):
                side = "A" if index % 2 == 0 else "B"
                matches.append(
                    {
                        "side": side,
                        "agent": agent,
                        "model": model or "",
                        "entry_agent": entry.agent,
                        "entry_model": entry.model,
                        "reason": entry.reason,
                    }
                )
    return matches


def warn_soft_blacklist(
    agents: list[list[str]], soft_blacklist: list[SoftBlacklistEntry]
) -> None:
    # Soft means warn-only: the invoking agent already asked the human
    # before launching the driver, so print and continue.
    for match in find_soft_blacklist_matches(agents, soft_blacklist):
        detail = match["agent"] + (f"/{match['model']}" if match["model"] else "")
        listed = match["entry_agent"] + (
            f"/{match['entry_model']}" if match["entry_model"] else ""
        )
        reason = f": {match['reason']}" if match["reason"] else ""
        print(
            f"pingpong: warning: agent {match['side']} ({detail}) matches "
            f"soft_blacklist entry ({listed}){reason}; continuing "
            "(soft blacklist is warn-only)",
            flush=True,
        )


def log_slot_variants(pair: AgentPair) -> None:
    timestamp = pair.resolved_utc.strftime("%Y-%m-%d %H:%M UTC")
    for index, (argv, variant) in enumerate(
        zip(pair.agents, pair.slot_variants, strict=True)
    ):
        if variant is None:
            continue
        side = "A" if index == 0 else "B"
        agent, model = agent_identity(argv)
        detail = agent + (f"/{model}" if model else "")
        print(
            f"pingpong: slot {side} using {variant} ({detail}) at {timestamp}",
            flush=True,
        )


def print_resolved_pair(config_path: Path) -> int:
    pair = load_agent_pair(config_path)
    resolved_agents = []
    for argv, variant in zip(pair.agents, pair.slot_variants, strict=True):
        agent, model = agent_identity(argv)
        resolved_agents.append(
            {
                "argv": argv,
                "agent": agent,
                "model": model,
                "variant": variant,
            }
        )
    payload = {
        "utc": pair.resolved_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "agents": resolved_agents,
        "soft_blacklist_matches": find_soft_blacklist_matches(
            pair.agents, pair.soft_blacklist
        ),
    }
    print(json.dumps(payload, indent=2))
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ping-pong bare-t reviews between two headless agents."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=CONFIG_PATH,
        help="Path to pair.json (default: next to this script).",
    )
    parser.add_argument(
        "--resolve-pair",
        action="store_true",
        help="Print the currently active agent pair as JSON and exit.",
    )
    return parser.parse_args(argv)


def output_reports_no_tree_findings(output: str) -> bool:
    return NO_TREE_FINDINGS_RE.search(output) is not None


def output_needs_user_decision(output: str) -> bool:
    return NEED_USER_DECISION_RE.search(output) is not None


def _run(config_path: Path) -> int:
    if os.environ.get("REVIEW_T_HEADLESS") == "1":
        raise PingpongError(
            "refusing to start inside a headless pass (REVIEW_T_HEADLESS=1); "
            "the outer driver already owns ping-pong"
        )
    pair = load_agent_pair(config_path)
    agents = pair.agents
    max_passes = pair.max_passes
    timeout_seconds = pair.timeout_seconds
    soft_blacklist = pair.soft_blacklist
    worktree_mode = pair.worktree
    log_slot_variants(pair)
    warn_soft_blacklist(agents, soft_blacklist)
    main_repo = git_repo_root()
    start_ref = git_head_ref(main_repo)
    start_sha = git_head_sha(main_repo)
    worktree_path: Path | None = None
    if worktree_mode != "none":
        worktree_path = create_temp_worktree(main_repo, start_sha, worktree_mode)
        work_cwd = worktree_path
        expected_ref = "HEAD"
        print(
            f"pingpong: worktree ({worktree_mode}) at {worktree_path}",
            flush=True,
        )
    else:
        work_cwd = main_repo
        expected_ref = start_ref
    expected_sha = start_sha
    seen_tips = {start_sha}
    passes_run = 0
    clean_pass_found = False
    decision_needed = False
    pass_summaries: list[str] = []
    landing_note: str | None = None
    worktree_removed = True
    try:
        for pass_number in range(1, max_passes + 1):
            verify_expected_head(
                work_cwd,
                expected_ref,
                expected_sha,
                f"before pass {pass_number}",
            )
            argv = agents[(pass_number - 1) % 2]
            side = "A" if pass_number % 2 == 1 else "B"
            label = f"[{side}] {shlex.join(argv)}"
            print(f"\n== pass {pass_number}/{max_passes} {label}", flush=True)
            returncode, output = run_agent_pass(
                argv,
                pass_number,
                timeout_seconds,
                work_cwd,
                expected_ref,
                expected_sha,
            )
            passes_run += 1
            actual_ref = git_head_ref(work_cwd)
            head_sha = git_head_sha(work_cwd)
            if actual_ref != expected_ref:
                raise PingpongError(
                    f"after pass {pass_number}: branch changed from "
                    f"{format_ref_label(expected_ref)} to "
                    f"{format_ref_label(actual_ref)}"
                )
            if head_sha != expected_sha:
                validate_head_move(
                    expected_sha,
                    head_sha,
                    seen_tips,
                    work_cwd,
                    f"after pass {pass_number}",
                )
                expected_sha = head_sha
                seen_tips.add(head_sha)
            if returncode != 0:
                raise PingpongError(
                    f"pass {pass_number} ({argv[0]}) exited with status "
                    f"{returncode}; ping-pong aborted"
                )
            pass_summaries.append(
                f"  pass {pass_number} [{side}] {argv[0]} -> {head_sha[:7]}"
            )
            if output_needs_user_decision(output):
                decision_needed = True
                pass_summaries[-1] += " (need user decision)"
                print(
                    f"\n== pass {pass_number} needs a user decision; ping-pong stops",
                    flush=True,
                )
                break
            if output_reports_no_tree_findings(output):
                clean_pass_found = True
                pass_summaries[-1] += " (no tree findings)"
                print(
                    f"\n== pass {pass_number} reported no tree findings; "
                    "ping-pong stops",
                    flush=True,
                )
                break
        else:
            print(
                f"\n== reached max_passes={max_passes} without a clean pass; "
                "the tip may still have findings",
                file=sys.stderr,
                flush=True,
            )
        end_sha = expected_sha
    finally:
        if worktree_path is not None:
            if expected_sha != start_sha:
                try:
                    saved_ref = save_unlanded_ref(main_repo, start_sha, expected_sha)
                except PingpongError as error:
                    # Keep the worktree: it may be the only pointer to the tip.
                    # Do not re-raise here; that would mask the pass error.
                    print(f"pingpong: {error}", file=sys.stderr, flush=True)
                    print(
                        f"pingpong: kept worktree at {worktree_path}",
                        file=sys.stderr,
                        flush=True,
                    )
                    worktree_removed = False
                else:
                    print(
                        "pingpong: recorded crash-safety ref "
                        f"{saved_ref} ({expected_sha[:7]})",
                        file=sys.stderr,
                        flush=True,
                    )
            if worktree_removed:
                try:
                    actual_ref, actual_sha = read_worktree_head(worktree_path)
                    if actual_ref != expected_ref or actual_sha != expected_sha:
                        raise PingpongError(f"unexpected HEAD at {worktree_path}")
                    remove_temp_worktree(main_repo, worktree_path)
                except PingpongError as error:
                    print(
                        f"pingpong: kept worktree; {error}",
                        file=sys.stderr,
                        flush=True,
                    )
                    worktree_removed = False
    # Exit 2 is a pause, not a failed run: earlier passes may already have
    # amended. Land those when the temp worktree is gone so a rerun does not
    # start from the pre-review tip. A dirty kept worktree stays put.
    if (
        worktree_path is not None
        and worktree_removed
        and (clean_pass_found or decision_needed)
    ):
        landing_note = land_worktree_result(main_repo, start_ref, start_sha, end_sha)
    print(f"\npingpong: {start_sha[:7]} -> {end_sha[:7]} in {passes_run} pass(es)")
    if landing_note is not None:
        print(f"pingpong: {landing_note}")
    for summary in pass_summaries:
        print(summary)
    if decision_needed:
        print(
            "\npingpong: answer the questions in the pass output, apply the "
            "changes out-of-band, then rerun."
        )
        return 2
    if not worktree_removed:
        return 1
    return 0 if clean_pass_found else 1


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.resolve_pair:
            return print_resolved_pair(args.config)
        return _run(args.config)
    except PingpongError as error:
        print(f"pingpong: {error}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
