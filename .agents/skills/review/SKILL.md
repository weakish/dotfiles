---
name: review
description: >-
  Review one git commit; letter-label tree findings; wait for `r` / `r <sha>` /
  `review <sha>` / a bare SHA, then fix selected labels (`all`, `y`, `fix b,d`,
  `h`/`help`). Bare `t` amends HEAD when amend is allowed and there is
  work (tree fixes and/or message hygiene). After a tree amend, reuse an idle
  agent pane in the same Herdr tab and cwd only when both panes match the
  currently active agents and models resolved from `pair.json`; stop if a
  matching pane is busy; otherwise run the headless driver on `HEAD`. Never
  split or start a pane. After a pane handoff, do not wait.
  They prompt this pane with `use the review skill: t` after their own tree
  amend until either side has no tree findings. Headless passes use
  `REVIEW_T_HEADLESS=1` (see Headless ping-pong).
  `review-and-fix` / polish the tip still lands a new follow-up commit
  when there are tree findings. `pingpong`, optionally with a task, implements
  the task, commits it, then runs the headless `t` driver.
  Not for PR/issue creation or history rewrite (except bare `t` /
  explicit amend).
---

# Review one commit; fix after selection

Read the Contributing section of `AGENTS.md` and [git-commits](../git-commits/SKILL.md) before any
commit this skill creates (or amends).

## Triggers

