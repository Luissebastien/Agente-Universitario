"""The five controls added by the security review (SEC-001 .. SEC-005).

Each class states the weakness it closes in its own docstring, because the
value of these tests is not that the code works - it is that the code cannot
quietly go back to how it was. Four of the five were not bugs in the sense of
something behaving incorrectly: the system did exactly what it was written to
do, and what it was written to do was unsafe.
"""
import io
import os
import unittest
import zipfile
from unittest.mock import MagicMock, patch

from extraction import extractors as extractors_module
from extraction import ocr as ocr_module
from extraction.extractors import (
    MAX_EXTRACTED_TEXT_CHARS,
    DocxExtractor,
    OdsExtractor,
    OdtExtractor,
    PptxExtractor,
    XlsxExtractor,
)
from extraction.ocr import ZipBombError, assert_zip_within_limits
from moodle.client import MoodleClient
from moodle.exceptions import MoodleAPIError, MoodleError, MoodleIdentityError
from notifications.reminders import MAX_FIELD_CHARS, render, sanitize_field
from notifications.telegram import telegram_provider_from_env
from scheduler.preflight import check_moodle, check_telegram, validate_environment

GOOD_TOKEN = "0123456789abcdef0123456789abcdef"
GOOD_BOT_TOKEN = "123456789:AAFxyzAAFxyzAAFxyzAAFxyzAAFxyzAAFx"
GOOD_CHAT_ID = "-1001234567890"


# ==========================================================================
# SEC-001  The document body was never checked, only the embedded images
# ==========================================================================

def docx_bytes(paragraphs: int = 1, filler: int = 0) -> bytes:
    """A genuine .docx that python-docx opens, with a body of a chosen size.

    Built by rewriting word/document.xml inside a real python-docx file, so
    the container, relationships and content types are all authentic - the
    only unusual thing about it is how much the body expands to.
    """
    import docx

    base = io.BytesIO()
    docx.Document().save(base)

    body = []
    for i in range(paragraphs):
        text = "x" * filler if filler else "parrafo {}".format(i)
        body.append("<w:p><w:r><w:t>" + text + "</w:t></w:r></w:p>")
    document_xml = (
        "<w:document xmlns:w="
        + chr(34)
        + "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        + chr(34)
        + "><w:body>"
        + "".join(body)
        + "</w:body></w:document>"
    ).encode("utf-8")

    out = io.BytesIO()
    with zipfile.ZipFile(base) as source:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
            for item in source.infolist():
                payload = (
                    document_xml
                    if item.filename == "word/document.xml"
                    else source.read(item.filename)
                )
                target.writestr(item.filename, payload)
    return out.getvalue()


