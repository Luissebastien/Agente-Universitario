"""The weekly plan: the first thing Agente U produces rather than stores.

What these tests pin down is mostly about restraint. A plan is read once a
week and acted on, so a wrong line is worse than a missing one: it sends the
student to study from withdrawn material, or tells them a hundred things are
new when nothing is. Each test below is really one question - would a student
be misled by this?
"""
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from agent import weekly_plan
from database.db import connect

TZ = ZoneInfo("America/Santo_Domingo")
NOW = datetime(2026, 11, 28, 14, 0, tzinfo=TZ)      # a Saturday
NOW_TS = int(NOW.timestamp())
HOUR = 3600
DAY = 86400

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

    def course(self, name):
        for course in self.plan().courses:
            if course.name == name:
                return course
        return None

    def text(self):
        return weekly_plan.render(self.plan())


class DeadlineTests(WeeklyPlanTestCase):
    def test_an_outstanding_assignment_is_listed(self) -> None:
        self.add_assignment(1, CURRENT, "Practica 3", NOW_TS + 2 * DAY)

        self.assertEqual(len(self.course("Bases de Datos").due), 1)

    def test_a_submitted_assignment_is_not_listed(self) -> None:
        # The whole point of A-01: handing something in has to make it go away.
        self.add_assignment(1, CURRENT, "Practica 3", NOW_TS + 2 * DAY,
                            status="submitted")

        self.assertIsNone(self.course("Bases de Datos"))

    def test_an_assignment_with_no_known_status_is_separated_not_assumed(self) -> None:
        # Moodle never told us. Saying so beats nagging about something the
        # student may well have submitted (DEC-013, fail closed).
        self.add_assignment(1, CURRENT, "Practica 3", NOW_TS + 2 * DAY, status=None)
        course = self.course("Bases de Datos")

        self.assertEqual(course.due, [])
        self.assertEqual(len(course.unknown), 1)

    def test_an_assignment_past_the_horizon_waits_for_a_later_plan(self) -> None:
        self.add_assignment(1, CURRENT, "Final", NOW_TS + 30 * DAY)

        self.assertIsNone(self.course("Bases de Datos"))

    def test_an_overdue_assignment_is_not_resurrected(self) -> None:
        self.add_assignment(1, CURRENT, "Vencida", NOW_TS - DAY)

        self.assertIsNone(self.course("Bases de Datos"))

    def test_deadlines_are_ordered_soonest_first(self) -> None:
        self.add_assignment(1, CURRENT, "Despues", NOW_TS + 5 * DAY)
        self.add_assignment(2, CURRENT, "Antes", NOW_TS + 1 * DAY)

        due = self.course("Bases de Datos").due
        names = [line.split("— ")[-1] for line in due]
        self.assertEqual(names, ["Antes", "Despues"])

    def test_the_horizon_reaches_past_a_week(self) -> None:
        """PLAN_DAYS is 8, not 7, so a Monday deadline is never first seen on
        the Monday it is due."""
        self.add_assignment(1, CURRENT, "Lunes", NOW_TS + 7 * DAY + 12 * HOUR)

        self.assertEqual(len(self.course("Bases de Datos").due), 1)


class CourseScopeTests(WeeklyPlanTestCase):
    def test_a_finished_course_never_appears(self) -> None:
        self.add_assignment(1, FINISHED, "Vieja", NOW_TS + DAY)

        self.assertIsNone(self.course("Calculo"))

    def test_two_courses_do_not_mix(self) -> None:
        self.add_assignment(1, CURRENT, "De bases de datos", NOW_TS + DAY)
        self.add_assignment(2, OTHER, "De redes", NOW_TS + DAY)

        self.assertIn("De bases de datos", self.course("Bases de Datos").due[0])
        self.assertIn("De redes", self.course("Redes").due[0])

    def test_a_course_with_nothing_this_week_is_left_out(self) -> None:
        self.add_assignment(1, CURRENT, "Practica", NOW_TS + DAY)

        self.assertEqual([c.name for c in self.plan().courses], ["Bases de Datos"])


class CalendarTests(WeeklyPlanTestCase):
    def test_a_quiz_closing_is_reported(self) -> None:
        # Nothing else in the plan would: quizzes are not assignments, so this
        # is the only path a quiz deadline has to the student.
        self.add_event(1, CURRENT, "Se cierra Examen", NOW_TS + DAY)

        self.assertEqual(len(self.course("Bases de Datos").events), 1)

    def test_an_assignment_due_event_does_not_repeat_the_deadline(self) -> None:
        due = NOW_TS + 2 * DAY
        self.add_assignment(1, CURRENT, "Practica 3", due)
        self.add_event(1, CURRENT, "Vencimiento de Practica 3", due,
                       modulename="assign", eventtype="due")
        course = self.course("Bases de Datos")

        self.assertEqual(len(course.due), 1)
        self.assertEqual(course.events, [])

    def test_an_assignment_event_at_another_time_is_kept(self) -> None:
        # Not the same deadline, so not a duplicate - a cutoff date, say.
        self.add_assignment(1, CURRENT, "Practica 3", NOW_TS + 2 * DAY)
        self.add_event(1, CURRENT, "Cierre de Practica 3", NOW_TS + 3 * DAY,
                       modulename="assign", eventtype="due")

        self.assertEqual(len(self.course("Bases de Datos").events), 1)

    def test_a_non_due_assignment_event_is_kept(self) -> None:
        due = NOW_TS + 2 * DAY
        self.add_assignment(1, CURRENT, "Practica 3", due)
        self.add_event(1, CURRENT, "Se abre Practica 3", due,
                       modulename="assign", eventtype="open")

        self.assertEqual(len(self.course("Bases de Datos").events), 1)

    def test_the_due_event_of_a_submitted_assignment_still_shows(self) -> None:
        """A deadline dropped from Entregas because it was handed in is no
        longer listed anywhere, so suppressing its calendar entry as a
        duplicate would be suppressing it against nothing."""
        due = NOW_TS + 2 * DAY
        self.add_assignment(1, CURRENT, "Entregada", due, status="submitted")
        self.add_event(1, CURRENT, "Vencimiento de Entregada", due,
                       modulename="assign", eventtype="due")

        self.assertEqual(len(self.course("Bases de Datos").events), 1)

    def test_an_event_outside_the_window_is_not_listed(self) -> None:
        self.add_event(1, CURRENT, "Lejano", NOW_TS + 40 * DAY)

        self.assertIsNone(self.course("Bases de Datos"))