Any of these invoke this skill. After a lettered report, how to parse `y` / `all` / labels / `help` is only in [Select items to fix](#select-items-to-fix).

| Input | Target / behavior |
|-------|-------------------|
| `r` | `HEAD` — report with letter labels; **wait** (do not fix yet) |
| `r <sha-or-ref>` | that commit — report; **wait** (`r HEAD` ok) |
| `t`, `use the review skill: t` | `HEAD` (the tip) — check [Soft blacklist](#soft-blacklist) first, then report, then [Bare t](#bare-t) (amend when allowed; if blocked, keep the report and stop with no edits). After a **tree** amend, [Ping-pong](#ping-pong) (hand off to a matching idle pane and do not wait; stop if a matching pane is busy; otherwise run the driver and report it) |
| message that is **only** a SHA / short SHA / ref | that commit — report; **wait** |
| `review <sha-or-ref>`, run the review skill | named or `HEAD` — report; **wait** |
| `review-and-fix`, `review and fix`, polish the tip | named or `HEAD` — report, then fix **all** tree items in the same turn (same as `all`); land a **new** follow-up commit when there are tree findings (not amend) |
| `pingpong`, optionally with a task description | with a task: check [Soft blacklist](#soft-blacklist) first, then implement it and commit, then run the headless `t` driver; with none: check the blacklist, then run the driver on `HEAD` — [Pingpong keyword](#pingpong-keyword) |
| `yes`, `y`, `continue`, `c`, bare `fix`, `all`, `fix all`, `fix b,d,e` / `b-d` / …, `h` / `help` / `h B,d`, `none`, `skip` | last lettered report — [Select items to fix](#select-items-to-fix) |

Do **not** treat show / explain / `git log` / questions like “what changed in this commit” as this skill.

## Goal

1. Review **one** commit (default: `HEAD`)
2. Report tree findings with **letter labels** (`B`/`b`, `D`/`d`, …; or letter+number when they do not fit — see below); report message hygiene (no letters)
3. Fix tree items: the user’s **selection** ([Select items to fix](#select-items-to-fix)), including nits they select. Same turn with no wait for a user selection:
   - bare `t` (always `HEAD`): when amend is allowed, follow [Bare t](#bare-t); after a tree amend, [Ping-pong](#ping-pong)
   - `review-and-fix` / `review and fix` / polish the tip (named or `HEAD`): fix every tree item (design-choice pause in [Report, then fix](#report-then-fix) still applies); land a new commit when there are tree findings
4. Land fixes:
   - **[Bare t](#bare-t):** amend into `HEAD` when amend is allowed and there is work (tree and/or message hygiene). After a **tree** amend, [Ping-pong](#ping-pong)
   - **Everything else** (`y` / `all` / label picks / `review-and-fix` / …): **new** follow-up commit when there are tree fixes — amend only if the user explicitly asks ([Amend (opt-in)](#amend-opt-in-only))

If a bare-`t` amend guard fails: follow [Bare t](#bare-t) (stop after the report; no tree or message edits). Do **not** add a separate end-of-turn prompt line.

If there are no tree findings:

- On `r` / bare SHA / `review <sha-or-ref>` / selection paths: say so and stop (no empty commit). Still report message hygiene when present (report-only).
- On `review-and-fix` / `review and fix` / polish the tip: say so and stop (no empty commit). Hygiene stays report-only.
- On bare `t` with amend allowed: follow [Bare t](#bare-t) — hygiene-only amend when needed; if neither tree nor hygiene findings, say so and stop. **No tree findings** also ends [Ping-pong](#ping-pong) (do not hand off).

On `r` / bare SHA / `review <sha-or-ref>`, stop after the report — do not fix yet, and do **not** add a separate end-of-turn prompt line (the letter labels in the report are enough). Same turn without waiting for a user selection:

- bare `t` when amend is allowed: follow [Bare t](#bare-t), then [Ping-pong](#ping-pong) after a tree amend
- bare `t` when amend is blocked: report and stop (no tree or message edits; no ping-pong)
- `review-and-fix` / `review and fix` / polish the tip: fix every tree item (design-choice pause still applies), then land a **new** commit when there were tree findings

## Select the commit

- Resolve the target from [Triggers](#triggers); default `HEAD` when unset
- If the user names a subject / “the foo commit”, resolve to that one commit
- Scope: **that commit only** (`git show <sha>` / `git diff <sha>^!` to see which paths changed), not the whole branch
- Read every changed file in full before judging the diff; do not rely on hunks or search snippets (see the current project's AGENTS.md)
- Do not expand scope to unrelated dirty files from other agents (see the current project's AGENTS.md multi-agent rules)

## Review

Check the commit against the current project's AGENTS.md.

If in a monorepo:

- When the diff touches a project directory, also follow that project’s `AGENTS.md` and project-local `.agents/skills/` if present.
- Match the language and conventions of the project you are in — do not impose another project’s stack.

Look for:

- Incorrect behavior, edge cases, broken failure propagation (silent fallbacks, swallowed errors)
- Intentional behavior removed or “cleaned up” without asking (aliases, redirects, platform workarounds, commented skips)
- Style drift: duplication, parallel defaults, comments that restate the code, vague names
- Commit message / trailers vs the Contributing section of `AGENTS.md` and [git-commits](../git-commits/SKILL.md) (wrong gitmoji, agent `Co-authored-by`, missing `Assisted-by` when the diff was agent-helped) — message hygiene

Report tree nits too, not only blockers. Mark case encodes the agent’s recommendation (see below).

Message or trailer problems on the **reviewed** commit:

- **[Bare t](#bare-t):** apply them when amending
- **All other triggers:** **report-only** unless the user explicitly asks to amend ([Amend (opt-in)](#amend-opt-in-only)). Do not rewrite the reviewed commit’s message as part of a new follow-up commit.

### Out of scope

- Do not push, force-push, or push/merge to `master` (even if asked)
- Do not rewrite history except: bare `t` amend (below), or an explicit user-requested amend that passes [Amend (opt-in)](#amend-opt-in-only)
- Do not invent content for other agents’ dirty/untracked files
- If in a monorepo, do not invent a root check/fmt toolchain; use each project’s documented tasks/scripts only

## Report, then fix

Before editing, give a short review (agree/disagree style not required here).
Default hygiene header below is for `r` / selection / `review-and-fix`. On bare `t`, check amend guards first and use the header in the next subsection — do not copy this default when amend is allowed.

```
Commit: <short-sha> <subject>

Tree findings:
- B. <finding>
- d. <finding>
- …

(or when letter+number — e.g. `- B1. <finding>`, `- b2. <finding>`, `- D1. <finding>`)

(or: No tree findings.)

Message hygiene (report only unless user asks to amend):
- <finding>
- …

(or: No message hygiene findings.)
```

On bare `t`, check amend guards before choosing the hygiene header (findings still unlettered). Do not copy the default `report only` header when amend is allowed:

- Amend allowed:

```
Message hygiene (will apply on amend):
- <finding>
- …

(or: No message hygiene findings.)
```

- Amend blocked: keep `Message hygiene (report only unless user asks to amend):`, then after the report say why amend is blocked (do not edit)

**Letter labels:** assign labels to tree findings only; keep the mapping stable for the session. Message-hygiene bullets are not lettered (not tree-fixable via label selection).

**Mark case (report only; selection ignores case):**
- **Uppercase** (`B`, `D1`, …): agent **recommends** a fix
- **Lowercase** (`b`, `d1`, …): fine to **keep as is** (still selectable if the user wants it fixed)

**Reserved letters** (never use as single-letter labels or as letter+number category letters): `a`, `c`, `f`, `h`, `n`, `r`, `s`, `t`, `y` — collide with `all`, `yes`/`y`/`continue`/`c`, `h`/`help`, `skip`/`none`, review (`r`), bare `t`, fix-ish replies, and similar one-letter inputs. Assign from the remaining alphabet in order: `b`, `d`, `e`, `g`, `i`, `j`, `k`, `l`, `m`, `o`, `p`, `q`, `u`, `v`, `w`, `x`, `z` (17 letters). Write each mark upper or lower for recommendation; letter **identity** for ordering, spans, and categories ignores case. Selection examples use assignable letters only (not reserved).

Use **one** label scheme per report — never mix single-letter and letter+number labels in the same report:

| Count | Scheme | Examples |
|-------|--------|----------|
| ≤ 17 | single letter (non-reserved; case = recommendation) | the 17-letter list above, in order (`B`/`b`, `D`/`d`, `E`/`e`, …) |
| > 17 | letter + number | `B1`, `b2`, `D1`, `d2`, `D3`, … |

When a report has more than 17 tree findings, label **all** of them in letter+number form (do not use single letters for the first 17 and switch partway). **Categorize when possible:** the letter identity (case-insensitive) groups related findings (non-reserved only); numbers are sequential within that category (`B1`, `b2`, … then `D1`, …). When findings do not group naturally (e.g. 19 unrelated items), a single category is fine (`B1` … `b19`).

Use each section’s `(or: …)` line instead of bullets when that section is empty.

The `No tree findings.` and `Need user decision.` lines are **load-bearing**: headless ping-pong stop detection (see [Headless ping-pong](#headless-ping-pong)) scans each pass’s output for those literal strings. Keep that exact wording, and do not rephrase it when editing this report format.

When applying tree fixes — from [Select items to fix](#select-items-to-fix), bare `t` when amend is allowed, or `review-and-fix` / polish the tip — prefer the smallest change that addresses the finding. On selection paths, apply only the chosen labels; on those same-turn fix paths, fix every tree item. If a finding needs a product/design choice, ask — do not guess; stop with no commit or amend until the user replies. Do not rewrite the reviewed commit’s message on selection / `review-and-fix` paths (report-only hygiene) unless the user explicitly asks to amend ([Amend (opt-in)](#amend-opt-in-only)).

In a headless pass (`REVIEW_T_HEADLESS=1`) there is nobody to ask: do not call interactive input tools. Print the report, then the literal line `Need user decision.` followed by the questions, and exit 0 with no edits and no amend. The driver stops and the invoking agent relays the questions to the human.

### Select items to fix

Parse the user’s selection from the latest lettered report in this session. Syntax depends on which label scheme that report used.

**Single-letter reports** (≤ 17 findings):

| Form | Meaning |
|------|---------|
| `b`, `fix d` | one item (case-insensitive) |
| `b,d,e` | items b, d, and e |
| `fix b,d,e` | same (`fix` prefix optional) |
| `b-d` | letter hyphen span (single-letter labels; see Both schemes) |
| `b,d-g,i` | mix of singles and ranges |

**Letter+number reports** (> 17 findings):

| Form | Meaning |
|------|---------|
| `b1`, `fix d2` | one item (case-insensitive) |
| `b1,b3,d2` | listed items |
| `b1-4` | same-prefix numeric range (see Both schemes) |
| `b` | every label with prefix `b`/`B` (b1, B2, …) |
| `b-e` | letter hyphen span (category prefixes; see Both schemes) |

Cross-prefix numbered ranges (e.g. `d3-g4`) are **not** supported — ask the user to confirm before guessing.

**Both schemes:**

- Selection matching is **case-insensitive** (`B,d` = `b,D` = findings marked `B`/`b` and `D`/`d`). Mark case in the report still encodes recommendation.
- Ignore spaces around commas and hyphens.
- **Parse order:** keyword forms first (`t`, `use the review skill: t`, `pingpong`, `y`, bare `fix`, `fix y`, `help`, `h B,d`, `all`, …). Bare `t` (including `use the review skill: t`) is always a new review of `HEAD` ([Bare t](#bare-t)), never a label selection; `pingpong` is the implementation shortcut ([Pingpong keyword](#pingpong-keyword)), never a label selection. The phrase **polish the tip** is the `review-and-fix` path (new commit), not `t`. Reserved-letter **pause** (below) applies only when a reserved letter is a **label** token in a list or scoped argument (e.g. `b,h,d`, `help h`), not when it is consumed as part of a keyword form (including bare `fix` / bare `t`).
- No prior lettered report in session: say so; do not invent findings.
- `yes`, `y`, `continue`, `c`, bare `fix` (`fix` prefix optional on the others): every **recommended** tree finding (uppercase marks only). Bare `fix` (message is **only** this word) is the same as `y`. If none are recommended, say so and do not fix.
- `h`, `help` (message is **only** this word): explain **more detail** on **every** tree finding (upper and lower marks) — do **not** fix; then wait for selection as after the original report. If there are no tree findings, say so.
- `h <labels>`, `help <labels>`: explain more detail on the listed labels / spans only (same selection syntax as fix forms, case-insensitive; upper or lower marks). Span/range pause rules apply. Unknown labels: say which, explain the rest. Do **not** fix; then wait for selection.
- `all`, `fix all`: every tree finding (upper and lower).
- `none`, `skip`: no tree edits, no fix commit.
- Empty message (nothing else): ask which labels to fix (briefly; no end-of-turn prompt line).
- Other instructions, no letter selection: implicit `none`/`skip` for review fixes.
- **Letter hyphen spans** (`b-d`, `b-e`) are **inclusive**. Skip **reserved** letters inside the span; match labels or prefixes **assigned in this report** (letter identity, ignoring case) — e.g. single-letter `b-d` → `b`/`B` and `d`/`D` (not `c`); letter+number `b-e` → prefixes `b`/`B`, `d`/`D`, `e`/`E`. If a non-reserved letter in the span was never assigned in this report, **pause** — say which and ask for confirmation; do not apply any part of the selection until the user replies.
- **Same-prefix numeric ranges** (`b1-4`) are **inclusive** over sequential numbers within that prefix (case-insensitive). Labeling assigns `1`, `2`, … without gaps for that letter identity, so a missing number inside the range should not occur when the report followed this skill. If the range runs past the highest assigned number for that prefix (e.g. `b1-4` when only `b1`–`B3` exist), **pause** — say which and ask for confirmation; do not apply any part of the selection until the user replies.
- Unknown or out-of-range labels (not part of a letter span or numeric range token): say which, continue with the rest.
- A **reserved** letter used as a **label** token in a list or scoped argument (e.g. `b,h,d`, `help h`) is **invalid** — **pause**, say which, and ask for confirmation; do not apply or explain until the user replies.

When fixes touch code a project documents checks/tests for, run those project-local tasks before committing. After creating or modifying a test, run that test until it passes. If in a monorepo, do not invent repo-wide check/fmt commands.

## Commit the fixes

Default path (selection / `review-and-fix` / polish the tip): **new commit only**. Leave other agents’ staged/unstaged/untracked paths untouched. Do not `git add -A` / `git add .`. For new untracked paths this pass created, `git add -- <those-paths>` first (pathspec only; required before `--only` will accept them). Then commit so unrelated staged paths stay out (do not `git commit` the whole index). Put `-m` / HEREDOC / other commit options **before** `--`; after `--`, git treats words as pathspecs:

```
git commit --only -m "$(cat <<'EOF'
…message…
EOF
)" -- <paths-this-pass-changed>
```

- Message: pick gitmoji from the **primary** nature of the fixes (`:bug:` for real bugs, `:art:` for refactor/clarity, `:memo:` for docs, `:zzz:` for chore). Scope is optional; in a monorepo prefer the project directory. Subject should say it is review follow-up when that helps (e.g. `:art:foo: review follow-up: tighten error paths`).
- Body: what landed; optional one line that it follows review of `<short-sha>`.
- Trailers: `Assisted-by` for this session’s model (required when this session produced the fix diff). Do **not** copy review trailers onto the fix commit. Do **not** add agent `Co-authored-by` (see [git-commits](../git-commits/SKILL.md)).
- Report the new commit hash when done.

### Soft blacklist

On bare `t` and `pingpong` (with or without a task), check the soft blacklist before any edits, amend, handoff, or driver run. It is warn-and-confirm, not a block: when anything matches, warn the user (which combination matched, plus the entry's `reason` when present) and ask for confirmation; stop with no edits until they confirm, then proceed normally.

If `REVIEW_T_HEADLESS=1` is set, skip this check (the human already confirmed before the driver launched; the driver prints its own warning and continues).

- Config: `soft_blacklist` in `pair.json` (same file fallback as [Ping-pong](#ping-pong): repo-local first, otherwise `~/.agents/skills/review/pair.json`). A missing key means no blacklist.
- Entry: `{"agent": "<command name>", "model": "<model flag value, optional>", "reason": "<optional>"}`. `agent` is required; an absent or empty `model` matches any model for that agent.
- Matching reuses the [Ping-pong](#ping-pong) identity rules: agent is the command name (compare case-insensitively), model is the value after `-m` / `--model` (including `--model=` and attached Codex `-m...` / `-m=...`), folded with `--effort` / `--reasoning-effort` / `--thinking` (or `-c` / `--config` `model_reasoning_effort=<level>`, including `--config=` / `-c=` and attached Codex `-c...`). An explicit effort replaces an existing effort suffix. Ignore arguments after a standalone `--`. After lowercasing, stripping parentheses, treating `_`/whitespace as hyphens, and dropping any provider prefix (up to the last `/`) and trailing `:tag` suffix: if both entry and candidate specify an effort level (`none`/`off`/`minimal` < `low` < `medium` < `high` < `xhigh`/`extra-high` < `max`), strip those suffixes and match the bases exactly or as a hyphen-separated prefix, then match when the candidate's effort is less than or equal to the entry's (e.g. `gemini-3.8-flash-medium` matches `gemini-3.8-flash-low` and `...-medium`, not `...-high`). Otherwise models match exactly or as a hyphen-separated prefix.
- Check both sides: the current pane's own agent+model (from `herdr pane current --current` / `herdr agent list` plus the foreground argv; skip the self check when not in Herdr; when the model is not visible, skip entries that specify a model) and the currently active pair resolved by `python3 <skill-dir>/pingpong.py --resolve-pair` (using the repo-local `.agents/skills/review/pair.json` when it exists, otherwise `~/.agents/skills/review/pair.json`; pass `--config <path>` if needed). A match on either side triggers the warning.

### Bare t

Bare `t` (or `use the review skill: t`) always targets `HEAD`. In the same turn: check [Soft blacklist](#soft-blacklist) first, then amend guards; report (hygiene header per [Report, then fix](#report-then-fix)); if amend is allowed, fix **every** tree finding (upper and lower), **apply message hygiene**, then **amend** into `HEAD` when there is work (not a new follow-up commit). After a **tree** amend, [Ping-pong](#ping-pong). The design-choice pause in [Report, then fix](#report-then-fix) still applies (ask — do not guess; no amend and no handoff until the user replies). The phrase **polish the tip** does not use this path.

**Amend is allowed only if all of:**

- Reviewed commit **is** `HEAD`
- Tip is **not** on any remote-tracking ref (`git branch -r --contains HEAD` is empty). If it is, stop and say so — do not amend published history (never force-push, including to `master`)
- **Branch + SHA pinning (multi-agent):** At the start of the pass, record `start_ref` (`git symbolic-ref -q HEAD || echo HEAD`) and `start_sha` (`git rev-parse HEAD`). If `REVIEW_T_EXPECTED_SHA` or `REVIEW_T_EXPECTED_REF` are set in the environment (by `pingpong.py`), verify they match `(start_ref, start_sha)` before reviewing; if not, stop with no edits. Right before `git commit --amend`, re-check that `(current_ref, HEAD)` still matches `(start_ref, start_sha)`. If either changed (another agent committed or switched branches), **abort the amend**, leave edits in the working tree, and report what moved.

If a guard fails, stop after the report, say why — do not edit the tree and do not amend. Tree fixes can still land via selection on that report (`all` / `y` / labels) or `review-and-fix` / polish the tip (new commit).

**Amend when any of:** tree fixes landed, and/or message hygiene needs a rewrite. If neither, stop (clean tip). Working tree changes from this pass must belong in that same commit story.

**Index (multi-agent):** Check `git status` before amend. Leave other agents’ staged/unstaged/untracked paths untouched. Do not `git add -A` / `git add .`. For new untracked paths this pass created, `git add -- <those-paths>` first (pathspec only). Fold this pass with the `--only` forms below — never a plain `git commit --amend` that commits the whole index (that would pick up unrelated staged paths).

**Message on amend** (read the Contributing section of `AGENTS.md` and [git-commits](../git-commits/SKILL.md)):

- Keep the tip’s **story** (same feature/fix subject intent) — do **not** retitle to “review follow-up”
- Apply every reported hygiene finding: wrong/missing gitmoji, subject/body shape, trailer order, strip agent `Co-authored-by`, fix `Reported-by` / `Suggested-by` per AGENTS.md Contributing and git-commits
- `Assisted-by` (do **not** copy a line from an unrelated commit in `git log`):
  - **Hygiene-only** (message rewrite, same tree): keep the tip’s existing `Assisted-by` line(s). Do **not** replace with this session’s model; do **not** add this session if absent (see [message-only rewrite](../git-commits/SKILL.md#message-only-rewrite)).
  - **This session landed tree fixes:** union this session’s `AGENT_NAME:MODEL_VERSION` with the tip’s existing `Assisted-by` lines (one line per pair; dedupe exact duplicates). Do **not** drop the original model.
- Hygiene-only (no pathspec so the index is ignored; do not use `--no-edit`):

```
git commit --amend --only -m "$(cat <<'EOF'
…message…
EOF
)"
```

- With tree fixes (working tree of those paths; unrelated staged paths stay out). Put `-m` / HEREDOC **before** `--`:

```
git commit --amend --only -m "$(cat <<'EOF'
…message…
EOF
)" -- <paths-this-pass-changed>
```

- Prefer `git commit --amend --only --no-edit -- <paths-this-pass-changed>` only when the existing message is already clean, `Assisted-by` already includes this session (no missing union), and you have tree-only changes with no hygiene work

Report the new `HEAD` hash when done (note it replaced the reviewed tip). Then, if this pass landed **tree** fixes, follow [Ping-pong](#ping-pong). Hygiene-only amend does **not** start or continue ping-pong.

### Ping-pong

Bare `t` only. Two agents take turns on the **same tip** until **either** side has **no tree findings**. Message hygiene does not keep the loop alive. After a tree amend, hand off to a matching idle pane and end the turn (do not wait for the other agent, poll `HEAD`, or poll their status), stop if a matching pane is busy, or run the driver on `HEAD` when no pane matches.

If `REVIEW_T_HEADLESS=1` is set, skip this whole section (no pane reuse, no driver) and end the turn after this pass — the outer driver already launches the other agent (see [Headless ping-pong](#headless-ping-pong)).

**Never split a pane or start an agent in a pane.** Reuse an existing pane at most.

**Reuse** another agent pane in this tab, same cwd (`herdr agent list`: same `tab_id` as `$HERDR_TAB_ID`, same `cwd`, different `pane_id`), only when the current pane and that pane strictly match the two currently active entries resolved from `pair.json` (one each, same agent and model, in either order; do not match an inactive peak/off-peak variant):

- Pair resolution: run `python3 .agents/skills/review/pingpong.py --resolve-pair` in the repo when `.agents/skills/review/pair.json` exists, otherwise `python3 ~/.agents/skills/review/pingpong.py --resolve-pair` (pass `--config <path>` if needed).
- Entry: use the resolved `agent` and `model` from `--resolve-pair` (which applies `agent_identity` in `pingpong.py`, using the option forms in [Soft blacklist](#soft-blacklist)).
- Pane: agent from `herdr pane current --current` / `herdr agent list`. Use the same model and effort parsing on the pane’s foreground argv (`herdr pane process-info --pane <id>` → `foreground_processes[].argv`, taking the entry whose `name` matches the pane agent). Compare the resulting model identities for equality. A pane whose model is not visible does not match an entry that specifies a model.
- Among the matching panes, take the first `idle` or `done` one (Herdr reports `done` for the same idle state once unseen background work finishes). If panes match but none is `idle` or `done` (for example `working`, `blocked`, or `unknown`), stop after this pass: do not prompt them and do not run the driver, since a second agent would edit the same tip concurrently. Say which pane is busy.

When matched: `herdr agent prompt <pane_id> 'use the review skill: t'` (no `--wait`), say which pane you handed off to, then end the turn.

Require `HERDR_ENV=1`; without it there is no pane to reuse. Follow [herdr](../herdr/SKILL.md) for CLI and IDs. If a Herdr command fails, report the error and stop — do not claim a handoff.

**Otherwise — no pane matches (not in Herdr, no other agent pane in this tab+cwd, or the pair does not match any) — run the driver on `HEAD`:** the [Pingpong keyword](#pingpong-keyword) path with no task (it checks the soft blacklist, then the amend guards, then runs the command in [Headless ping-pong](#headless-ping-pong)). Report its hash chain and exit code; on exit 2, land a saved tip (step 5) before relaying the `Need user decision.` questions.

After a pane handoff, the next pass on that pane is a later `use the review skill: t` (from them after their tree amend) or `t` (from the user). If they have no tree findings, they stop in their pane and do not prompt you. Do not stay `working` to observe that.

Stop without handoff or driver when **this** pass has **no tree findings** (clean, or hygiene-only amend only).

Re-check amend guards each pass. Design-choice pause still applies (ask — do not guess; no amend and no handoff until the user replies).

### Headless ping-pong

Use when there is no Herdr, when no pane matches the pair, or when you prefer an unattended terminal run over panes. Do not start it while a matching pane is busy (see [Ping-pong](#ping-pong)). The pane handoff stays the default for interactive passes when the pair matches.

Setup: edit `pair.json` next to this skill (tracked in git; a missing or invalid config is a hard error). Schema:

- `agents` — a list of exactly two entries. Each entry is either:
  - a full non-interactive argv list with `"use the review skill: t"` as the final argument, e.g. `["grok", "--model", "grok-4.7", "--reasoning-effort", "high", "--always-approve", "-p", "use the review skill: t"]`, or
  - a UTC peak-hour object `{"default": <argv>, "peak": {"windows": [["HH:MM", "HH:MM"], ...], "days": ["mon", ...], "argv": <argv>}}`. Windows are half-open `[start, end)` in UTC (end may be `24:00`; wrapping overnight when `start > end`); `days` is optional (default: every day; weekday abbreviations `mon`–`sun`, no holiday calendar; for overnight windows it selects the day the window starts). Resolved once at run start.
  Permission bypass is required in every argv (nobody is there to approve prompts).
- `max_passes` — cap on agent passes (default `12`). A pass is one agent run; passes alternate A then B, starting with A.
- `timeout_seconds` — per-pass timeout (default `3600`).
- `worktree` — optional isolation mode (default `"clean"`):
  - `"clean"` — run passes in a fresh detached `git worktree` under `.git/pingpong-worktrees/` so other agents in the main checkout can commit or switch branches freely.
  - `"cow"` — same detached worktree on the same filesystem, plus a copy-on-write clone (`cp -cR` on macOS, `cp --reflink=auto -a` on Linux) of gitignored files/directories from the main checkout. A destination that escapes the worktree or already exists aborts the run.
  - `"none"` — run in-place in the current checkout (still protected by branch + SHA pinning).
- `soft_blacklist` — optional warn-only list (default `[]`; entry shape and matching per [Soft blacklist](#soft-blacklist)). The driver prints a warning for each configured agent argv that matches and continues — it cannot ask; the invoking agent asks the human before launching it.

Run from the repo to review: `python3 .agents/skills/review/pingpong.py` (or `python3 ~/.agents/skills/review/pingpong.py` outside a repo checkout).

The driver reads `pair.json` and alternates the agents for up to `max_passes` passes. It sets `REVIEW_T_HEADLESS=1` to skip Herdr handoffs and passes `REVIEW_T_EXPECTED_SHA` and `REVIEW_T_EXPECTED_REF` to pin each pass to its tip. It checks the branch and SHA before every pass. After a pass returns, it checks the branch again and verifies that any new `HEAD` is a new commit with the same parents as the previous tip. A `HEAD` that points at an earlier tip from this run is rejected, so a reset does not look like an amend.

In `"clean"` or `"cow"` mode, before removing the temp worktree, the driver records `refs/pingpong/<full-start>-to-<full-end>` and prints stderr `pingpong: recorded crash-safety ref <ref>`. That line is not a landing request. On a clean pass or a user-decision stop, after the temp worktree is gone, it lands with `git update-ref` when the original branch is unused and still at the starting SHA, then deletes that ref and prints stdout `pingpong: landed on <branch>`. Otherwise it leaves the ref and prints stdout `pingpong: saved reviewed tip at <ref>`. Follow step 5 only for that stdout line. On failure it keeps the ref and does not land. It retains the temporary worktree if the ref cannot be saved, HEAD cannot be read, HEAD differs from the verified tip, or Git refuses to remove the worktree.

Output streams through. The driver exits early when a pass reports `No tree findings`. If a pass prints `Need user decision.`, the driver exits with code 2 even when the temp worktree was retained, and when the worktree was removed it lands verified amends the same way as a clean finish. The invoking agent lands a saved tip (step 5) before applying the answers out-of-band, then reruns the driver. An agent failure, timeout, output that cannot be drained after process-group cleanup, cleanup failure, or exhaustion of the pass limit produces a nonzero exit code. At the end of a completed review, the driver prints the hash chain. The driver can run for up to `max_passes` × `timeout_seconds`, so start it without a short shell timeout and report the hash chain when it completes.

Stop detection keys off the literal `No tree findings` and `Need user decision.` lines from the bare-`t` report format — contracts defined in [Report, then fix](#report-then-fix); keep those exact strings. If your agents phrase them differently, adjust the driver or accept the `max_passes` cap.

### Pingpong keyword

`pingpong` is an implementation shortcut, not a review selection. Treat the rest of the message as the task to implement (feature, fix, refactor, docs, …). Check [Soft blacklist](#soft-blacklist) first (before any edits or driver run). With no task text, check the bare-`t` amend guards on `HEAD` next; if amend is blocked, say so and stop. Otherwise skip to step 4.

1. Implement the task, following the project's `AGENTS.md`; ask before guessing when it needs a product/design choice.
2. Run the project's documented checks.
3. Read [git-commits](../git-commits/SKILL.md) and land the work as a **new** commit: use the `--only` form and trailers from [Commit the fixes](#commit-the-fixes) (pathspec of the paths this pass changed; never `git add -A` / `git add .`), but pick the gitmoji and subject from the task itself (e.g. `:new:` for a feature), not as a review follow-up. If the task changed nothing, say so and stop (no empty commit). Do not amend the reviewed tip or rewrite history.
4. Record the worktree root (`git rev-parse --show-toplevel`), starting branch or detached state, and full HEAD SHA before running the [headless driver](#headless-ping-pong).
5. If the driver exits 0 or 2 and prints stdout `pingpong: saved reviewed tip at <ref>`, resolve that ref to its commit SHA. Ignore stderr `pingpong: recorded crash-safety ref`. In the recorded worktree, immediately verify the starting branch or detached state and the full HEAD SHA. Run `git status --porcelain=v1 -z --untracked-files=all`. Land when that command succeeds and every record is untracked (`??`), including an empty result. Staged or unstaged changes to tracked paths block landing. An untracked path also blocks when it collides with `<reviewed_sha>` (`git ls-tree -r -z --name-only <reviewed_sha>`): the path is a blob in that tree, a parent of the path is a blob there, or the path is a prefix of a blob there. Compare the NUL-delimited paths. Any other untracked path stays untracked across the checkout. Use the local branch name without the `refs/heads/` prefix. Do this before applying answers on an exit 2 stop, so those answers sit on the verified amends.
   - Branch: `git checkout --no-overwrite-ignore -B <branch> <reviewed_sha>`
   - Detached HEAD: `git checkout --no-overwrite-ignore --detach <reviewed_sha>`

   The checkout flag protects ignored local files that collide with incoming paths. Ignored collisions are absent from the status check and fail at checkout. If a check fails, or checkout fails, leave the tip at the saved ref and report the reason. After a checkout attempt, verify the branch or detached state and HEAD SHA before reporting the outcome. Report any checkout error and the saved ref.
6. Report the implementation commit (when there was a task), the driver's hash chain, and whether the tip was landed or left at `refs/pingpong/…`. If the driver exits 2, land a saved tip first when step 5 applies, then relay the `Need user decision.` questions and wait. On any other nonzero exit, report the failure and leave a saved ref unlanded. Do not hand off to Herdr.

### Amend (opt-in only)

For paths other than bare `t`, amend only if the user explicitly asks **and** all bare-`t` amend guards above hold. Fold **tree** fixes into the reviewed tip; apply message hygiene when the user asked for amend (same message and `--only` rules as [Bare t](#bare-t)).

Otherwise keep the new-commit path and say why amend was skipped.

## Done

- Summarize what changed (brief)
- Hashes:
  - New-commit path: reviewed commit → fix commit (or “clean, no fix commit”)
  - Bare `t` / amend: reviewed tip → new `HEAD` after each amend (or “clean, no amend”). Ping-pong: say whether this pass handed off to a matching idle pane, stopped because a matching pane was busy, ran the driver on `HEAD` (hash chain and exit code), or stopped for no tree findings here. Do not claim the other side’s result unless they already reported it in this pane.
  - Pingpong keyword: implementation commit → driver hash chain and exit code.
