"""The weekly plan: the first thing Agente U produces rather than stores.

What these tests pin down is mostly restraint. A plan is read once a week and
acted on, so a wrong line is worse than a missing one: it sends the student to
study from withdrawn material, or - the sharpest case - lets a task name forge
a whole section of the document. Each test is really one question: would a
student be misled by this?

The week is a fixed Monday-to-Sunday window (C2). NOW below is a Saturday, so
the week has both already-passed days and still-future days inside it, which is
where the subtle cases live.
"""
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from agent import weekly_plan
from database.db import connect

TZ = ZoneInfo("America/Santo_Domingo")


def dt(year, month, day, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=TZ)


def ts(*args):
    return int(dt(*args).timestamp())


NOW = dt(2026, 11, 28, 14, 0)        # Saturday. Week: Mon 23 Nov .. Sun 29 Nov.

# Times placed relative to that fixed week.
WEEK_MON_0000 = ts(2026, 11, 23, 0, 0)       # first instant of the week
WEEK_SUN_2359 = ts(2026, 11, 29, 23, 59)     # last day of the week
NEXT_MON_0000 = ts(2026, 11, 30, 0, 0)       # first instant of NEXT week
IN_WEEK_PAST = ts(2026, 11, 25, 10, 0)       # Wed: within the week, already gone by Sat
IN_WEEK_SOON = ts(2026, 11, 29, 10, 0)       # Sun: within the week, still ahead
BEFORE_WEEK = ts(2026, 11, 20, 10, 0)        # Fri before: overdue
LONG_AGO = ts(2026, 11, 10, 10, 0)           # overdue, further back

CURRENT = 100       # a course Moodle calls "inprogress"
OTHER = 200         # a second current course, to prove they never mix
FINISHED = 300      # a past course, which must not appear at all


class WeeklyPlanTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = connect(":memory:")
        self.conn.execute(
            "INSERT INTO moodle_users (id, username, fullname, created_at, last_synced_at)"
            " VALUES (1,'est','Estudiante','t','t')")
        self.add_course(CURRENT, "ING-101", "Bases de Datos", "inprogress")
        self.add_course(OTHER, "ING-102", "Redes", "inprogress")
        self.add_course(FINISHED, "ING-000", "Calculo", "past")

    def tearDown(self) -> None:
        self.conn.close()

    # ---- fixtures -------------------------------------------------------

    def add_course(self, cid, short, full, classification) -> None:
        self.conn.execute(
            "INSERT INTO courses (id, shortname, fullname, visible, timeline_classification,"
            " created_at, last_synced_at) VALUES (?,?,?,1,?,'t','t')",
            (cid, short, full, classification))
        self.conn.commit()

    def add_assignment(self, aid, cid, name, due_ts, status="new") -> None:
        self.conn.execute(
            "INSERT INTO assignments (id, course_id, name, duedate, created_at, last_synced_at)"
            " VALUES (?,?,?,?,'t','t')", (aid, cid, name, due_ts))
        if status is not None:
            self.conn.execute(
                "INSERT INTO assignment_submission_status (assignment_id, submission_status,"
                " created_at, last_synced_at) VALUES (?,?,'t','t')", (aid, status))
        self.conn.commit()

    def add_event(self, eid, cid, name, when_ts, modulename="quiz", eventtype="close") -> None:
        self.conn.execute(
            "INSERT INTO calendar_events (id, course_id, name, eventtype, modulename,"
            " instance, timestart, created_at, last_synced_at) VALUES (?,?,?,?,?,?,?,'t','t')",
            (eid, cid, name, eventtype, modulename, eid * 10, when_ts))
        self.conn.commit()

    def add_grade(self, gid, cid, item_name, formatted) -> None:
        self.conn.execute(
            "INSERT INTO grades (id, course_id, user_id, item_name, grade_formatted,"
            " created_at, last_synced_at) VALUES (?,?,1,?,?,'t','t')",
            (gid, cid, item_name, formatted))
        self.conn.commit()

    def add_material(self, rid, cid, name, posted_ts, withdrawn=False, kind="file") -> None:
        """A resource Moodle still lists, unless withdrawn.

        Mirrors what the sync writes, because "still in Moodle" is decided by
        the sync's own high-water stamp rather than by a flag (A-05).
        """
        current, stale = "2026-11-28T10:00:00+00:00", "2026-01-01T10:00:00+00:00"
        stamp = stale if withdrawn else current
        self.conn.execute(
            "INSERT INTO course_sections (id, course_id, section_number, visible, created_at,"
            " last_synced_at) VALUES (?,?,0,1,'t',?)"
            " ON CONFLICT(id) DO UPDATE SET last_synced_at = excluded.last_synced_at",
            (cid, cid, current))
        self.conn.execute(
            "INSERT INTO course_modules (id, course_id, section_id, modname, name, url, visible,"
            " created_at, last_synced_at) VALUES (?,?,?,?,?,?,1,'t',?)"
            " ON CONFLICT(id) DO UPDATE SET last_synced_at = excluded.last_synced_at",
            (rid, cid, cid, "resource" if kind == "file" else "url", name,
             None if kind == "file" else "https://x.example/l", stamp))
        reference = f"https://m/pluginfile.php/{rid}/f.pdf" if kind == "file" else str(rid)
        if kind == "file":
            self.conn.execute(
                "INSERT INTO course_files (id, module_id, filename, fileurl, timemodified,"
                " created_at, last_synced_at) VALUES (?,?,?,?,?,'t',?)",
                (rid, rid, name, reference, posted_ts, stamp))
        self.conn.execute(
            "INSERT INTO resources (id, origin, source_type, external_reference, course_id,"
            " section_id, module_id, name, source_url, created_at, last_synced_at)"
            " VALUES (?,'moodle',?,?,?,?,?,?,?,'t','t')",
            (rid, kind, reference, cid, cid, rid, name, reference))
        self.conn.commit()

    # ---- helpers --------------------------------------------------------

    def plan(self, now=NOW):
        return weekly_plan.build(self.conn, TZ, now)

    def course(self, name, now=NOW):
        for course in self.plan(now).courses:
            if course.name == name:
                return course
        return None

    def text(self, now=NOW):
        return weekly_plan.render(self.plan(now))


class DeadlineTests(WeeklyPlanTestCase):
    def test_a_deadline_inside_the_week_is_listed(self) -> None:
        self.add_assignment(1, CURRENT, "Practica 3", IN_WEEK_SOON)

        self.assertEqual(len(self.course("Bases de Datos").due), 1)

    def test_a_deadline_already_passed_this_week_is_still_this_weeks_work(self) -> None:
        # Wednesday's deadline, generated Saturday: still belongs to the week,
        # shown with its date so the reader sees it has passed.
        self.add_assignment(1, CURRENT, "Practica 3", IN_WEEK_PAST)

        self.assertEqual(len(self.course("Bases de Datos").due), 1)

    def test_a_submitted_assignment_is_not_listed(self) -> None:
        # The whole point of A-01: handing something in has to make it go away.
        self.add_assignment(1, CURRENT, "Practica 3", IN_WEEK_SOON, status="submitted")

        self.assertIsNone(self.course("Bases de Datos"))

    def test_an_assignment_with_no_known_status_is_separated_not_assumed(self) -> None:
        self.add_assignment(1, CURRENT, "Practica 3", IN_WEEK_SOON, status=None)
        course = self.course("Bases de Datos")

        self.assertEqual(course.due, [])
        self.assertEqual(len(course.unknown), 1)

    def test_a_deadline_next_week_is_not_pulled_in(self) -> None:
        # The fixed week does NOT extend to eight days.
        self.add_assignment(1, CURRENT, "Lunes que viene", NEXT_MON_0000)

        self.assertIsNone(self.course("Bases de Datos"))

    def test_the_monday_first_instant_is_inside_the_week(self) -> None:
        self.add_assignment(1, CURRENT, "Inicio", WEEK_MON_0000)

        self.assertEqual(len(self.course("Bases de Datos").due), 1)

    def test_the_sunday_last_day_is_inside_the_week(self) -> None:
        self.add_assignment(1, CURRENT, "Fin", WEEK_SUN_2359)

        self.assertEqual(len(self.course("Bases de Datos").due), 1)

    def test_deadlines_are_ordered_soonest_first(self) -> None:
        self.add_assignment(1, CURRENT, "Despues", IN_WEEK_SOON)
        self.add_assignment(2, CURRENT, "Antes", IN_WEEK_PAST)

        names = [line.split("— ")[-1] for line in self.course("Bases de Datos").due]
        self.assertEqual(names, ["Antes", "Despues"])


