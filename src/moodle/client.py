from __future__ import annotations

import http.client
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from moodle.exceptions import (
    MoodleAPIError,
    MoodleAuthenticationError,
    MoodleConnectionError,
    MoodleError,
    MoodleHTTPError,
    MoodleIdentityError,
    MoodleResourceTooLargeError,
    MoodleUntrustedURLError,
)

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT = 15.0
# Ceiling on a single file download, which is read fully into memory (ingest()
# needs the bytes to hash them). Measured against the real corpus: 199
# files, median 0.09 MB, p99 11.42 MB, largest 34.24 MB; the heaviest realistic
# document - a 786-page textbook - is 5.93 MB. 64 MB is ~1.9x the largest file
# actually seen and leaves every real one untouched, while an academic file
# above it (video, image dump) is exactly the case worth a human decision.
MAX_RESOURCE_BYTES = 64 * 1024 * 1024
_MAX_RETRIES = 2
_RETRY_BACKOFF_SECONDS = 1.0
_TRANSIENT_HTTP_STATUSES = frozenset({502, 503, 504})

# SEC-002: the only hostnames for which plain http is accepted. A local test
# instance never leaves the machine, so there is no network for a token to
# cross; any other host must use https, because the web service token travels
# in the body of every single request (see call()) and over http it is
# readable by anything between this process and Moodle - including the campus
# network the student is most likely to be on.
_LOCAL_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1"})

# Moodle errorcodes observed (via login/token.php and webservice/rest/server.php
# source) to mean "the credential itself is invalid", as opposed to a generic
# API error (bad params, missing capability, etc.).
_AUTH_ERRORCODES = frozenset({"invalidtoken", "invalidlogin"})


def _redact_url(url: str) -> str:
    """Return url with any 'token' query parameter value replaced, for safe logging."""
    parsed = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    redacted = [(key, "***" if key.lower() == "token" else value) for key, value in query]
    return urllib.parse.urlunsplit(parsed._replace(query=urllib.parse.urlencode(redacted)))