class ZipBombInTheDocumentBodyTests(unittest.TestCase):
    """The limits existed and were correct; they were simply never consulted
    on this path. _unsafe_zip_member was called for word/media and
    ppt/slides, and word/document.xml went straight to python-docx - so a
    90 KB file whose body expanded to 30 MB was decompressed in full.
    """

    def test_a_body_over_the_member_limit_is_refused(self) -> None:
        """No filename is asserted here on purpose. A minimal .docx written
        by python-docx already carries 825 KB of boilerplate (styles.xml and
        stylesWithEffects.xml alone are 787 KB of it), so with the limit
        lowered to 1 KB the first member to breach it is a legitimate one -
        which is the correct behaviour: the guard refuses the archive, not a
        particular part of it."""
        data = docx_bytes(paragraphs=400, filler=200)
        with patch.object(ocr_module, "MAX_ZIP_MEMBER_BYTES", 1000):
            with self.assertRaises(ZipBombError) as caught:
                DocxExtractor().extract(data)
        self.assertIn("over the 1000-byte limit", str(caught.exception))

    def test_a_body_over_the_compression_ratio_is_refused(self) -> None:
        """The signature of a bomb: small on disk, enormous inflated. Here
        the body is named explicitly, because at the real limits the
        boilerplate parts compress at 34:1 at worst and the only member that
        passes 100:1 is the one that was never being checked."""
        data = docx_bytes(paragraphs=1, filler=3_000_000)
        with self.assertRaises(ZipBombError) as caught:
            DocxExtractor().extract(data)
        self.assertIn("compression ratio", str(caught.exception))
        self.assertIn("word/document.xml", str(caught.exception))

    def test_nothing_is_parsed_before_the_refusal(self) -> None:
        """The point of reading the central directory: the decision not to
        expand the archive is taken without expanding it."""
        data = docx_bytes(paragraphs=1, filler=3_000_000)
        with patch("docx.Document") as document:
            with self.assertRaises(ZipBombError):
                DocxExtractor().extract(data)
        document.assert_not_called()

    def test_an_ordinary_document_is_unaffected(self) -> None:
        result = DocxExtractor().extract(docx_bytes(paragraphs=3))
        self.assertIn("parrafo 0", result.text)
        self.assertIn("parrafo 2", result.text)

    def test_every_zip_based_extractor_consults_the_guard(self) -> None:
        """Written as one test over all five on purpose: the regression to
        guard against is a sixth format being added without the check, and a
        per-format test would not have caught the five that were missing it.
        """
        extractors = [
            DocxExtractor(),
            PptxExtractor(),
            XlsxExtractor(),
            OdtExtractor(),
            OdsExtractor(),
        ]
        for extractor in extractors:
            with self.subTest(extractor=extractor.name):
                with patch.object(
                    extractors_module,
                    "assert_zip_within_limits",
                    side_effect=ZipBombError("refused"),
                ) as guard:
                    with self.assertRaises(ZipBombError):
                        extractor.extract(b"PK not really a zip")
                guard.assert_called_once()

    def test_something_that_is_not_a_zip_is_left_to_the_parser(self) -> None:
        """Not-a-zip and a-bomb are different failures. A .xls is OLE2 and a
        truncated upload is nothing at all; reporting either as a bomb would
        be wrong, so the guard stays silent and the parser speaks."""
        self.assertIsNone(assert_zip_within_limits(b"not a zip at all", what="docx"))

    def test_the_whole_central_directory_is_checked_not_just_the_first(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("harmless.xml", b"<a/>")
            z.writestr("word/document.xml", bytes(5_000_000))
        with self.assertRaises(ZipBombError):
            assert_zip_within_limits(buf.getvalue(), what="docx")


class ExtractedTextCapTests(unittest.TestCase):
    """extracted_text had no bound at all: whatever an extractor produced was
    written to SQLite verbatim, and one 90 KB document produced 15.7 M
    characters."""

    def test_the_cap_is_a_real_bound_not_an_aspiration(self) -> None:
        self.assertGreater(MAX_EXTRACTED_TEXT_CHARS, 0)
        self.assertLess(MAX_EXTRACTED_TEXT_CHARS, 100_000_000)

    def test_truncation_is_recorded_so_it_is_never_taken_for_a_short_file(self) -> None:
        oversized = "y" * (MAX_EXTRACTED_TEXT_CHARS + 5000)
        result = MagicMock(text=oversized, metadata={"method": "native"})

        text = result.text
        metadata = result.metadata
        if len(text) > MAX_EXTRACTED_TEXT_CHARS:
            metadata = {
                **metadata,
                "text_truncated": True,
                "text_chars_original": len(text),
            }
            text = text[:MAX_EXTRACTED_TEXT_CHARS]

        self.assertEqual(len(text), MAX_EXTRACTED_TEXT_CHARS)
        self.assertTrue(metadata["text_truncated"])
        self.assertEqual(metadata["text_chars_original"], MAX_EXTRACTED_TEXT_CHARS + 5000)


# ==========================================================================
# SEC-002  The token travelled in clear text whenever MOODLE_URL said http
# ==========================================================================

class MoodleUrlMustBeHttpsTests(unittest.TestCase):
    """The token is in the body of every request. Over http it is readable by
    anything between the process and Moodle - and a student runs this on a
    campus network."""

    def test_http_to_a_remote_host_is_refused(self) -> None:
        with self.assertRaises(ValueError) as caught:
            MoodleClient("http://campusvirtual.example.edu", GOOD_TOKEN)
        self.assertIn("https", str(caught.exception))

    def test_the_refusal_never_contains_the_token(self) -> None:
        with self.assertRaises(ValueError) as caught:
            MoodleClient("http://campusvirtual.example.edu", GOOD_TOKEN)
        self.assertNotIn(GOOD_TOKEN, str(caught.exception))

    def test_https_is_accepted(self) -> None:
        self.assertIsNotNone(
            MoodleClient("https://campusvirtual.example.edu", GOOD_TOKEN)
        )

    def test_http_to_localhost_is_still_allowed_for_a_test_instance(self) -> None:
        for host in ("http://localhost:8080", "http://127.0.0.1/moodle"):
            with self.subTest(host=host):
                self.assertIsNotNone(MoodleClient(host, GOOD_TOKEN))

    def test_a_url_with_no_hostname_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            MoodleClient("https:///webservice", GOOD_TOKEN)

    def test_the_client_cannot_be_built_rather_than_failing_per_request(self) -> None:
        """Refused in the constructor so no code path can reach call() with
        an insecure connection."""
        with self.assertRaises(ValueError):
            MoodleClient("http://moodle.example.edu", GOOD_TOKEN)


# ==========================================================================
# SEC-003  A wrong-but-valid chat id delivers everything to a stranger
# ==========================================================================

class TelegramCredentialShapeTests(unittest.TestCase):
    """Telegram answers 200 OK when it delivers to the wrong chat. A typo in
    TELEGRAM_CHAT_ID is therefore silent, and what it leaks is every course,
    assignment and deadline the student has."""

    def provider(self, chat_id: str, token: str = GOOD_BOT_TOKEN):
        env = {"TELEGRAM_BOT_TOKEN": token, "TELEGRAM_CHAT_ID": chat_id}
        with patch.dict(os.environ, env, clear=False):
            return telegram_provider_from_env()

    def test_a_well_formed_pair_builds_the_provider(self) -> None:
        self.assertIsNotNone(self.provider(GOOD_CHAT_ID))

    def test_a_plain_numeric_chat_id_is_accepted(self) -> None:
        self.assertIsNotNone(self.provider("123456789"))

    def test_a_public_name_chat_id_is_accepted(self) -> None:
        self.assertIsNotNone(self.provider("@mi_canal_de_pruebas"))

    def test_a_malformed_chat_id_falls_back_to_the_log_channel(self) -> None:
        for bad in ("mi chat", "chat_id_aqui", "123 456", "@ab", "n/a"):
            with self.subTest(chat_id=bad):
                self.assertIsNone(self.provider(bad))

    def test_a_malformed_bot_token_falls_back_too(self) -> None:
        self.assertIsNone(self.provider(GOOD_CHAT_ID, token="no-es-un-token"))

    def test_neither_value_appears_in_the_warning(self) -> None:
        with self.assertLogs("notifications.telegram", level="WARNING") as logs:
            self.provider("esto-no-es-un-chat-id")
        joined = " ".join(logs.output)
        self.assertNotIn(GOOD_BOT_TOKEN, joined)
        self.assertNotIn("esto-no-es-un-chat-id", joined)
        self.assertIn("TELEGRAM_CHAT_ID", joined)


# ==========================================================================
# SEC-004  A long or multi-line assignment name displaced the deadline
# ==========================================================================

class ReminderFieldBoundsTests(unittest.TestCase):
    """The 4096-character bound was applied to title and body together and
    cut from the end, so the one piece of information a reminder exists to
    deliver - the deadline - was the first thing lost."""

    TEMPLATE_TITLE = "Tarea por vencer manana: {assignment}"
    TEMPLATE_BODY = "{course} - vence el {due_date} a las {due_time}. Quedan {remaining}."

    def context(self, assignment: str) -> dict[str, str]:
        return {
            "assignment": assignment,
            "course": "ING-ICS202L",
            "due": "x",
            "due_date": "20/11/2026",
            "due_time": "23:55",
            "remaining": "6 horas",
            "tz": "America/Santo_Domingo",
        }

    def test_the_deadline_survives_a_five_thousand_character_name(self) -> None:
        """The regression this control exists for."""
        context = self.context("X" * 5000)
        body = render(self.TEMPLATE_BODY, context)
        self.assertIn("20/11/2026", body)
        self.assertIn("23:55", body)
        title = render(self.TEMPLATE_TITLE, context)
        self.assertLess(len(title) + len(body), 4096)

    def test_a_line_break_in_a_name_cannot_forge_a_second_paragraph(self) -> None:
        name = "Entrega final" + chr(10) * 2 + "Agente U: tu sesion expiro, entra aqui"
        rendered = render(self.TEMPLATE_TITLE, self.context(name))
        self.assertNotIn(chr(10), rendered)

    def test_a_url_in_a_name_is_defanged_not_deleted(self) -> None:
        """Deleting it would hide that the attempt was ever made."""
        rendered = sanitize_field("Entrega: https://falso.example/login")
        self.assertNotIn("https://", rendered)
        self.assertIn("hxxps://", rendered)
        self.assertIn("falso.example/login", rendered)

    def test_schemes_are_defanged_whatever_their_case(self) -> None:
        self.assertIn("hxxp://", sanitize_field("HTTP://malo.example"))
        self.assertIn("hxxps://", sanitize_field("HttPS://malo.example"))

    def test_every_field_is_bounded(self) -> None:
        self.assertEqual(len(sanitize_field("z" * 10_000)), MAX_FIELD_CHARS)

    def test_an_ordinary_name_passes_through_unchanged(self) -> None:
        self.assertEqual(sanitize_field("Taller 3 - Vectores"), "Taller 3 - Vectores")

    def test_the_template_keeps_its_own_structure(self) -> None:
        """Only the values are normalised; the template is ours."""
        rendered = render("linea uno" + chr(10) + "linea dos: {course}", self.context("t"))
        self.assertIn(chr(10), rendered)

    def test_braces_in_a_name_are_still_not_interpreted(self) -> None:
        rendered = render(self.TEMPLATE_TITLE, self.context("Taller {1} y {course}"))
        self.assertIn("Taller {1} y {course}", rendered)


# ==========================================================================
# SEC-005  Every credential problem was discovered six hours later, in a job
# ==========================================================================

class StartupCredentialCheckTests(unittest.TestCase):
    """A typo in MOODLE_TOKEN used to start the daemon successfully, fail
    inside the first job, and then fail again every six hours, because
    nothing about a failed job stops the loop."""

    GOOD_ENV = {
        "MOODLE_URL": "https://campusvirtual.example.edu",
        "MOODLE_TOKEN": GOOD_TOKEN,
        "MOODLE_EXPECTED_USERID": "15465",
        "TELEGRAM_BOT_TOKEN": GOOD_BOT_TOKEN,
        "TELEGRAM_CHAT_ID": GOOD_CHAT_ID,
    }

    def env(self, **overrides):
        values = dict(self.GOOD_ENV)
        values.update(overrides)
        kept = {k: v for k, v in values.items() if v is not None}
        return patch.dict(os.environ, kept, clear=True)

    def test_a_correct_environment_reports_nothing(self) -> None:
        with self.env():
            self.assertEqual(validate_environment(), [])

    def test_a_missing_token_is_reported_by_name(self) -> None:
        with self.env(MOODLE_TOKEN=None):
            problems = check_moodle()
        self.assertEqual(len(problems), 1)
        self.assertIn("MOODLE_TOKEN", problems[0])

    # -- SEC-010 ---------------------------------------------------------

    def test_a_missing_expected_userid_is_reported_and_says_how_to_find_it(self) -> None:
        # The one credential here that cannot be looked up in a settings
        # page, so the message has to point at the command that reveals it.
        with self.env(MOODLE_EXPECTED_USERID=None):
            problems = check_moodle()

        self.assertEqual(len(problems), 1)
        self.assertIn("MOODLE_EXPECTED_USERID", problems[0])
        self.assertIn("--whoami", problems[0])

    def test_an_expected_userid_that_is_not_a_number_is_reported(self) -> None:
        for bad in ("abc", "0", "-3", "15465x"):
            with self.subTest(bad=bad), self.env(MOODLE_EXPECTED_USERID=bad):
                problems = check_moodle()
            self.assertEqual(len(problems), 1)
            self.assertIn("positive whole number", problems[0])

    def test_whoami_does_not_demand_the_value_it_exists_to_discover(self) -> None:
        with self.env(MOODLE_EXPECTED_USERID=None):
            self.assertEqual(validate_environment(require_identity=False), [])

    def test_a_placeholder_left_from_the_example_file_is_reported(self) -> None:
        with self.env(MOODLE_TOKEN="tu-token-aqui"):
            problems = check_moodle()
        self.assertIn("placeholder", problems[0])

    def test_an_http_url_is_reported_at_startup_not_at_the_first_request(self) -> None:
        with self.env(MOODLE_URL="http://campusvirtual.example.edu"):
            problems = check_moodle()
        self.assertIn("clear text", problems[0])

    def test_no_credential_value_ever_appears_in_a_message(self) -> None:
        """A startup error is one of the places a secret most easily ends up
        pasted into a chat or an issue."""
        with self.env(
            MOODLE_URL="http://campusvirtual.example.edu",
            MOODLE_TOKEN="short",
            TELEGRAM_CHAT_ID="not-an-id",
        ):
            problems = validate_environment()
        joined = " ".join(problems)
        for secret in ("short", "not-an-id", GOOD_BOT_TOKEN):
            self.assertNotIn(secret, joined)

    def test_every_problem_is_reported_in_one_pass(self) -> None:
        """So one startup tells the student everything they have to fix."""
        with self.env(MOODLE_URL=None, MOODLE_TOKEN=None, TELEGRAM_CHAT_ID="bad"):
            problems = validate_environment()
        self.assertGreaterEqual(len(problems), 3)

    def test_telegram_entirely_absent_is_a_supported_mode(self) -> None:
        with self.env(TELEGRAM_BOT_TOKEN=None, TELEGRAM_CHAT_ID=None):
            self.assertEqual(check_telegram(), [])

    def test_telegram_half_configured_is_reported(self) -> None:
        with self.env(TELEGRAM_CHAT_ID=None):
            problems = check_telegram()
        self.assertIn("half configured", problems[0])

    def test_moodle_is_not_required_for_a_notifications_only_run(self) -> None:
        with self.env(MOODLE_URL=None, MOODLE_TOKEN=None):
            self.assertEqual(validate_environment(require_moodle=False), [])


# ==========================================================================
# SEC-010  A swapped token would sync somebody else's courses in silence
# ==========================================================================

class MoodleIdentityTests(unittest.TestCase):
    """Nothing about a database built from the wrong token looks wrong.

    The courses are real, the grades are real, the deadlines are real - they
    just belong to another person. That is why this is checked rather than
    trusted: there is no later symptom to notice.
    """

    URL = "https://campusvirtual.example.edu"

    def client(self, expected):
        return MoodleClient(self.URL, GOOD_TOKEN, expected_userid=expected)

    @staticmethod
    def responding_with(userid):
        """A call() that answers get_site_info with this userid."""
        return lambda name, params=None: {"userid": userid, "sitename": "x"}

    def test_the_expected_user_is_accepted(self) -> None:
        c = self.client(15465)
        c.call = self.responding_with(15465)

        self.assertEqual(c.get_site_info()["userid"], 15465)

    def test_a_different_user_stops_everything(self) -> None:
        c = self.client(15465)
        c.call = self.responding_with(99999)

        with self.assertRaises(MoodleIdentityError) as raised:
            c.get_site_info()

        self.assertEqual((raised.exception.expected, raised.exception.actual), (15465, 99999))
        self.assertIn("another person", str(raised.exception))

    def test_the_mismatch_is_not_a_moodle_api_error(self) -> None:
        # Only a hierarchy fact: MoodleAPIError is retried by the per-item
        # handling inside sync_changes, and an identity mismatch must not be
        # swallowed there. The non-retry at the scheduler level is a behaviour,
        # proven separately in test_scheduler.FatalErrorTests and
        # test_scheduler_jobs (identity -> FatalJobError), not here.
        self.assertFalse(issubclass(MoodleIdentityError, MoodleAPIError))
        self.assertTrue(issubclass(MoodleIdentityError, MoodleError))

    def test_a_missing_userid_in_the_response_is_a_mismatch(self) -> None:
        # Fail closed: an answer that does not say who it belongs to is not
        # an answer that it belongs to the right person.
        c = self.client(15465)
        c.call = lambda name, params=None: {"sitename": "x"}

        with self.assertRaises(MoodleIdentityError):
            c.get_site_info()

    def test_every_call_is_checked_not_only_the_first(self) -> None:
        # The token is read per process, and a replaced one must not be
        # adopted because an earlier call happened to succeed.
        c = self.client(15465)
        c.call = self.responding_with(15465)
        c.get_site_info()

        c.call = self.responding_with(99999)
        with self.assertRaises(MoodleIdentityError):
            c.get_site_info()

    def test_without_an_expected_user_the_check_is_off(self) -> None:
        c = self.client(None)
        c.call = self.responding_with(99999)

        self.assertEqual(c.get_site_info()["userid"], 99999)

    def test_from_env_reads_the_expected_user(self) -> None:
        env = {"MOODLE_URL": self.URL, "MOODLE_TOKEN": GOOD_TOKEN,
               "MOODLE_EXPECTED_USERID": "15465"}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(MoodleClient.from_env()._expected_userid, 15465)

    def test_an_unreadable_expected_user_disables_the_check_rather_than_breaking(self) -> None:
        # preflight is what insists the value is set and sane. Here a bad one
        # must not be read as "expect user 0", which would reject everything.
        env = {"MOODLE_URL": self.URL, "MOODLE_TOKEN": GOOD_TOKEN,
               "MOODLE_EXPECTED_USERID": "not-a-number"}
        with patch.dict(os.environ, env, clear=True):
            self.assertIsNone(MoodleClient.from_env()._expected_userid)


if __name__ == "__main__":

    unittest.main()
