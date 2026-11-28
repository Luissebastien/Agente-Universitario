"""The weekly plan: the first thing Agente U produces rather than stores.

Everything before this collects, processes and reminds. This takes what is
already known and turns it into something a student reads once a week and
acts on.

Deliberately deterministic - no model, no retrieval, nothing inferred. Every
line traces to a row the Read Model returned, so a wrong line means wrong
data, never a wrong guess. That is also what makes the scheduling, the review
and the delivery around it worth proving before anything harder is attached
to them.

Two rules it keeps:

  * What is not known is said, not filled in. An assignment whose submission
    status Moodle never reported is listed as unknown rather than assumed
    pending; a plan that invents a deadline is worse than one that admits a
    gap.
  * Courses never mix. Every section is built per course from rows already
    filtered by course_id.
"""
from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo

from read_model import AcademicReadModel, is_assignment_pending

# How far ahead the plan looks. A week plus a day: the extra day is what
# stops a Monday deadline from appearing for the first time on the Monday.
PLAN_DAYS = 8

# Materials newer than this are called new. Matches the cadence, so nothing
# is reported twice and nothing falls between two plans.
NEW_MATERIAL_DAYS = 7

# Grade values Moodle uses for "not graded yet". Listing those is noise: a
# course with eleven ungraded items would bury the two that have a mark.
_NO_GRADE = {"-", "", "–"}


