"""The weekly plan: the first thing Agente U produces rather than stores.

Everything before this collects, processes and reminds. This takes what is
already known and turns it into something a student reads once a week and
acts on.

Deliberately deterministic - no model, no retrieval, nothing inferred. Every
line traces to a row the Read Model returned, so a wrong line means wrong
data, never a wrong guess. That is also what makes the scheduling, the review
and the delivery around it worth proving before anything harder is attached
to them.

Three rules it keeps:

  * What is not known is said, not filled in. An assignment whose submission
    status Moodle never reported is listed as unknown rather than assumed
    pending; a plan that invents a deadline is worse than one that admits a
    gap. The same rule governs overdue work: it is shown as still pending
    only when Moodle actually confirms it was not handed in.
  * Courses never mix. Every section is built per course from rows already
    filtered by course_id.
  * Nothing external forges structure. Course, assignment, material, event
    and grade text all come from Moodle, which is untrusted (SEC-004), so
    every such value passes through the same sanitiser the notifications use
    before it reaches the page. A task name cannot add a heading, a line or a
    live link the plan did not write itself.
"""
from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo

from notifications.reminders import sanitize_field
from read_model import AcademicReadModel

# The plan covers one fixed Monday-to-Sunday week (C2). Not a rolling window:
# a plan generated on any day of the week names, and covers, the same seven
# days, so two runs in one week are the same plan and its title is true.
WEEK_DAYS = 7

# Grade values Moodle uses for "not graded yet". Listing those is noise: a
# course with eleven ungraded items would bury the two that have a mark.
_NO_GRADE = {"-", "", "–"}