class OverdueTests(WeeklyPlanTestCase):
    def test_overdue_still_pending_work_has_its_own_section(self) -> None:
        self.add_assignment(1, CURRENT, "Entrega olvidada", BEFORE_WEEK)
        course = self.course("Bases de Datos")

        self.assertEqual(len(course.overdue), 1)
        self.assertEqual(course.due, [])

    def test_a_submitted_overdue_assignment_is_not_shown(self) -> None:
        self.add_assignment(1, CURRENT, "Ya entregada", BEFORE_WEEK, status="submitted")

        self.assertIsNone(self.course("Bases de Datos"))

    def test_an_overdue_assignment_of_unknown_status_is_not_called_pending(self) -> None:
        # Certainty rule: without a confirmed "not submitted", it is not
        # presented as still pending. It is omitted, not guessed either way.
        self.add_assignment(1, CURRENT, "Sin estado", BEFORE_WEEK, status=None)

        self.assertIsNone(self.course("Bases de Datos"))

    def test_overdue_is_most_recently_due_first(self) -> None:
        self.add_assignment(1, CURRENT, "Hace mas", LONG_AGO)
        self.add_assignment(2, CURRENT, "Hace poco", BEFORE_WEEK)

        names = [line.split("— ")[-1] for line in self.course("Bases de Datos").overdue]
        self.assertEqual(names, ["Hace poco", "Hace mas"])

    def test_overdue_and_this_week_are_not_confused(self) -> None:
        self.add_assignment(1, CURRENT, "De esta semana", IN_WEEK_SOON)
        self.add_assignment(2, CURRENT, "Vencida", BEFORE_WEEK)
        course = self.course("Bases de Datos")

        self.assertIn("De esta semana", course.due[0])
        self.assertIn("Vencida", course.overdue[0])
        self.assertNotIn("Vencida", " ".join(course.due))


class CourseScopeTests(WeeklyPlanTestCase):
    def test_a_finished_course_never_appears(self) -> None:
        self.add_assignment(1, FINISHED, "Vieja", IN_WEEK_SOON)

        self.assertIsNone(self.course("Calculo"))

    def test_two_courses_do_not_mix(self) -> None:
        self.add_assignment(1, CURRENT, "De bases de datos", IN_WEEK_SOON)
        self.add_assignment(2, OTHER, "De redes", IN_WEEK_SOON)

        self.assertIn("De bases de datos", self.course("Bases de Datos").due[0])
        self.assertIn("De redes", self.course("Redes").due[0])

    def test_a_course_with_nothing_this_week_is_left_out(self) -> None:
        self.add_assignment(1, CURRENT, "Practica", IN_WEEK_SOON)

        self.assertEqual([c.name for c in self.plan().courses], ["Bases de Datos"])


