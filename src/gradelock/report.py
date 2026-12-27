"""Turn results into something a person reads: a terminal table, and Markdown for a CI job summary.

Nothing here decides anything. Verdicts come from `replay`, requirements from `policy`,
and changes between two runs from `compare`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from gradelock import context, evidence, replay
from gradelock.cases import CURRENT, UNREVIEWED
from gradelock.compare import PROMINENT, Change
from gradelock.evidence import EvidencePolicy
from gradelock.harbor import printable

RESULT_HEADERS = ("status", "case", "claim", "review", "outcome", "evidence of", "runs", "a/r/u", "time")
CHANGE_HEADERS = ("case", "base", "head", "change")
COVERAGE_ORDER = ("reviewed", "synthetic", "proposed", "retired", "known_defects", "stale", "skipped", "inconclusive")
MAX_NOTE_CHARS = 2000
NAMES_SHOWN = 8
PLAYED_BACK = "a recording shows what a grader did once, and confirms nothing about what it does now"
SIMULATION = (
    "SIMULATION: recordings played back are given a status as if they were trials (--simulation). Nothing below "
    "is evidence about a grader as it is now."
)
NO_CONTEXT = ("case records no execution context", "cases record no execution context")
NO_CONTEXT_MEANS = " (a change to the task's run settings would not show; not recorded is not the same as changed)"
CONTEXT_UNKNOWN = ("case's run settings are not known", "cases' run settings are not known")
CONTEXT_UNKNOWN_MEANS = " (the task's task.toml cannot be read, or two of its settings share a name)"
CONTEXT_HINT = (
    "the reviews still stand: run settings are no part of what a review signs. Record them as they are now with "
    "`gradelock cases revalidate`"
)
MARKDOWN_PUNCTUATION = re.compile(r"([\\`*_{}\[\]()<>#+!|~])")


def _plain(text: object) -> str:
    """A reason or a known-defect record on one printable line. Both can hold text from a container or a case file."""
    return printable(str(text), MAX_NOTE_CHARS)


def _as_markdown_text(text: str) -> str:
    """Text shown as it is in a job summary: no HTML, no image, no link and no heading of its own."""
    return MARKDOWN_PUNCTUATION.sub(r"\\\1", text.replace("&", "&amp;"))


def _review_label(result: replay.CaseResult) -> str:
    state = str(result.review.get("state", ""))
    if state == CURRENT:
        return result.review_status
    return "proposed" if state == UNREVIEWED else state


def _result_rows(results: Sequence[replay.CaseResult]) -> list[tuple[str, ...]]:
    rows = []
    for result in results:
        spread = replay.distribution(result.runs)
        rows.append(
            (
                result.status,
                result.case_id,
                result.claim,
                _review_label(result),
                result.outcome,
                result.target_evidence.replace("_", " ") or "-",
                str(spread["runs"]),
                f"{spread['accepted']}/{spread['rejected']}/{spread['undetermined']}",
                f"{sum(run.observation.seconds for run in result.runs):.0f}s",
            )
        )
    return rows


def _aligned(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    widths = [max(len(row[column]) for row in (headers, *rows)) for column in range(len(headers))]
    return [
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in (headers, *rows)
    ]


def _markdown_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    def line(cells: Sequence[str]) -> str:
        return "| " + " | ".join(cell.replace("|", "\\|") for cell in cells) + " |"

    return [line(headers), line(["---"] * len(headers)), *(line(row) for row in rows)]


def _notes(results: Sequence[replay.CaseResult]) -> list[str]:
    return [
        f"{result.case_id}: {_plain(result.reason)}"
        + (f" [{_plain(result.known_defect)}]" if result.known_defect else "")
        for result in results
        if result.status != replay.PASS or "note:" in result.reason
    ]


def _counted(names: Sequence[str], one: str, many: str) -> str:
    more = f" and {len(names) - NAMES_SHOWN} more" if len(names) > NAMES_SHOWN else ""
    return f"{len(names)} {one if len(names) == 1 else many}: {', '.join(names[:NAMES_SHOWN])}{more}"


def context_notes(results: Sequence[replay.CaseResult]) -> list[str]:
    """What to say about run settings that are not the ones on record. Nothing when every case's are."""
    by_state = {
        state: [result.case_id for result in results if result.context == state]
        for state in (context.UNRECORDED, context.UNKNOWN)
    }
    notes = [
        f"{result.case_id}: changed since it was recorded: {_plain('; '.join(result.context_changes))}"
        for result in results
        if result.context == context.CHANGED
    ]
    if by_state[context.UNRECORDED]:
        notes.append(_counted(by_state[context.UNRECORDED], *NO_CONTEXT) + NO_CONTEXT_MEANS)
    if by_state[context.UNKNOWN]:
        notes.append(_counted(by_state[context.UNKNOWN], *CONTEXT_UNKNOWN) + CONTEXT_UNKNOWN_MEANS)
    return [*notes, CONTEXT_HINT] if notes else []