@dataclass(frozen=True)
class PlanCourse:
    """One course's part of the plan. Empty sections are kept out by render."""

    name: str
    due: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    overdue: list[str] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    withdrawn: list[str] = field(default_factory=list)
    grades: list[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not any((self.due, self.unknown, self.overdue, self.events,
                        self.withdrawn, self.grades))


@dataclass(frozen=True)
class WeeklyPlan:
    period_start: str           # Monday of the covered week, YYYY-MM-DD
    period_end: str             # Sunday of the covered week, YYYY-MM-DD
    generated_at: str           # local time it was built
    courses: list[PlanCourse]

    @property
    def is_empty(self) -> bool:
        return all(course.is_empty for course in self.courses)


def week_start(moment: datetime) -> datetime:
    """Midnight on the Monday of this moment's week, in its own timezone."""
    monday = moment - timedelta(days=moment.weekday())
    return monday.replace(hour=0, minute=0, second=0, microsecond=0)


def build(conn, tz: tzinfo, now: datetime) -> WeeklyPlan:
    """Assemble the plan from what is stored. Reads only; never calls Moodle.

    The covered week is [Monday 00:00, next Monday 00:00) in `tz`. Deadlines
    and calendar entries fall inside it; still-pending work that was due
    before it gets its own section.
    """
    read_model = AcademicReadModel(conn)
    start = week_start(now)
    end = start + timedelta(days=WEEK_DAYS)
    start_ts = int(start.timestamp())
    end_ts = int(end.timestamp())          # exclusive: belongs to next week
    last_ts = end_ts - 1                    # Sunday 23:59:59, inclusive

    courses = []
    for course in read_model.get_current_courses():
        due, unknown, overdue = _assignments(
            read_model.get_assignments(course.id), start_ts, end_ts)
        # Only the deadlines this plan actually prints inside the week - which
        # is exactly the set a calendar 'due' event could duplicate. Built
        # from the printed lists, not from every assignment, so a submitted
        # one (dropped from `due`) does not suppress its own calendar entry as
        # a duplicate of a line that was never written.
        shown_deadlines = {a.duedate for a in (*due, *unknown)}
        courses.append(PlanCourse(
            name=_text(course.fullname),
            due=_lines(due, tz),
            unknown=_lines(unknown, tz),
            overdue=_lines(overdue, tz, reverse=True),
            events=_events(read_model, course.id, start_ts, last_ts, tz, shown_deadlines),
            withdrawn=_withdrawn(read_model, course.id),
            grades=_grades(read_model, course.id),
        ))
    return WeeklyPlan(
        period_start=f"{start:%Y-%m-%d}",
        period_end=f"{start + timedelta(days=WEEK_DAYS - 1):%Y-%m-%d}",
        generated_at=f"{now:%Y-%m-%d %H:%M}",
        courses=[c for c in courses if not c.is_empty],
    )


def _assignments(assignments, start_ts, end_ts):
    """Split a course's assignments into (due this week, unknown, overdue).

    One pass, so the three buckets and the deduplication set in build() cannot
    drift. The predicate is membership in the fixed week, not distance from
    `now`: a deadline earlier this week is still this week's work and stays in
    `due`, shown with its date so the reader can see it has passed.

      * due this week + status known + not submitted  -> due
      * due this week + status never synced            -> unknown
      * due this week + submitted                      -> dropped (A-01)
      * due before this week + known + not submitted   -> overdue
      * due before this week + unknown or submitted    -> dropped

    Overdue is only ever asserted when Moodle confirms the work was not handed
    in (DEC-013 fails closed): an overdue assignment whose status was never
    synced is not presented as pending, because we cannot say that it is.
    """
    due, unknown, overdue = [], [], []
    for a in assignments:
        if not a.duedate:
            continue
        if start_ts <= a.duedate < end_ts:
            if a.submission_status is None:
                unknown.append(a)
            elif a.submission_status != "submitted":
                due.append(a)
        elif a.duedate < start_ts:
            if a.submission_status is not None and a.submission_status != "submitted":
                overdue.append(a)
    return due, unknown, overdue


def _when(timestamp: int, tz: tzinfo) -> str:
    return f"{datetime.fromtimestamp(timestamp, tz):%a %d %b, %H:%M}"


def _text(value: str | None) -> str:
    """One field from Moodle, made safe to place in the plan.

    Moodle returns names HTML-escaped, so '&' arrives as '&amp;'; the plan is
    plain text read by a person, so that is unescaped first. Then the result
    goes through the notifications' own sanitiser (SEC-004): entities are
    decoded BEFORE sanitising, so '&#10;' cannot smuggle a line break and
    '&#104;ttp://' cannot smuggle a scheme past the defanger. Whitespace
    collapses to single spaces (no injected headings or sections), URL schemes
    are defanged (no live link presented as the bot's own), and the length is
    bounded.

    Used for display only. The deduplication and grade-filtering logic read
    the raw timestamps and raw grade values, never this text.
    """
    return sanitize_field(html.unescape(value or ""))


def _lines(assignments, tz, *, reverse: bool = False) -> list[str]:
    """Deadlines as text. Soonest first, or most-recent first for overdue.

    Overdue is ordered most-recently-due first (`reverse`): the deadline that
    just passed is the one most likely still worth handing in late, so it
    leads rather than being buried under work from the start of the term.
    """
    return [f"{_when(a.duedate, tz)} — {_text(a.name)}"
            for a in sorted(assignments, key=lambda a: a.duedate, reverse=reverse)]


def _events(read_model, course_id, start_ts, last_ts, tz, due_times) -> list[str]:
    """Calendar entries within the week that say something the deadlines did not.

    Moodle raises a 'due' event for every assignment deadline, so without this
    every deadline would appear twice under two headings. Events for other
    activities are kept and matter: a quiz closing is a real deadline that
    nothing else in this plan reports, because quizzes are not assignments.

    Matched on the deadline rather than on an id: the event's `instance` is
    the course-module id, and the assignments table stores only the assignment
    id, so there is nothing to join on. An assignment 'due' event at the same
    moment as a deadline already listed for this course IS that deadline -
    that is what the event means.
    """
    events = read_model.get_course_calendar_events(course_id, start_ts, last_ts)
    return [
        f"{_when(e.timestart, tz)} — {_text(e.name)}"
        for e in sorted(events, key=lambda e: e.timestart)
        if not (e.modulename == "assign" and e.eventtype == "due"
                and e.timestart in due_times)
    ]


def _withdrawn(read_model, course_id) -> list[str]:
    """Material Moodle no longer lists (A-05), worth a heading of its own.

    A teacher replacing a guide with a corrected one is exactly the case where
    studying from the old copy goes wrong, and the student is the only one who
    can judge whether that matters. `still_in_moodle` carries the flag; the
    content was legitimately available to this student, so it is shown marked
    rather than hidden.

    This reads `get_course_materials`, the Read Model's view over Ingestion's
    resources; that detection, its `posted_at`/provenance metadata and the
    stored originals are untouched by the plan and remain available to future
    consumers.
    """
    return sorted(
        _text(m.name)
        for m in read_model.get_course_materials(course_id)
        if not m.still_in_moodle
    )


def _grades(read_model, course_id) -> list[str]:
    """Only items that actually carry a mark.

    The filter reads the raw grade value ("-" is Moodle's "not graded yet");
    only the displayed strings are sanitised, so the decision is never made on
    sanitised text.
    """
    return [f"{_text(g.item_name)}: {_text(g.grade_formatted)}"
            for g in read_model.get_grades(course_id)
            if g.item_name and (g.grade_formatted or "").strip() not in _NO_GRADE]


def render(plan: WeeklyPlan) -> str:
    """The plan as plain text. No markup: it has to read the same in a
    terminal, in a file and in a chat message."""
    lines = [f"Plan de la semana: lunes {plan.period_start} a domingo {plan.period_end}", ""]
    if plan.is_empty:
        lines += ["No hay nada pendiente ni vencido esta semana.", ""]
    for course in plan.courses:
        lines.append(course.name)
        lines.append("-" * len(course.name))
        _section(lines, "Entregas de la semana", course.due)
        _section(lines, "Entregas sin estado confirmado en Moodle", course.unknown)
        _section(lines, "Pendientes vencidas de semanas anteriores", course.overdue)
        _section(lines, "Calendario", course.events)
        _section(lines, "Retirado de Moodle", course.withdrawn)
        _section(lines, "Calificaciones", course.grades)
        lines.append("")
    lines.append(f"Generado el {plan.generated_at} a partir de lo ya sincronizado.")
    return "\n".join(lines)


def _section(lines: list[str], title: str, items: list[str]) -> None:
    if not items:
        return
    lines.append(f"  {title}:")
    lines += [f"    - {item}" for item in items]
    lines.append("")