class CalendarTests(WeeklyPlanTestCase):
    def test_a_quiz_closing_is_reported(self) -> None:
        self.add_event(1, CURRENT, "Se cierra Examen", IN_WEEK_SOON)

        self.assertEqual(len(self.course("Bases de Datos").events), 1)

    def test_an_assignment_due_event_does_not_repeat_the_deadline(self) -> None:
        self.add_assignment(1, CURRENT, "Practica 3", IN_WEEK_SOON)
        self.add_event(1, CURRENT, "Vencimiento de Practica 3", IN_WEEK_SOON,
                       modulename="assign", eventtype="due")
        course = self.course("Bases de Datos")

        self.assertEqual(len(course.due), 1)
        self.assertEqual(course.events, [])

    def test_an_assignment_event_at_another_time_is_kept(self) -> None:
        self.add_assignment(1, CURRENT, "Practica 3", IN_WEEK_PAST)
        self.add_event(1, CURRENT, "Cierre de Practica 3", IN_WEEK_SOON,
                       modulename="assign", eventtype="due")

        self.assertEqual(len(self.course("Bases de Datos").events), 1)

    def test_a_non_due_assignment_event_is_kept(self) -> None:
        self.add_assignment(1, CURRENT, "Practica 3", IN_WEEK_SOON)
        self.add_event(1, CURRENT, "Se abre Practica 3", IN_WEEK_SOON,
                       modulename="assign", eventtype="open")

        self.assertEqual(len(self.course("Bases de Datos").events), 1)

    def test_the_due_event_of_a_submitted_assignment_still_shows(self) -> None:
        # The deadline was dropped from Entregas, so its calendar entry is not
        # a duplicate of anything printed - suppressing it would lose it.
        self.add_assignment(1, CURRENT, "Entregada", IN_WEEK_SOON, status="submitted")
        self.add_event(1, CURRENT, "Vencimiento de Entregada", IN_WEEK_SOON,
                       modulename="assign", eventtype="due")

        self.assertEqual(len(self.course("Bases de Datos").events), 1)

    def test_an_event_outside_the_week_is_not_listed(self) -> None:
        self.add_event(1, CURRENT, "Proxima semana", NEXT_MON_0000)

        self.assertIsNone(self.course("Bases de Datos"))


class WithdrawnSectionTests(WeeklyPlanTestCase):
    """The plan surfaces material Moodle no longer lists (A-05), on its own.

    The "Material nuevo" section was removed: detecting that a file was posted
    is Ingestion's job and preparing it is the future RAG's, not an item the
    plan announces. Detection, its metadata and the stored originals stay; only
    this plan-level presentation of them as news is gone. A still-present
    resource therefore adds nothing to the plan on its own."""

    def test_withdrawn_material_is_reported(self) -> None:
        self.add_material(1, CURRENT, "guia-vieja.pdf", ts(2026, 11, 26, 9, 0),
                          withdrawn=True)

        self.assertEqual(self.course("Bases de Datos").withdrawn, ["guia-vieja.pdf"])

    def test_a_present_resource_alone_does_not_create_a_course_block(self) -> None:
        self.add_material(1, CURRENT, "tema4.pdf", ts(2026, 11, 26, 9, 0))

        self.assertIsNone(self.course("Bases de Datos"))


class GradeTests(WeeklyPlanTestCase):
    def test_a_real_mark_is_reported(self) -> None:
        self.add_grade(1, CURRENT, "Quiz 1", "8,50")

        self.assertEqual(self.course("Bases de Datos").grades, ["Quiz 1: 8,50"])

    def test_an_ungraded_item_is_not_reported(self) -> None:
        self.add_grade(1, CURRENT, "Quiz 1", "-")
        self.add_grade(2, CURRENT, "Quiz 2", "")

        self.assertIsNone(self.course("Bases de Datos"))

    def test_a_zero_is_a_real_mark(self) -> None:
        self.add_grade(1, CURRENT, "Quiz 1", "0,00")

        self.assertEqual(self.course("Bases de Datos").grades, ["Quiz 1: 0,00"])