@dataclass(frozen=True)
class PlanCourse:
    """One course's part of the plan. Empty sections are kept out by render."""

    name: str
    due: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    materials: list[str] = field(default_factory=list)
    withdrawn: list[str] = field(default_factory=list)
    grades: list[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not any((self.due, self.unknown, self.events,
                        self.materials, self.withdrawn, self.grades))


@dataclass(frozen=True)
class WeeklyPlan:
    generated_for: str          # the Monday this plan covers, as YYYY-MM-DD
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
    """Assemble the plan from what is stored. Reads only; never calls Moodle."""
    read_model = AcademicReadModel(conn)
    now_ts = int(now.timestamp())
    horizon = int((now + timedelta(days=PLAN_DAYS)).timestamp())
    material_cutoff = int((now - timedelta(days=NEW_MATERIAL_DAYS)).timestamp())

    courses = []
    for course in read_model.get_current_courses():
        upcoming = [
            a for a in read_model.get_assignments(course.id)
            if a.duedate and now_ts <= a.duedate <= horizon
        ]
        outstanding = [a for a in upcoming
                       if is_assignment_pending(a.duedate, a.submission_status, now_ts)]
        unconfirmed = [a for a in upcoming if a.submission_status is None]
        # Only deadlines this plan actually prints. Built here rather than
        # from `upcoming` so that a submitted assignment - dropped from the
        # lists below - does not silently suppress its own calendar entry as
        # a duplicate of a line that was never written.
        shown_deadlines = {a.duedate for a in (*outstanding, *unconfirmed)}
        new_material, withdrawn = _materials(read_model, course.id, material_cutoff)
        courses.append(PlanCourse(
            name=_text(course.fullname),
            due=_lines(outstanding, tz),
            unknown=_lines(unconfirmed, tz),
            events=_events(read_model, course.id, now_ts, horizon, tz, shown_deadlines),
            materials=new_material,
            withdrawn=withdrawn,
            grades=_grades(read_model, course.id),
        ))
    return WeeklyPlan(
        generated_for=f"{week_start(now):%Y-%m-%d}",
        generated_at=f"{now:%Y-%m-%d %H:%M}",
        courses=[c for c in courses if not c.is_empty],
    )


def _when(timestamp: int, tz: tzinfo) -> str:
    return f"{datetime.fromtimestamp(timestamp, tz):%a %d %b, %H:%M}"


def _text(value: str | None) -> str:
    """Moodle returns names HTML-escaped, so '&' arrives as '&amp;'. The plan
    is plain text read by a person, not markup."""
    return html.unescape(value or "").strip()


def _lines(assignments, tz) -> list[str]:
    """Deadlines as text, soonest first.

    Shared by both deadline sections. They differ only in which assignments
    reach them: outstanding ones, and ones whose submission status Moodle
    never reported. The second are kept apart rather than assumed pending
    (DEC-013 fails closed) - the student is told what the system does not
    know instead of being nagged about something they may have handed in.
    """
    return [f"{_when(a.duedate, tz)} — {_text(a.name)}"
            for a in sorted(assignments, key=lambda a: a.duedate)]


def _events(read_model, course_id, now_ts, horizon, tz, due_times) -> list[str]:
    """Calendar entries that say something the deadline list did not.

    Moodle raises a 'due' event for every assignment deadline, so without
    this every deadline appears twice under two headings. Events for other
    activities are kept and matter: a quiz closing is a real deadline that
    nothing else in this plan reports, because quizzes are not assignments.

    Matched on the deadline rather than on an id: the event's `instance` is
    the course-module id, and the assignments table stores only the
    assignment id, so there is nothing to join on. An assignment 'due' event
    at the same moment as a deadline already listed for the same course IS
    that deadline - that is what the event means.
    """
    events = read_model.get_course_calendar_events(course_id, now_ts, horizon)
    return [
        f"{_when(e.timestart, tz)} — {_text(e.name)}"
        for e in sorted(events, key=lambda e: e.timestart)
        if not (e.modulename == "assign" and e.eventtype == "due"
                and e.timestart in due_times)
    ]


def _materials(read_model, course_id, cutoff: int) -> tuple[list[str], list[str]]:
    """(new this week, withdrawn from Moodle), from one pass over the course.

    **New** is what Moodle says the teacher posted or changed inside the
    window - posted_at, never ingested_at. ingested_at is when this system
    downloaded the file, and the two differ exactly where it matters most:
    on the first sync of a term every resource is freshly ingested, so
    ingested_at announced a hundred new materials in courses where nothing
    had been posted at all.

    A resource whose posting date is unknown (posted_at is None - every 'url'
    resource, since Moodle returns no timemodified for one) is left out
    instead of being guessed at in either direction. It is not called new,
    and nothing pretends to know it is old. The honest cost is that a link
    added this week goes unreported; that is recorded as A-08 rather than
    papered over, and it is fixable in the sync, not here.

    **Withdrawn** is material Moodle no longer lists (A-05), worth a heading
    of its own: a teacher replacing a guide with a corrected one is exactly
    the case where studying from the old copy goes wrong, and the student is
    the only one who can judge whether that matters.
    """
    new, withdrawn = [], []
    for m in read_model.get_course_materials(course_id):
        if not m.still_in_moodle:
            withdrawn.append(_text(m.name))
        elif m.posted_at is not None and m.posted_at >= cutoff:
            new.append(_text(m.name))
    return sorted(new), sorted(withdrawn)


def _grades(read_model, course_id) -> list[str]:
    """Only items that actually carry a mark."""
    return [f"{_text(g.item_name)}: {g.grade_formatted}"
            for g in read_model.get_grades(course_id)
            if g.item_name and (g.grade_formatted or "").strip() not in _NO_GRADE]


def render(plan: WeeklyPlan) -> str:
    """The plan as plain text. No markup: it has to read the same in a
    terminal, in a file and in a chat message."""
    lines = [f"Plan de la semana del {plan.generated_for}", ""]
    if plan.is_empty:
        lines += ["No hay nada pendiente ni nuevo esta semana.", ""]
    for course in plan.courses:
        lines.append(course.name)
        lines.append("-" * len(course.name))
        _section(lines, "Entregas", course.due)
        _section(lines, "Entregas sin estado confirmado en Moodle", course.unknown)
        _section(lines, "Calendario", course.events)
        _section(lines, "Material nuevo", course.materials)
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