class MaterialTests(WeeklyPlanTestCase):
    def test_material_moodle_posted_this_week_is_new(self) -> None:
        self.add_material(1, CURRENT, "tema4.pdf", NOW_TS - 2 * DAY)

        self.assertEqual(self.course("Bases de Datos").materials, ["tema4.pdf"])

    def test_material_posted_long_ago_is_not_new(self) -> None:
        self.add_material(1, CURRENT, "tema1.pdf", NOW_TS - 60 * DAY)

        self.assertIsNone(self.course("Bases de Datos"))

    def test_a_resource_with_no_posting_date_is_not_called_new(self) -> None:
        """The bug this rule replaced reported a hundred items as new.

        ingested_at says when this system downloaded a file, which on the
        first sync of a term is "just now" for every resource in every
        course. Moodle's timemodified says when the teacher posted it. A
        'url' resource has no timemodified at all, so its date is unknown -
        and unknown is not new.
        """
        self.add_material(1, CURRENT, "Enlace al libro", None, kind="url")

        self.assertIsNone(self.course("Bases de Datos"))

    def test_withdrawn_material_is_reported_separately(self) -> None:
        # Shown because the student may have studied from it, marked because
        # a replaced guide is exactly where studying the old copy goes wrong.
        self.add_material(1, CURRENT, "guia-vieja.pdf", NOW_TS - 2 * DAY,
                          withdrawn=True)
        course = self.course("Bases de Datos")

        self.assertEqual(course.withdrawn, ["guia-vieja.pdf"])
        self.assertEqual(course.materials, [])


class GradeTests(WeeklyPlanTestCase):
    def test_a_real_mark_is_reported(self) -> None:
        self.add_grade(1, CURRENT, "Quiz 1", "8,50")

        self.assertEqual(self.course("Bases de Datos").grades, ["Quiz 1: 8,50"])

    def test_an_ungraded_item_is_not_reported(self) -> None:
        """Moodle writes "-" for not yet graded. Listing those buries the two
        items that do carry a mark under the nine that do not."""
        self.add_grade(1, CURRENT, "Quiz 1", "-")
        self.add_grade(2, CURRENT, "Quiz 2", "")

        self.assertIsNone(self.course("Bases de Datos"))

    def test_a_zero_is_a_real_mark(self) -> None:
        # The case a truthiness check would have silently swallowed.
        self.add_grade(1, CURRENT, "Quiz 1", "0,00")

        self.assertEqual(self.course("Bases de Datos").grades, ["Quiz 1: 0,00"])


class TextTests(WeeklyPlanTestCase):
    def test_html_entities_are_decoded(self) -> None:
        # Moodle returns names escaped for HTML; the plan is plain text.
        self.add_assignment(1, CURRENT, "Debates &amp; 12 Pilares", NOW_TS + DAY)

        self.assertIn("Debates & 12 Pilares", self.text())
        self.assertNotIn("&amp;", self.text())

    def test_numeric_entities_are_decoded_too(self) -> None:
        self.add_event(1, CURRENT, "Teoria &#38; practica", NOW_TS + DAY)

        self.assertIn("Teoria & practica", self.text())

    def test_an_empty_plan_says_so_rather_than_printing_nothing(self) -> None:
        self.assertIn("No hay nada pendiente", self.text())

    def test_empty_sections_are_omitted(self) -> None:
        self.add_assignment(1, CURRENT, "Practica", NOW_TS + DAY)
        text = self.text()

        self.assertIn("Entregas:", text)
        self.assertNotIn("Calificaciones:", text)

    def test_the_plan_states_the_week_it_covers(self) -> None:
        self.assertIn("Plan de la semana del 2026-11-23", self.text())


class WeekStartTests(unittest.TestCase):
    """A plan generated on any day of a week has to name the same Monday, or
    two runs in one week would look like two unrelated plans."""

    def test_monday_is_its_own_week_start(self) -> None:
        monday = datetime(2026, 11, 23, 9, 30, tzinfo=TZ)

        self.assertEqual(weekly_plan.week_start(monday),
                         datetime(2026, 11, 23, 0, 0, tzinfo=TZ))

    def test_sunday_belongs_to_the_week_that_began(self) -> None:
        sunday = datetime(2026, 11, 29, 23, 59, tzinfo=TZ)

        self.assertEqual(weekly_plan.week_start(sunday),
                         datetime(2026, 11, 23, 0, 0, tzinfo=TZ))

    def test_every_day_of_one_week_agrees(self) -> None:
        monday = datetime(2026, 11, 23, 0, 0, tzinfo=TZ)
        starts = {weekly_plan.week_start(monday + timedelta(days=d, hours=7))
                  for d in range(7)}

        self.assertEqual(starts, {monday})


if __name__ == "__main__":
    unittest.main()