def _summary(results: Sequence[replay.CaseResult]) -> str:
    counts = {status: sum(r.status == status for r in results) for status in dict.fromkeys(r.status for r in results)}
    made = sum(len(result.runs) for result in results)
    seconds = sum(run.observation.seconds for result in results for run in result.runs)
    statuses = ", ".join(f"{count} {status}" for status, count in counts.items()) or "no cases"
    recorded = sum(run.observation.recorded for result in results for run in result.runs)
    if recorded:
        runs = f"{made} runs, {recorded} of them recordings played back and not trials run now; {PLAYED_BACK}"
        return f"summary: {statuses} ({runs}, {seconds:.0f}s)"
    return f"summary: {statuses} ({made} Harbor runs, {seconds:.0f}s)"


def coverage_line(coverage: Mapping[str, int]) -> str:
    """What the run actually protected, and what it left out, in one line."""
    rest = ", ".join(f"{coverage[key]} {key.replace('_', ' ')}" for key in COVERAGE_ORDER)
    return (
        f"coverage: {coverage['enforced']} enforced, {coverage['protected']} of them graded correctly "
        f"({coverage.get('requirement_verified', 0)} through tests the case names); "
        f"{coverage['selected']} selected of {coverage['discovered']} found: {rest}"
    )


def evidence_lines(coverage: Mapping[str, int], rules: EvidencePolicy | None) -> list[str]:
    """What the verdicts rest on: trials run now and recordings, what was confirmed, and the policy used."""
    lines = []
    if "fresh_runs" in coverage:  # a coverage count from before 0.3.0 does not hold these
        lines.append(
            f"trials: {coverage['fresh_runs']} fresh, {coverage['recorded_runs']} recordings played back, "
            f"{coverage['infrastructure_failures']} infrastructure failures; "
            f"{coverage['independent_confirmations']} verdicts confirmed by trials run now, "
            f"{coverage['unconfirmed_findings']} findings not confirmed"
        )
    return [*lines, *([f"evidence policy: {evidence.describe(rules)}"] if rules is not None else [])]


def _is_simulation(rules: EvidencePolicy | None, results: Sequence[replay.CaseResult]) -> bool:
    """Whether a recording was given a status here. A simulation in which every trial was run now is not one."""
    played = any(run.observation.recorded for result in results for run in result.runs)
    return rules is not None and rules.recordings == evidence.SIMULATED and played


def render(
    results: Sequence[replay.CaseResult],
    coverage: Mapping[str, int] | None = None,
    problems: Sequence[str] = (),
    rules: EvidencePolicy | None = None,
) -> str:
    """A table of results, the reason for every row that is not a plain pass, and what the run protected."""
    notes = [f"  {note}" for note in _notes(results)]
    lines = [SIMULATION, ""] if _is_simulation(rules, results) else []
    lines += [*_aligned(RESULT_HEADERS, _result_rows(results)), *(["", "details:", *notes] if notes else [])]
    settings = [f"  {note}" for note in context_notes(results)]
    lines += ["", "execution context:", *settings] if settings else []
    lines += ["", _summary(results)]
    if coverage is not None:
        lines += [*evidence_lines(coverage, rules), coverage_line(coverage)]
    if problems:
        lines += ["", "requirements not met:", *(f"  {problem}" for problem in problems)]
    return "\n".join(lines)


