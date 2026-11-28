"""Material a teacher withdrew is still shown, and marked (A-05).

MoodleSync never deletes rows, so a file removed from a course keeps
everything that was ingested and extracted from it. Hiding it would lose
something the student did study with; reporting it as current would let a
deliverable cite material that is no longer there. So it is shown, flagged.

The flag is decided by the same rule Ingestion uses to choose what to
download, which is what keeps the two from disagreeing about the same file.
"""
import unittest

from database.db import connect
from read_model import AcademicReadModel

COURSE = 1
MODULE = 10


class WithdrawnMaterialTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = connect(":memory:")
        self.conn.execute(
            "INSERT INTO courses (id, shortname, fullname, visible, created_at, last_synced_at)"
            " VALUES (?,'SW','Ingenieria de Software',1,'t','t')", (COURSE,))
        self.sync("2026-11-01T10:00:00+00:00")

    def tearDown(self) -> None:
        self.conn.close()

    def sync(self, stamp: str) -> None:
        """Stamp the course's section, which is what marks a sync's high-water
        line - exactly as sync_course_contents does."""
        self.conn.execute(
            "INSERT INTO course_sections (id, course_id, section_number, visible,"
            " created_at, last_synced_at) VALUES (1,?,0,1,'t',?)"
            " ON CONFLICT(id) DO UPDATE SET last_synced_at = excluded.last_synced_at",
            (COURSE, stamp))
        self.conn.execute(
            "INSERT INTO course_modules (id, course_id, section_id, modname, name, visible,"
            " created_at, last_synced_at) VALUES (?,?,1,'resource','Tema 1',1,'t',?)"
            " ON CONFLICT(id) DO UPDATE SET last_synced_at = excluded.last_synced_at",
            (MODULE, COURSE, stamp))
        self.conn.commit()

    def add_file(self, resource_id: int, fileurl: str, name: str, stamp: str) -> None:
        self.conn.execute(
            "INSERT INTO course_files (id, module_id, filename, fileurl, created_at,"
            " last_synced_at) VALUES (?,?,?,?,'t',?)"
            " ON CONFLICT(id) DO UPDATE SET last_synced_at = excluded.last_synced_at",
            (resource_id, MODULE, name, fileurl, stamp))
        self.conn.execute(
            "INSERT INTO resources (id, origin, source_type, external_reference, course_id,"
            " section_id, module_id, name, source_url, created_at, last_synced_at)"
            " VALUES (?,'moodle','file',?,?,1,?,?,?,'t','t')"
            " ON CONFLICT(id) DO NOTHING",
            (resource_id, fileurl, COURSE, MODULE, name, fileurl))
        self.conn.commit()

    def add_url(self, resource_id: int, module_id: int, stamp: str) -> None:
        self.conn.execute(
            "INSERT INTO course_modules (id, course_id, section_id, modname, name, url,"
            " visible, created_at, last_synced_at)"
            " VALUES (?,?,1,'url','Calendario','https://x.example/cal',1,'t',?)"
            " ON CONFLICT(id) DO UPDATE SET last_synced_at = excluded.last_synced_at",
            (module_id, COURSE, stamp))
        self.conn.execute(
            "INSERT INTO resources (id, origin, source_type, external_reference, course_id,"
            " section_id, module_id, name, source_url, created_at, last_synced_at)"
            " VALUES (?,'moodle','url',?,?,1,?,'Calendario','https://x.example/cal','t','t')"
            " ON CONFLICT(id) DO NOTHING",
            (resource_id, str(module_id), COURSE, module_id))
        self.conn.commit()

    def materials(self) -> dict[str, bool]:
        return {m.name: m.still_in_moodle
                for m in AcademicReadModel(self.conn).get_course_materials(COURSE)}

    # ---- the behaviour A-05 asked for -----------------------------------

    def test_a_withdrawn_file_is_still_listed(self) -> None:
        # Not hidden: the student studied with it, and the extracted text is
        # still there. Losing it would be worse than showing it.
        self.add_file(1, "https://m/pluginfile.php/1/a.pdf", "apuntes.pdf",
                      "2026-11-01T10:00:00+00:00")
        self.sync("2026-11-08T10:00:00+00:00")  # a later sync without that file

        self.assertIn("apuntes.pdf", self.materials())

    def test_a_withdrawn_file_is_marked(self) -> None:
        self.add_file(1, "https://m/pluginfile.php/1/a.pdf", "apuntes.pdf",
                      "2026-11-01T10:00:00+00:00")
        self.sync("2026-11-08T10:00:00+00:00")

        self.assertFalse(self.materials()["apuntes.pdf"])

    def test_a_file_moodle_still_lists_is_current(self) -> None:
        self.sync("2026-11-08T10:00:00+00:00")
        self.add_file(1, "https://m/pluginfile.php/1/a.pdf", "apuntes.pdf",
                      "2026-11-08T10:00:00+00:00")

        self.assertTrue(self.materials()["apuntes.pdf"])

    def test_one_withdrawn_file_does_not_mark_the_others(self) -> None:
        self.add_file(1, "https://m/pluginfile.php/1/viejo.pdf", "viejo.pdf",
                      "2026-11-01T10:00:00+00:00")
        self.sync("2026-11-08T10:00:00+00:00")
        self.add_file(2, "https://m/pluginfile.php/1/nuevo.pdf", "nuevo.pdf",
                      "2026-11-08T10:00:00+00:00")

        self.assertEqual(self.materials(), {"viejo.pdf": False, "nuevo.pdf": True})

    def test_a_withdrawn_url_resource_is_marked_too(self) -> None:
        # URL resources are identified by module id, not by fileurl, so they
        # need their own branch of the rule.
        self.add_url(1, module_id=55, stamp="2026-11-01T10:00:00+00:00")
        self.sync("2026-11-08T10:00:00+00:00")

        self.assertFalse(self.materials()["Calendario"])

    def test_get_material_agrees_with_the_list(self) -> None:
        # The two queries share one SQL definition and must not drift.
        self.add_file(1, "https://m/pluginfile.php/1/a.pdf", "apuntes.pdf",
                      "2026-11-01T10:00:00+00:00")
        self.sync("2026-11-08T10:00:00+00:00")

        single = AcademicReadModel(self.conn).get_material(1)
        self.assertEqual(single.still_in_moodle, self.materials()["apuntes.pdf"])

    # ---- the trap the design note warned about --------------------------

    def test_an_unchanged_file_is_not_mistaken_for_a_withdrawn_one(self) -> None:
        """The reason this is not decided by resources.last_synced_at.

        That column is written only by ingest(), and only for resources that
        needed downloading. A file nobody touched for weeks has an old value
        and is perfectly current - filtering on it would mark almost
        everything as withdrawn.
        """
        self.add_file(1, "https://m/pluginfile.php/1/a.pdf", "estable.pdf",
                      "2026-11-01T10:00:00+00:00")
        # Moodle keeps returning it: later syncs re-stamp course_files...
        for stamp in ("2026-11-08T10:00:00+00:00", "2026-11-15T10:00:00+00:00"):
            self.sync(stamp)
            self.conn.execute(
                "UPDATE course_files SET last_synced_at = ? WHERE id = 1", (stamp,))
        self.conn.commit()
        # ...while resources.last_synced_at stays at its original value,
        # because nothing needed re-downloading.
        stale = self.conn.execute(
            "SELECT last_synced_at FROM resources WHERE id = 1").fetchone()["last_synced_at"]

        self.assertEqual(stale, "t")                       # never updated
        self.assertTrue(self.materials()["estable.pdf"])   # still correct


if __name__ == "__main__":
    unittest.main()
