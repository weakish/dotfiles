#!/usr/bin/env python3
"""Ping-pong bare-`t` reviews between two headless agents, without Herdr.

Run from the repo to review:  python3 <skill-dir>/pingpong.py

Config lives in pair.json next to this script (tracked in git) —
two agent argv lists whose final argument is the `t` prompt, plus
max_passes, timeout_seconds, and an optional soft_blacklist.
A soft_blacklist match is a warning; the driver continues.

Alternates agent A/B, starting with A, for up to max_passes passes.
Each pass runs with REVIEW_T_HEADLESS=1 so it ends its turn after the
bare-`t` flow (report, fix, amend) instead of attempting a Herdr handoff.
Refuses to start under REVIEW_T_HEADLESS=1 so a pass cannot spawn a
nested driver.
The driver stops early when a pass output reports no tree findings, and
also stops (exit code 2) when a pass asks for a user decision; then the
invoking agent relays the questions to the human, applies the answers
out-of-band, and reruns. Exits nonzero if an agent fails, times out,
output cannot be drained after process-group cleanup, or the pass limit
is reached without a clean report. Prints the hash chain from the
reviewed tip to the final tip.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import NamedTuple, NoReturn

SCRIPT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = SCRIPT_DIR / "pair.json"


def stop_marker_line_re(phrase: str) -> re.Pattern[str]:
    # Tolerate indentation, a Markdown list marker, and trailing spaces.
    return re.compile(rf"(?m)^[ \t]*(?:[-*+][ \t]+)?{re.escape(phrase)}\.[ \t]*$")


# Contract with SKILL.md: clean bare-`t` passes print the literal `No tree
# findings`, and passes that need a product/design choice print the literal
# `Need user decision.` (see "Report, then fix"); keep both in sync.
NO_TREE_FINDINGS_RE = stop_marker_line_re("No tree findings")
NEED_USER_DECISION_RE = stop_marker_line_re("Need user decision")


class SoftBlacklistEntry(NamedTuple):
    """One warn-only blacklist entry: agent plus optional model and reason."""

    agent: str
    model: str  # "" matches any model for the agent
    reason: str


class AgentPair(NamedTuple):
    """Configured agent pair plus its run limits."""

    agents: list[list[str]]
    max_passes: int
    timeout_seconds: int
    soft_blacklist: list[SoftBlacklistEntry]


def fail(message: str) -> NoReturn:
    sys.exit(f"pingpong: {message}")


def load_agent_pair(config_path: Path) -> AgentPair:
    if not config_path.exists():
        fail(
            f"pair.json not found at {config_path} (see the "
            "Headless ping-pong section of SKILL.md)"
        )
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        fail(f"pair.json is not valid JSON: {error}")
    if not isinstance(config, dict):
        fail("pair.json must contain a JSON object")
    agents = config.get("agents")
    if (
        not isinstance(agents, list)
        or len(agents) != 2
        or not all(
            isinstance(argv, list)
            and argv
            and all(isinstance(part, str) and part for part in argv)
            for argv in agents
        )
    ):
        fail("pair.json: 'agents' must be a list of two non-empty argv lists")
    if any(argv[-1] != "t" for argv in agents):
        fail("pair.json: each agent argv must end with the bare 't' prompt")
    max_passes = config.get("max_passes", 12)
    timeout_seconds = config.get("timeout_seconds", 3600)
    raw_blacklist = config.get("soft_blacklist", [])
    if not isinstance(raw_blacklist, list) or not all(
        isinstance(entry, dict) for entry in raw_blacklist
    ):
        fail("pair.json: 'soft_blacklist' must be a list of objects")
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
            fail(
                "pair.json: each 'soft_blacklist' entry needs a non-empty "
                "string 'agent' plus optional string 'model'/'reason'"
            )
        soft_blacklist.append(SoftBlacklistEntry(agent, model, reason))
    if (
        not isinstance(max_passes, int)
        or isinstance(max_passes, bool)
        or max_passes < 1
    ):
        fail("pair.json: 'max_passes' must be a positive integer")
    if (
        not isinstance(timeout_seconds, int)
        or isinstance(timeout_seconds, bool)
        or timeout_seconds < 1
    ):
        fail("pair.json: 'timeout_seconds' must be a positive integer")
    return AgentPair(
        [list(argv) for argv in agents],
        max_passes,
        timeout_seconds,
        soft_blacklist,
    )


def git_head_sha() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True
    )
    if result.returncode != 0:
        fail(
            "git rev-parse HEAD failed (run from inside a git repo): "
            f"{result.stderr.strip()}"
        )
    return result.stdout.strip()


def run_agent_pass(
    argv: list[str], pass_number: int, timeout_seconds: int
) -> tuple[int, str]:
    env = {**os.environ, "REVIEW_T_HEADLESS": "1"}
    try:
        process = subprocess.Popen(
            argv,
            # Codex exec appends piped stdin to the bare `t` prompt.
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
            bufsize=1,
            start_new_session=True,
        )
    except FileNotFoundError:
        fail(f"pass {pass_number}: agent command not found: {argv[0]}")
    assert process.stdout is not None
    collected: list[str] = []

    def echo_and_collect() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            collected.append(line)
            sys.stdout.write(line)
            sys.stdout.flush()

    reader = threading.Thread(target=echo_and_collect, daemon=True)
    reader.start()
    try:
        returncode = process.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
        reader.join(timeout=1)
        fail(f"pass {pass_number} ({argv[0]}) timed out after {timeout_seconds}s")
    # The agent may exit while an orphaned grandchild keeps its end of the
    # pipe open; bound the drain and tear the group down like the timeout
    # path does.
    reader.join(timeout=1)
    if reader.is_alive():
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        reader.join(timeout=1)
        if reader.is_alive():
            fail(
                f"pass {pass_number} ({argv[0]}) exited but stdout did not "
                "close after process-group cleanup"
            )
    return returncode, "".join(collected)


def normalize_blacklist_agent(name: str) -> str:
    # Same alias as SKILL.md: `cursor-agent` is the Herdr kind `cursor`.
    name = Path(name.strip()).name.lower()
    return "cursor" if name in ("cursor-agent", "cursor") else name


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
        elif part in ("--effort", "--reasoning-effort"):
            if index + 1 < len(argv):
                effort = argv[index + 1]
                index += 2
                continue
        elif part.startswith(("--effort=", "--reasoning-effort=")):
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


def warn_soft_blacklist(
    agents: list[list[str]], soft_blacklist: list[SoftBlacklistEntry]
) -> None:
    # Soft means warn-only: the invoking agent already asked the human
    # before launching the driver, so print and continue.
    for index, argv in enumerate(agents):
        agent, model = agent_identity(argv)
        for entry in soft_blacklist:
            if blacklist_match(entry, agent, model):
                side = "A" if index % 2 == 0 else "B"
                detail = agent + (f"/{model}" if model else "")
                listed = entry.agent + (f"/{entry.model}" if entry.model else "")
                reason = f": {entry.reason}" if entry.reason else ""
                print(
                    f"pingpong: warning: agent {side} ({detail}) matches "
                    f"soft_blacklist entry ({listed}){reason}; continuing "
                    "(soft blacklist is warn-only)",
                    flush=True,
                )


def output_reports_no_tree_findings(output: str) -> bool:
    return NO_TREE_FINDINGS_RE.search(output) is not None


def output_needs_user_decision(output: str) -> bool:
    return NEED_USER_DECISION_RE.search(output) is not None


def main() -> int:
    if os.environ.get("REVIEW_T_HEADLESS") == "1":
        fail(
            "refusing to start inside a headless pass (REVIEW_T_HEADLESS=1); "
            "the outer driver already owns ping-pong"
        )
    agents, max_passes, timeout_seconds, soft_blacklist = load_agent_pair(CONFIG_PATH)
    warn_soft_blacklist(agents, soft_blacklist)
    start_sha = git_head_sha()
    passes_run = 0
    clean_pass_found = False
    decision_needed = False
    pass_summaries: list[str] = []
    for pass_number in range(1, max_passes + 1):
        argv = agents[(pass_number - 1) % 2]
        side = "A" if pass_number % 2 == 1 else "B"
        label = f"[{side}] {' '.join(argv)}"
        print(f"\n== pass {pass_number}/{max_passes} {label}", flush=True)
        returncode, output = run_agent_pass(argv, pass_number, timeout_seconds)
        if returncode != 0:
            fail(
                f"pass {pass_number} ({argv[0]}) exited with status {returncode}; "
                "ping-pong aborted"
            )
        passes_run += 1
        head_sha = git_head_sha()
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
                f"\n== pass {pass_number} reported no tree findings; ping-pong stops",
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
    end_sha = git_head_sha()
    print(f"\npingpong: {start_sha[:7]} -> {end_sha[:7]} in {passes_run} pass(es)")
    for summary in pass_summaries:
        print(summary)
    if decision_needed:
        print(
            "\npingpong: answer the questions in the pass output, apply the "
            "changes out-of-band, then rerun."
        )
        return 2
    return 0 if clean_pass_found else 1


if __name__ == "__main__":
    sys.exit(main())