def markdown(
    title: str,
    results: Sequence[replay.CaseResult],
    coverage: Mapping[str, int],
    problems: Sequence[str],
    code: int,
    rules: EvidencePolicy | None = None,
) -> str:
    """The same report as Markdown, for a GitHub job summary."""
    lines = [f"### {title}", "", *([f"**{SIMULATION}**", ""] if _is_simulation(rules, results) else [])]
    lines += [f"Exit code **{code}**. {_summary(results)}", ""]
    lines += [*(f"- {line}" for line in (*evidence_lines(coverage, rules), coverage_line(coverage))), ""]
    lines += _markdown_table(RESULT_HEADERS, _result_rows(results))
    if problems:
        lines += ["", "**Requirements not met**", "", *(f"- {problem}" for problem in problems)]
    settings = context_notes(results)
    if settings:
        lines += ["", "**Execution context**", "", *(f"- {_as_markdown_text(note)}" for note in settings)]
    notes = _notes(results)
    if notes:
        escaped = [f"- {_as_markdown_text(note)}" for note in notes]
        lines += ["", "<details><summary>Details</summary>", "", *escaped, "", "</details>"]
    return "\n".join(lines) + "\n"


def _change_rows(changes: Sequence[Change]) -> list[tuple[str, ...]]:
    return [(change.case_id, change.base, change.head, change.change.replace("_", " ").upper()) for change in changes]


def comparison_line(counts: Mapping[str, int]) -> str:
    """The comparison in one line, from the same numbers comparison.json holds. Counts of zero are left out."""
    shown = [f"{key.replace('_', ' ')} {count}" for key, count in counts.items() if count or key == "comparable"]
    return f"summary: {', '.join(shown)}"


def _attention(changes: Sequence[Change]) -> list[str]:
    """The changes a reader must not miss, by kind and most serious first."""
    by_kind = {kind: [change.case_id for change in changes if change.change == kind] for kind in PROMINENT}
    return [f"{kind.replace('_', ' ').upper()}: {', '.join(names)}" for kind, names in by_kind.items() if names]


def render_comparison(
    changes: Sequence[Change], counts: Mapping[str, int], remarks: Sequence[str] = (), unmet: Sequence[str] = ()
) -> str:
    """What changed between a base run and a head run, case by case."""
    details = [f"  {change.case_id}: {_plain(change.note)}" for change in changes if change.note]
    attention = [f"  {line}" for line in _attention(changes)]
    lines = [*_aligned(CHANGE_HEADERS, _change_rows(changes)), *(["", "details:", *details] if details else [])]
    lines += ["", "needs attention:", *attention] if attention else []
    lines += ["", "notes:", *(f"  {remark}" for remark in remarks)] if remarks else []
    lines += ["", comparison_line(counts)]
    lines += ["", "requirements not met:", *(f"  {problem}" for problem in unmet)] if unmet else []
    return "\n".join(lines)


def markdown_comparison(
    title: str,
    changes: Sequence[Change],
    code: int,
    counts: Mapping[str, int],
    remarks: Sequence[str] = (),
    unmet: Sequence[str] = (),
) -> str:
    lines = [f"### {title}", "", f"Exit code **{code}**. {comparison_line(counts)}", ""]
    attention = _attention(changes)
    lines += (
        ["**Needs attention**", "", *(f"- {_as_markdown_text(line)}" for line in attention), ""] if attention else []
    )
    lines += _markdown_table(CHANGE_HEADERS, _change_rows(changes))
    if unmet:
        lines += ["", "**Requirements not met**", "", *(f"- {_as_markdown_text(problem)}" for problem in unmet)]
    if remarks:
        lines += ["", "**Notes**", "", *(f"- {_as_markdown_text(remark)}" for remark in remarks)]
    details = [
        f"- {_as_markdown_text(f'{change.case_id}: {_plain(change.note)}')}" for change in changes if change.note
    ]
    if details:
        lines += ["", "<details><summary>Details</summary>", "", *details, "", "</details>"]
    return "\n".join(lines) + "\n"