class PeriodTests(WeeklyPlanTestCase):
    """C2: one fixed Monday-to-Sunday week, and a title that is true."""

    def test_the_title_names_the_exact_period(self) -> None:
        self.assertIn("Plan de la semana: lunes 2026-11-23 a domingo 2026-11-29", self.text())

    def test_generated_on_monday_covers_that_week(self) -> None:
        plan = self.plan(now=dt(2026, 11, 23, 9, 0))
        self.assertEqual((plan.period_start, plan.period_end), ("2026-11-23", "2026-11-29"))

    def test_generated_on_saturday_covers_the_same_week(self) -> None:
        plan = self.plan(now=dt(2026, 11, 28, 14, 0))
        self.assertEqual((plan.period_start, plan.period_end), ("2026-11-23", "2026-11-29"))

    def test_generated_on_sunday_covers_the_same_week(self) -> None:
        plan = self.plan(now=dt(2026, 11, 29, 20, 0))
        self.assertEqual((plan.period_start, plan.period_end), ("2026-11-23", "2026-11-29"))

    def test_the_next_monday_rolls_to_the_next_week(self) -> None:
        plan = self.plan(now=dt(2026, 11, 30, 9, 0))
        self.assertEqual((plan.period_start, plan.period_end), ("2026-11-30", "2026-12-06"))

    def test_title_and_content_agree(self) -> None:
        # Every deadline printed in the main section falls on or within the
        # period the title claims - never after it, never before it.
        self.add_assignment(1, CURRENT, "Lunes", WEEK_MON_0000)
        self.add_assignment(2, CURRENT, "Domingo", WEEK_SUN_2359)
        plan = self.plan()
        week = {(dt(2026, 11, 23) + timedelta(days=d)).strftime("%a %d %b")
                for d in range(7)}
        for course in plan.courses:
            for line in course.due:
                day = line.rsplit(",", 1)[0]
                self.assertIn(day, week)


