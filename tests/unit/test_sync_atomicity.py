"""An interrupted content sync must leave a course consistent and recoverable.

The defect (C5): sync_course_contents wrote course_sections, course_modules and
course_files in three separate committed transactions, sections - the
high-water mark that decides currency - first. An interruption after that first
commit left the newest section stamp standing over modules and files that still
carried the old one, so the Read Model reported the whole course as withdrawn
and Ingestion stopped offering its files, while course_has_contents() still saw
sections and skipped recovery on the next incremental cycle.

The fix writes the three tables in one transaction. These tests interrupt each
stage and assert the course is never left in that in-between state: either the
whole sync landed, or none of it did and the previous contents stand.
"""
import unittest
from unittest.mock import MagicMock, patch

from database import moodle_repository as repo
from database.db import connect
from ingestion.source_adapters import MoodleFileSourceAdapter
from moodle.sync import MoodleSync
from read_model import AcademicReadModel

COURSE = 101
FILEURL = "https://x.example/pluginfile.php/1/programa.pdf"

CONTENTS = [
    {
        "id": 501, "section": 1, "name": "Semana 1", "summary": "", "visible": 1,
        "modules": [
            {
                "id": 5001, "modname": "resource", "name": "Programa",
                "url": "https://x.example/mod/resource/view.php?id=5001", "visible": 1,
                "contents": [
                    {
                        "type": "file", "filename": "programa.pdf", "filepath": "/",
                        "filesize": 1000, "mimetype": "application/pdf",
                        "fileurl": FILEURL, "timemodified": 111,
                    }
                ],
            }
        ],
    }
]


def make_client():
    client = MagicMock()
    client.get_course_contents.return_value = CONTENTS
    return client


class SyncAtomicityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = connect(":memory:")
        self.conn.execute(
            "INSERT INTO courses (id, shortname, fullname, visible, timeline_classification,"
            " created_at, last_synced_at) VALUES (?,?,?,1,'inprogress','t','t')",
            (COURSE, "X", "Curso"))
        self.conn.commit()
        self.sync = MoodleSync(make_client(), self.conn)

    def tearDown(self) -> None:
        self.conn.close()

    # ---- helpers --------------------------------------------------------

    def count(self, table: str) -> int:
        return self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def snapshot(self):
        return {
            t: self.conn.execute(
                f"SELECT * FROM {t} ORDER BY id").fetchall()
            for t in ("course_sections", "course_modules", "course_files")
        }

    def register_resource(self) -> None:
        """A resources row for the one file, so the Read Model can judge its
        currency (it joins resources to course_files by fileurl)."""
        self.conn.execute(
            "INSERT INTO resources (id, origin, source_type, external_reference, course_id,"
            " section_id, module_id, name, source_url, created_at, last_synced_at)"
            " VALUES (1,'moodle','file',?,?,501,5001,'programa.pdf',?,'t','t')",
            (FILEURL, COURSE, FILEURL))
        self.conn.commit()

    def offered_files(self) -> int:
        return len(list(MoodleFileSourceAdapter().discover(self.conn)))

    # ---- an interruption at each stage leaves nothing behind -------------

    def test_interrupted_at_sections_persists_nothing(self) -> None:
        with patch.object(repo, "upsert_sections", side_effect=RuntimeError("killed")):
            with self.assertRaises(RuntimeError):
                self.sync.sync_course_contents(COURSE)
        self.assert_no_contents()

    def test_interrupted_at_modules_rolls_back_the_sections_too(self) -> None:
        # The exact window the old code left open: sections written, the rest
        # not. Atomically, the sections must not survive either.
        with patch.object(repo, "upsert_modules", side_effect=RuntimeError("killed")):
            with self.assertRaises(RuntimeError):
                self.sync.sync_course_contents(COURSE)
        self.assert_no_contents()

    def test_interrupted_at_files_rolls_back_sections_and_modules(self) -> None:
        with patch.object(repo, "upsert_files", side_effect=RuntimeError("killed")):
            with self.assertRaises(RuntimeError):
                self.sync.sync_course_contents(COURSE)
        self.assert_no_contents()

    def assert_no_contents(self) -> None:
        # Nothing persisted, so the course is NOT considered synced and the
        # next cycle will full-fetch it (course_has_contents drives that).
        self.assertFalse(repo.course_has_contents(self.conn, COURSE))
        self.assertEqual(self.count("course_sections"), 0)
        self.assertEqual(self.count("course_modules"), 0)
        self.assertEqual(self.count("course_files"), 0)

    # ---- recovery -------------------------------------------------------

    def test_a_clean_retry_after_an_interruption_fully_recovers(self) -> None:
        with patch.object(repo, "upsert_files", side_effect=RuntimeError("killed")):
            with self.assertRaises(RuntimeError):
                self.sync.sync_course_contents(COURSE)

        self.sync.sync_course_contents(COURSE)  # the next cycle

        self.assertTrue(repo.course_has_contents(self.conn, COURSE))
        self.assertEqual(self.count("course_sections"), 1)
        self.assertEqual(self.count("course_modules"), 1)
        self.assertEqual(self.count("course_files"), 1)

    # ---- an interrupted RE-sync preserves the prior good data -----------

    def test_interrupted_resync_preserves_prior_contents(self) -> None:
        self.sync.sync_course_contents(COURSE)   # a good first sync
        before = self.snapshot()

        with patch.object(repo, "upsert_modules", side_effect=RuntimeError("killed")):
            with self.assertRaises(RuntimeError):
                self.sync.sync_course_contents(COURSE)

        self.assertEqual(self.snapshot(), before)  # untouched, not half-written

    def test_interrupted_resync_does_not_mark_valid_material_withdrawn(self) -> None:
        # The user-visible harm the old code caused: a whole course flipping to
        # "Retirado de Moodle" and Ingestion refusing to offer its files.
        self.sync.sync_course_contents(COURSE)
        self.register_resource()
        self.assertEqual(self.offered_files(), 1)

        with patch.object(repo, "upsert_modules", side_effect=RuntimeError("killed")):
            with self.assertRaises(RuntimeError):
                self.sync.sync_course_contents(COURSE)

        materials = AcademicReadModel(self.conn).get_course_materials(COURSE)
        self.assertTrue(all(m.still_in_moodle for m in materials))
        self.assertEqual(self.offered_files(), 1)  # Ingestion still offers it

    # ---- the normal path is unchanged -----------------------------------

    def test_a_successful_sync_persists_everything(self) -> None:
        self.sync.sync_course_contents(COURSE)

        self.assertTrue(repo.course_has_contents(self.conn, COURSE))
        self.assertEqual(self.count("course_sections"), 1)
        self.assertEqual(self.count("course_modules"), 1)
        self.assertEqual(self.count("course_files"), 1)

    def test_a_successful_resync_updates_without_duplicating(self) -> None:
        self.sync.sync_course_contents(COURSE)
        self.sync.sync_course_contents(COURSE)

        self.assertEqual(self.count("course_sections"), 1)
        self.assertEqual(self.count("course_modules"), 1)
        self.assertEqual(self.count("course_files"), 1)


if __name__ == "__main__":
    unittest.main()