def _flatten_params(params: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """Flatten nested dict/list params into Moodle's PHP-style form field names.

    E.g. {"options": [{"name": "x", "value": 1}]} becomes
    {"options[0][name]": "x", "options[0][value]": "1"}.
    """
    flat: dict[str, str] = {}
    for key, value in params.items():
        field = f"{prefix}[{key}]" if prefix else str(key)
        if isinstance(value, dict):
            flat.update(_flatten_params(value, field))
        elif isinstance(value, (list, tuple)):
            flat.update(_flatten_params(dict(enumerate(value)), field))
        elif isinstance(value, bool):
            flat[field] = "1" if value else "0"
        elif value is None:
            flat[field] = ""
        else:
            flat[field] = str(value)
    return flat


def _raise_for_api_error(data: Any) -> None:
    if isinstance(data, dict) and "exception" in data and "errorcode" in data:
        errorcode = str(data.get("errorcode", "unknown"))
        message = str(data.get("message", ""))
        if errorcode in _AUTH_ERRORCODES:
            raise MoodleAuthenticationError(errorcode, message)
        raise MoodleAPIError(errorcode, message)


class MoodleClient:
    """Thin client for a Moodle site's REST Web Service API.

    Responsible only for talking to Moodle: building requests, authenticating
    with a token, and turning HTTP/API failures into typed exceptions. It has
    no knowledge of courses, storage, or Agente U's business logic.
    """

    def __init__(
        self,
        base_url: str,
        token: str,
        timeout: float = _DEFAULT_TIMEOUT,
        max_resource_bytes: int = MAX_RESOURCE_BYTES,
        expected_userid: int | None = None,
    ) -> None:
        if not base_url:
            raise ValueError("base_url is required")
        if not token:
            raise ValueError("token is required")

        parsed = urllib.parse.urlsplit(base_url.rstrip("/"))
        if parsed.scheme not in ("http", "https"):
            raise ValueError(f"Unsupported base_url scheme: {parsed.scheme!r}")
        hostname = (parsed.hostname or "").lower()
        if not hostname:
            raise ValueError(f"base_url has no hostname: {base_url!r}")
        # SEC-002. Refused here, in the constructor, rather than per request:
        # a client that would send the token in clear text must not come into
        # existence at all, so there is no code path that can reach call()
        # with an insecure connection.
        if parsed.scheme == "http" and hostname not in _LOCAL_HOSTNAMES:
            raise ValueError(
                f"base_url must use https for {hostname!r}: the Moodle web service "
                "token is sent in the body of every request, so over http it crosses "
                "the network in clear text. Plain http is accepted only for "
                + ", ".join(sorted(_LOCAL_HOSTNAMES))
                + " (a local test instance)."
            )

        self._scheme = parsed.scheme
        self._host = parsed.netloc
        # Hostname only (no port/userinfo), used to decide which URLs the
        # token may ever be sent to. Derived via urlsplit rather than string
        # matching so userinfo/port formatting can't confuse the comparison.
        self._trusted_hostname = (parsed.hostname or "").lower()
        self._rest_path = f"{parsed.path}/webservice/rest/server.php"
        self._token = token
        self._timeout = timeout
        self._max_resource_bytes = max_resource_bytes
        self._connection: http.client.HTTPConnection | None = None
        self._site_userid: int | None = None
        # SEC-010: who this installation believes the token belongs to. None
        # disables the check, which is what every test and any caller that
        # legitimately does not know the id yet relies on.
        self._expected_userid = expected_userid

    @classmethod
    def from_env(
        cls,
        *,
        url_var: str = "MOODLE_URL",
        token_var: str = "MOODLE_TOKEN",
        expected_userid_var: str = "MOODLE_EXPECTED_USERID",
        timeout: float = _DEFAULT_TIMEOUT,
        max_resource_bytes: int = MAX_RESOURCE_BYTES,
    ) -> MoodleClient:
        base_url = os.environ.get(url_var)
        token = os.environ.get(token_var)
        if not base_url or not token:
            raise ValueError(f"{url_var} and {token_var} must both be set in the environment")
        # Absent or unreadable means the check is off. preflight is what
        # insists on it being set; a malformed value here must not be read as
        # "expect user 0" and must not crash a client that would otherwise work.
        raw = os.environ.get(expected_userid_var, "").strip()
        expected_userid = int(raw) if raw.isdigit() else None
        return cls(base_url, token, timeout=timeout,
                   max_resource_bytes=max_resource_bytes,
                   expected_userid=expected_userid)

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def __enter__(self) -> MoodleClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- core request mechanism ----------------------------------------------

    def _get_connection(self) -> http.client.HTTPConnection:
        if self._connection is None:
            conn_cls = (
                http.client.HTTPSConnection if self._scheme == "https" else http.client.HTTPConnection
            )
            self._connection = conn_cls(self._host, timeout=self._timeout)
        return self._connection

    def call(self, function_name: str, params: dict[str, Any] | None = None) -> Any:
        """Call a Moodle web service function and return its parsed JSON result.

        Raises MoodleConnectionError, MoodleHTTPError, MoodleAuthenticationError,
        or MoodleAPIError on failure. Never returns silently corrupted data.
        """
        body_params = {
            "wstoken": self._token,
            "wsfunction": function_name,
            "moodlewsrestformat": "json",
        }
        body_params.update(_flatten_params(params or {}))
        body = urllib.parse.urlencode(body_params)
        headers = {"Content-Type": "application/x-www-form-urlencoded"}

        attempt = 0
        while True:
            attempt += 1
            started = time.monotonic()
            try:
                conn = self._get_connection()
                conn.request("POST", self._rest_path, body=body, headers=headers)
                response = conn.getresponse()
                raw = response.read()
                status = response.status
            except (http.client.HTTPException, OSError) as exc:
                # Drop the (possibly broken, e.g. idle-closed) connection so the
                # next attempt reconnects cleanly.
                self.close()
                if attempt > _MAX_RETRIES:
                    raise MoodleConnectionError(
                        f"Could not reach Moodle while calling '{function_name}'"
                    ) from exc
                logger.warning(
                    "Moodle call %s failed on attempt %d, retrying: %s",
                    function_name, attempt, exc.__class__.__name__,
                )
                time.sleep(_RETRY_BACKOFF_SECONDS * attempt)
                continue

            duration_ms = (time.monotonic() - started) * 1000
            logger.info("Moodle call %s -> HTTP %d (%.0f ms)", function_name, status, duration_ms)

            if status in _TRANSIENT_HTTP_STATUSES and attempt <= _MAX_RETRIES:
                logger.warning("Moodle returned HTTP %d for %s, retrying", status, function_name)
                time.sleep(_RETRY_BACKOFF_SECONDS * attempt)
                continue

            break

        if status != 200:
            raise MoodleHTTPError(status)

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise MoodleAPIError("invalidresponse", "Moodle response was not valid JSON") from exc

        _raise_for_api_error(data)
        return data

    # -- verified public operations -------------------------------------------

    def get_site_info(self) -> dict[str, Any]:
        """core_webservice_get_site_info: identity, version, and authorized functions.

        This is the one place the identity behind the token is learned, so it
        is where SEC-010 is enforced: if the caller said which user to expect
        and Moodle names a different one, nothing proceeds. Checked on every
        call rather than once, because the token is read from the environment
        per process and a replaced token must not be adopted silently.
        """
        data = self.call("core_webservice_get_site_info")
        userid = data.get("userid")
        if self._expected_userid is not None and userid != self._expected_userid:
            raise MoodleIdentityError(self._expected_userid, userid)
        if isinstance(userid, int):
            self._site_userid = userid
        return data

    def get_courses(self, user_id: int | None = None) -> list[dict[str, Any]]:
        """core_enrol_get_users_courses: courses the authenticated user can access.

        If user_id is omitted, uses the id cached from an earlier get_site_info()
        call, calling it first if necessary.
        """
        if user_id is None:
            user_id = self._site_userid or self.get_site_info().get("userid")
        if user_id is None:
            raise MoodleAPIError("missinguserid", "Could not determine the authenticated user's id")
        return self.call("core_enrol_get_users_courses", {"userid": user_id})

    def get_course_contents(self, course_id: int) -> list[dict[str, Any]]:
        """core_course_get_contents: sections, modules, and resources of a course."""
        return self.call("core_course_get_contents", {"courseid": course_id})

    def get_enrolled_courses_by_timeline_classification(
        self, classification: str
    ) -> list[dict[str, Any]]:
        """core_course_get_enrolled_courses_by_timeline_classification: the
        same official classification Moodle's own Dashboard and mobile app
        use to split the user's enrolled courses ('inprogress' | 'past' |
        'future') - the source of truth this project uses instead of
        reconstructing "current course" from startdate/enddate locally.
        """
        data = self.call(
            "core_course_get_enrolled_courses_by_timeline_classification",
            {"classification": classification, "limit": 0, "offset": 0, "sort": "fullname"},
        )
        return data.get("courses", [])

    def get_updates_since(self, course_id: int, since: int) -> dict[str, Any]:
        """core_course_get_updates_since: which of the user-visible modules
        of one course changed after `since` (Unix seconds, strictly greater).

        Returns Moodle's raw {"instances": [...], "warnings": [...]} - no
        interpretation here. Known limits (closed research, MOODLE_500_STABLE):
        deletions produce no signal, `timeupdated` is only present for the
        `configuration` area, and `itemids` mean different things per area.
        """
        return self.call(
            "core_course_get_updates_since", {"courseid": course_id, "since": since}
        )

    def _assert_trusted_file_url(self, file_url: str, parsed: urllib.parse.SplitResult) -> None:
        """Refuse to send the token anywhere but the configured Moodle host.

        Compares the exact hostname (not a suffix/substring check, so e.g.
        'evil-example.edu' or an unrelated subdomain is rejected), and if the
        configured site is https, also refuses to downgrade to plain http.
        """
        hostname = (parsed.hostname or "").lower()
        scheme_ok = parsed.scheme == self._scheme or (
            parsed.scheme == "https" and self._scheme == "http"
        )
        if parsed.scheme not in ("http", "https") or hostname != self._trusted_hostname or not scheme_ok:
            raise MoodleUntrustedURLError(
                f"Refusing to send the Moodle token to untrusted URL: {_redact_url(file_url)}"
            )

    def download_file(self, file_url: str, *, timeout: float | None = None) -> bytes:
        """Download a Moodle file (e.g. a webservice/pluginfile.php URL) using the token.

        Preserves any existing query parameters on file_url; replaces or adds
        the 'token' parameter rather than blindly appending one. The token is
        only ever sent to the Moodle host configured via base_url.
        """
        parsed = urllib.parse.urlsplit(file_url)
        self._assert_trusted_file_url(file_url, parsed)

        query = [
            (key, value)
            for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
            if key.lower() != "token"
        ]
        query.append(("token", self._token))
        authenticated_url = urllib.parse.urlunsplit(
            parsed._replace(query=urllib.parse.urlencode(query))
        )

        try:
            with urllib.request.urlopen(
                authenticated_url, timeout=timeout or self._timeout
            ) as response:
                # Refuse by the declared length first, so an oversized body is
                # never read into memory at all. MoodleResourceTooLargeError is
                # a MoodleError, not an OSError/ValueError/HTTPException, so it
                # passes through the handlers below untouched.
                declared_size: int | None = None
                declared = response.headers.get("Content-Length")
                if isinstance(declared, str) and declared.strip().isdigit():
                    declared_size = int(declared.strip())
                    if declared_size > self._max_resource_bytes:
                        raise MoodleResourceTooLargeError(declared_size, self._max_resource_bytes)
                # No (or unusable) Content-Length: read one byte past the limit
                # and refuse if it is reached, so a body that lies about its
                # size is still bounded.
                data = response.read(self._max_resource_bytes + 1)
                if len(data) > self._max_resource_bytes:
                    raise MoodleResourceTooLargeError(None, self._max_resource_bytes)
                # A short read is not an error to http.client when a length is
                # passed to read(), so a connection cut mid-body would other-
                # wise become a perfectly ordinary-looking version: hashed,
                # stored, extracted, and never fetched again, because Moodle's
                # timemodified did not change. Compared only when the server
                # did not encode the body, where Content-Length describes the
                # encoded bytes rather than these.
                encoded = response.headers.get("Content-Encoding")
                if declared_size is not None and not encoded and len(data) != declared_size:
                    raise MoodleConnectionError(
                        f"Truncated download ({len(data)} of {declared_size} bytes): "
                        f"{_redact_url(file_url)}"
                    )
                # An empty body with no declared length is indistinguishable
                # from a failed transfer, so it is treated as one. A file
                # Moodle genuinely serves as empty says Content-Length: 0 and
                # is accepted by the check above.
                if declared_size is None and not data:
                    raise MoodleConnectionError(
                        f"Empty download with no declared length: {_redact_url(file_url)}"
                    )
        except urllib.error.HTTPError as exc:
            raise MoodleHTTPError(exc.code) from None
        except (urllib.error.URLError, OSError) as exc:
            raise MoodleConnectionError(
                f"Could not download Moodle file: {_redact_url(file_url)}"
            ) from exc
        except http.client.HTTPException:
            # e.g. IncompleteRead on a truncated body, or InvalidURL for a
            # fileurl with control characters - InvalidURL's own message
            # embeds the authenticated URL, so the original is never chained.
            raise MoodleConnectionError(
                f"Could not download Moodle file: {_redact_url(file_url)}"
            ) from None
        except ValueError:
            # e.g. UnicodeEncodeError for a non-ASCII fileurl - the exception
            # object carries the authenticated URL (token included).
            raise MoodleError(
                f"Could not download Moodle file (invalid URL): {_redact_url(file_url)}"
            ) from None

        # Moodle serves API errors (e.g. an invalid/expired token) as HTTP 200
        # with a JSON error body here too, mirroring the REST endpoint.
        if data[:1] == b"{":
            try:
                payload = json.loads(data)
            except json.JSONDecodeError:
                payload = None
            if isinstance(payload, dict) and "exception" in payload:
                _raise_for_api_error(payload)

        return data