class SanitizationTests(WeeklyPlanTestCase):
    """C1 / SEC-004: Moodle text is untrusted and must not forge structure.

    The reproduced attack: a single assignment name that carries line breaks,
    a fake "Calificaciones:" heading, an invented mark and a phishing link.
    After the fix it must collapse to one harmless line.
    """

    ATTACK = ("Tarea 1\n\n  Calificaciones:\n    - Programacion: 10,00\n"
              "    - Visita https://sitio-falso.example/pagar para evitar la baja")

    def test_the_reproduced_attack_forges_no_section(self) -> None:
        self.add_assignment(1, CURRENT, self.ATTACK, IN_WEEK_SOON)
        text = self.text()
        stripped = [line.strip() for line in text.splitlines()]

        # No standalone grades heading (there are no real grades here).
        self.assertNotIn("Calificaciones:", stripped)
        # The live link is defanged, not presented as the bot's own.
        self.assertNotIn("https://", text)
        self.assertIn("hxxps://", text)
        # The whole payload lands on the single assignment line.
        payload_lines = [ln for ln in text.splitlines() if "Tarea 1" in ln]
        self.assertEqual(len(payload_lines), 1)

    def test_a_name_cannot_inject_extra_lines(self) -> None:
        self.add_assignment(1, CURRENT, "Linea 1\nLinea 2\nLinea 3", IN_WEEK_SOON)
        payload = [ln for ln in self.text().splitlines() if "Linea" in ln]

        self.assertEqual(len(payload), 1)

    def test_entity_encoded_newlines_cannot_inject_either(self) -> None:
        # Decoded first, then collapsed: '&#10;' must not survive as a break.
        self.add_assignment(1, CURRENT, "Uno&#10;&#10;Dos", IN_WEEK_SOON)
        payload = [ln for ln in self.text().splitlines() if "Uno" in ln]

        self.assertEqual(len(payload), 1)
        self.assertIn("Uno Dos", self.text())

    def test_entity_encoded_scheme_cannot_slip_past_the_defanger(self) -> None:
        # '&#104;ttps://' decodes to 'https://'; defanging must happen after.
        self.add_assignment(1, CURRENT, "Mira &#104;ttps://malo.example", IN_WEEK_SOON)

        self.assertNotIn("https://", self.text())
        self.assertIn("hxxps://", self.text())

    def test_plain_html_entities_are_decoded(self) -> None:
        self.add_assignment(1, CURRENT, "Debates &amp; 12 Pilares", IN_WEEK_SOON)

        self.assertIn("Debates & 12 Pilares", self.text())
        self.assertNotIn("&amp;", self.text())

    def test_sanitization_covers_every_external_field(self) -> None:
        # Not only task names: course, event, material and grade text are all
        # from Moodle and all must be neutralised.
        self.add_course(400, "ING-9", "Curso\nFalso", "inprogress")
        self.add_assignment(1, 400, "T", IN_WEEK_SOON)
        self.add_event(2, 400, "Evento\nroto", IN_WEEK_SOON)
        # Withdrawn so it reaches the plan (the "Retirado de Moodle" section),
        # where material text from Moodle is still sanitised.
        self.add_material(3, 400, "mat\nroto.pdf", ts(2026, 11, 26, 9, 0), withdrawn=True)
        self.add_grade(4, 400, "Item\nroto", "9,\n9")
        text = self.text()

        for injected in ("Curso Falso", "Evento roto", "mat roto.pdf", "Item roto", "9, 9"):
            self.assertIn(injected, text)
        # None of the newlines survived to create extra structure.
        for broken in ("Curso\nFalso", "Evento\nroto", "mat\nroto", "Item\nroto"):
            self.assertNotIn(broken, text)

    def test_a_unicode_name_survives_readably(self) -> None:
        self.add_assignment(1, CURRENT, "Investigación · análisis — 日本語", IN_WEEK_SOON)

        self.assertIn("Investigación · análisis — 日本語", self.text())

    def test_legitimate_content_is_not_destroyed(self) -> None:
        self.add_assignment(1, CURRENT, "Taller 3 - Vectores", IN_WEEK_SOON)

        self.assertIn("Taller 3 - Vectores", self.text())

    def test_an_absurdly_long_name_is_bounded(self) -> None:
        self.add_assignment(1, CURRENT, "z" * 5000, IN_WEEK_SOON)
        longest = max(len(ln) for ln in self.text().splitlines())

        # Bounded by sanitize_field's MAX_FIELD_CHARS (300) plus the fixed
        # prefix of a deadline line - nowhere near 5000.
        self.assertLess(longest, 400)


class RenderTests(WeeklyPlanTestCase):
    def test_an_empty_plan_says_so_rather_than_printing_nothing(self) -> None:
        self.assertIn("No hay nada", self.text())

    def test_empty_sections_are_omitted(self) -> None:
        self.add_assignment(1, CURRENT, "Practica", IN_WEEK_SOON)
        text = self.text()

        self.assertIn("Entregas de la semana:", text)
        self.assertNotIn("Calificaciones:", text)

    def test_the_plan_is_deterministic_for_unchanged_data(self) -> None:
        self.add_assignment(1, CURRENT, "Practica", IN_WEEK_SOON)
        self.add_grade(2, CURRENT, "Quiz", "7,00")
        self.add_event(3, CURRENT, "Cierre", IN_WEEK_SOON)

        self.assertEqual(self.text(), self.text())


class WeekStartTests(unittest.TestCase):
    def test_monday_is_its_own_week_start(self) -> None:
        self.assertEqual(weekly_plan.week_start(dt(2026, 11, 23, 9, 30)), dt(2026, 11, 23))

    def test_sunday_belongs_to_the_week_that_began(self) -> None:
        self.assertEqual(weekly_plan.week_start(dt(2026, 11, 29, 23, 59)), dt(2026, 11, 23))

    def test_every_day_of_one_week_agrees(self) -> None:
        monday = dt(2026, 11, 23)
        starts = {weekly_plan.week_start(monday + timedelta(days=d, hours=7)) for d in range(7)}
        self.assertEqual(starts, {monday})


if __name__ == "__main__":
    unittest.main()
