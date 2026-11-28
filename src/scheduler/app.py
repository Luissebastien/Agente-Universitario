"""Process wiring for `python -m scheduler`: builds the Jobs from the existing
services, and runs the daemon, a manual request, or a status report."""
from __future__ import annotations

import logging
import os
import signal
import sqlite3
import sys
from collections.abc import Callable
from datetime import datetime, timezone

from agent import weekly_plan
from database import extraction_repository as extraction_repo
from database import ingestion_repository as ingestion_repo
from database import reminder_repository as reminder_repo
from database import scheduler_repository as history
from database.db import connect
from extraction.extract import (
    MAX_FAILED_ATTEMPTS,
    UNSUPPORTED_EXTRACTOR_NAME,
    Extraction,
)
from extraction.ocr import DoctrOcrEngine
from ingestion.storage import FilesystemStorage
from moodle.client import MoodleClient
from moodle.exceptions import MoodleError
from notifications.providers import LogNotificationProvider, NotificationProvider
from notifications.service import NotificationService
from notifications.telegram import telegram_provider_from_env
from scheduler.config import (
    ALL_JOBS,
    EXTRACTION,
    INGESTION,
    MOODLE_SYNC,
    NOTIFICATIONS,
    SchedulerConfig,
)
from scheduler.jobs import (
    EXTRACTION_DEPTH,
    TRIGGER_MANUAL,
    ExtractionJob,
    IngestionJob,
    MoodleSyncJob,
    NotificationJob,
)
from scheduler import purge as purge_module
from scheduler.lock import SingleInstanceLock, is_locked
from scheduler.redaction import SecretRedactingFilter
from scheduler.scheduler import RequestResult, Scheduler

logger = logging.getLogger("scheduler")

EXIT_OK = 0
EXIT_JOB_FAILED = 1
EXIT_UNAVAILABLE = 2
EXIT_INTERRUPTED = 130


def build_scheduler(
    config: SchedulerConfig,
    conn: sqlite3.Connection,
    *,
    client_factory: Callable[[], MoodleClient] = MoodleClient.from_env,
    extraction_factory: Callable[[], Extraction] | None = None,
    provider: NotificationProvider | None = None,
) -> Scheduler:
    """The same Scheduler and Jobs for daemon, manual one-shot and tests.
    The Moodle token is only ever read from the environment, per run, by
    MoodleClient.from_env - never from configuration."""
    storage = FilesystemStorage(config.storage_path)
    if extraction_factory is None:
        def extraction_factory() -> Extraction:
            # DEC-053: docTR is the MVP OCR engine (model loads lazily on first OCR).
            return Extraction(storage, conn, ocr_engine=DoctrOcrEngine())
    service = NotificationService(
        conn, notification_provider(provider), config.timezone,
        # Resolved per cycle, not captured here: rules the student saved from
        # any interface take effect on the next run without a restart.
        lambda: reminder_repo.effective_rules(conn, config.notifications.reminders),
    )
    jobs = {
        MOODLE_SYNC: MoodleSyncJob(conn, client_factory),
        INGESTION: IngestionJob(conn, storage, client_factory, config.ingestion),
        EXTRACTION: ExtractionJob(extraction_factory, config.extraction),
        # The client is for one thing only: re-reading the submission status
        # of an assignment just before reminding about it, since reminders run
        # far more often than the sync that would otherwise refresh it.
        NOTIFICATIONS: NotificationJob(conn, service, client_factory),
    }
    return Scheduler(conn, jobs, config, on_job_failed=service.notify_job_failure)


def notification_provider(explicit: NotificationProvider | None = None) -> NotificationProvider:
    """Which channel delivers notifications in this process.

    Telegram when both of its environment variables are set, the process log
    otherwise. The choice is made per process from the environment alone, so
    enabling or disabling Telegram is a deployment change (set or remove the
    two variables and restart), never a code change - which is also the
    rollback path.
    """
    if explicit is not None:
        return explicit
    telegram = telegram_provider_from_env()
    if telegram is not None:
        logger.info("Notifications will be delivered to Telegram")
        return telegram
    logger.info("Telegram is not configured: notifications are written to the log only")
    return LogNotificationProvider()


def configure_logging(config: SchedulerConfig) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(_TimezoneFormatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s", config.timezone
    ))
    handler.addFilter(SecretRedactingFilter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    # One line per Moodle HTTP call would drown the job-level log; failures
    # and retries from the client are still WARNING and still shown.
    logging.getLogger("moodle.client").setLevel(logging.WARNING)


def run_daemon(config: SchedulerConfig) -> int:
    lock = SingleInstanceLock(config.lock_path)
    if not lock.try_acquire():
        print(f"Another scheduler process is already running (lock: {config.lock_path}).",
              file=sys.stderr)
        return EXIT_UNAVAILABLE
    conn = _open_database(config)
    previous_handlers = {}
    try:
        scheduler = build_scheduler(config, conn)
        previous_handlers = _install_stop_handlers(scheduler)
        scheduler.startup(one_shot=False)
        scheduler.run_forever()
        return EXIT_OK
    finally:
        _restore_handlers(previous_handlers)
        conn.close()
        lock.release()


def run_manual(config: SchedulerConfig, job_name: str) -> int:
    """Manual execution of one Job (its dependency chain continues normally).

    If no scheduler process is running, this process becomes the scheduler
    (holding the lock) until the work is done. If one is running, the request
    is handed to it: it runs as soon as the scheduler is free, and is dropped
    as a duplicate if that job is already running or queued.
    """
    lock = SingleInstanceLock(config.lock_path)
    if not lock.try_acquire():
        return _hand_over_request(config, job_name)
    conn = _open_database(config)
    previous_handlers = {}
    try:
        scheduler = build_scheduler(config, conn)
        previous_handlers = _install_stop_handlers(scheduler)
        scheduler.startup(one_shot=True)
        result = scheduler.request(job_name, TRIGGER_MANUAL)
        if result is RequestResult.DISABLED:
            print(f"{job_name} is disabled in the configuration "
                  "(see allow_manual_disabled_jobs).", file=sys.stderr)
            return EXIT_UNAVAILABLE
        scheduler.run_until_idle()
        last = history.last_execution(conn, job_name)
        return EXIT_JOB_FAILED if last is not None and last.status == history.STATUS_FAILED else EXIT_OK
    finally:
        _restore_handlers(previous_handlers)
        conn.close()
        lock.release()


def print_status(config: SchedulerConfig) -> int:
    if not config.database_path.exists():
        print("No scheduler database yet - the scheduler has never run with this configuration.")
        return EXIT_OK
    tz = config.timezone
    conn = connect(config.database_path)
    try:
        daemon = "running" if is_locked(config.lock_path) else "not running"
        print(f"Scheduler process: {daemon}")
        running = history.running_executions(conn)
        if running:
            for execution in running:
                print(f"Current job: {execution.job_name} (attempt {execution.attempt}, "
                      f"since {_local(execution.started_at, tz)})")
        else:
            print("Current job: none")
        requests = history.pending_requests(conn)
        if requests:
            print("Manual requests waiting for the scheduler: "
                  + ", ".join(f"{r['job_name']} ({_local(r['requested_at'], tz)})" for r in requests))
        for job_name in ALL_JOBS:
            print(f"\n[{job_name}] enabled={config.is_enabled(job_name)}")
            last = history.last_execution(conn, job_name)
            if last is None:
                print("  last execution: never")
                continue
            duration = f"{last.duration_seconds:.1f}s" if last.duration_seconds is not None else "-"
            print(f"  last execution: {last.status} at {_local(last.started_at, tz)} "
                  f"(trigger={last.trigger}, attempt {last.attempt}, {duration}, "
                  f"items={last.items_processed if last.items_processed is not None else '-'})")
            if last.detail:
                print(f"  detail: {last.detail}")
            failure = history.last_execution(conn, job_name, history.STATUS_FAILED)
            if failure is not None:
                print(f"  last failure: {_local(failure.started_at, tz)}: {failure.error}")
        _print_reminders(conn, config)
        _print_deferrals(conn, tz)
        _print_abandoned_extractions(conn, tz)
    finally:
        conn.close()
    return EXIT_OK


def run_weekly_plan(config: SchedulerConfig) -> int:
    """Print this week's plan, built from what is already synchronised.

    Reads only, calls nothing: the plan is whatever the last successful sync
    left behind, which is also why it can be run at any time without waiting
    for a cycle.
    """
    if not config.database_path.exists():
        print("No database yet - the scheduler has never run.", file=sys.stderr)
        return EXIT_UNAVAILABLE
    conn = connect(config.database_path)
    try:
        plan = weekly_plan.build(conn, config.timezone, datetime.now(config.timezone))
        print(weekly_plan.render(plan))
    finally:
        conn.close()
    return EXIT_OK


def run_whoami() -> int:
    """Print the userid Moodle gives for the configured token (SEC-010).

    Exists to answer the one question the identity check creates: what should
    MOODLE_EXPECTED_USERID hold? The check is deliberately not applied here -
    this is how the value is discovered, so refusing to run without it would
    be circular. When the variable is already set, the answer says whether it
    agrees, which is also how a swapped token is diagnosed.
    """
    try:
        with MoodleClient.from_env(expected_userid_var="") as client:
            info = client.get_site_info()
    except MoodleError as exc:
        print(f"Could not ask Moodle: {safe_error(exc)}", file=sys.stderr)
        return EXIT_UNAVAILABLE

    userid = info.get("userid")
    print(f"Moodle reports this token belongs to userid: {userid}")
    expected = os.environ.get("MOODLE_EXPECTED_USERID", "").strip()
    if not expected:
        print("\nMOODLE_EXPECTED_USERID is not set. Add this line to the "
              "environment file:")
        print(f"\n    MOODLE_EXPECTED_USERID={userid}\n")
        print("From then on a replaced token stops the process instead of "
              "quietly syncing someone else's courses.")
    elif expected == str(userid):
        print(f"MOODLE_EXPECTED_USERID={expected} agrees. Nothing to do.")
    else:
        print(f"\nMOODLE_EXPECTED_USERID is {expected}, which does NOT match.",
              file=sys.stderr)
        print("Either the token was replaced, or the variable is wrong. The "
              "scheduler will refuse to sync until they agree.", file=sys.stderr)
        return EXIT_UNAVAILABLE
    return EXIT_OK


def run_purge(config: SchedulerConfig, *, confirmed: bool) -> int:
    """Delete every academic row and stored original, after backing up.

    Three guards, in order, because this is the only destructive command in
    the system: the scheduler must not be running, the operator must have said
    so explicitly, and a backup must succeed before anything is deleted.
    """
    if not config.database_path.exists():
        print("No database to purge.", file=sys.stderr)
        return EXIT_UNAVAILABLE

    running = is_locked(config.lock_path)
    conn = connect(config.database_path)
    try:
        counts = purge_module.count_academic_rows(conn)
        total = sum(counts.values())
        if not confirmed:
            # Reporting is read-only, so it runs with the scheduler up. Only
            # the deletion below needs the process stopped.
            print("This deletes ALL academic data: courses, assignments, grades, "
                  "calendar, materials and every downloaded original.\n")
            for table, count in counts.items():
                if count:
                    print(f"  {table:32} {count:>7} row(s)")
            print(f"\n  {'total':32} {total:>7} row(s)")
            print(f"\nKept: {', '.join(purge_module.KEPT_TABLES)}")
            print("\nA backup is written first. The next startup re-syncs "
                  "everything Moodle still has.")
            if running:
                print("\nThe scheduler is running, so these counts may shift; "
                      "it must be stopped before the purge itself.")
            print("\nNothing was deleted. Re-run with --yes to proceed.")
            return EXIT_OK

        if running:
            # Deleting under a live writer could remove rows a job is mid-way
            # through using, and would orphan whatever it just downloaded.
            print("A scheduler process is running. Stop it first "
                  "(sudo systemctl stop agente-u), then run this again.", file=sys.stderr)
            return EXIT_UNAVAILABLE

        report = purge_module.purge(
            conn, config.storage_path, config.database_path.parent
        )
    finally:
        conn.close()

    print(f"Backup written: {report.backup_path}")
    print(f"Deleted {report.total_rows} row(s) across {len(report.rows_by_table)} table(s)")
    print(f"Removed {report.originals_removed} stored original(s), "
          f"{report.bytes_freed / 1048576:.1f} MB freed")
    print("\nStart the scheduler when ready; its first run is a full sync.")
    return EXIT_OK


def _print_reminders(conn: sqlite3.Connection, config: SchedulerConfig) -> None:
    """The reminder rules actually in force, and where they came from.

    Worth printing even though nothing can change them from outside yet: it
    is the only way to tell at a glance whether a host is running its
    configured rules or a set saved through some interface.
    """
    stored = reminder_repo.get_rules(conn)
    rules = reminder_repo.effective_rules(conn, config.notifications.reminders)
    source = "set by the student" if stored is not None else "from scheduler.toml"
    print(f"\nReminders ({source}), checked every "
          f"{config.notifications.interval_hours}h:")
    if not rules:
        print("  none: no reminder will be sent")
        return
    lower = 0
    for rule in sorted(rules, key=lambda r: r.offset_seconds):
        print(f"  [{rule.id}] when between {lower // 3600}h and "
              f"{rule.offset_seconds // 3600}h remain -> {rule.notification_type}")
        lower = rule.offset_seconds


def _print_abandoned_extractions(conn: sqlite3.Connection, tz) -> None:
    """Documents the system has stopped trying to read, and why.

    A version that fails its allowed attempts stops being offered for
    extraction and is never mentioned again: the job reports '0 still
    pending' and looks healthy. Printed here for the same reason deferrals
    are - these are the only places where the system would otherwise imply
    that content was processed when it was not.
    """
    rows = extraction_repo.list_abandoned_versions(
        conn, EXTRACTION_DEPTH, MAX_FAILED_ATTEMPTS, UNSUPPORTED_EXTRACTOR_NAME
    )
    if not rows:
        return
    print(f"\nNot extracted ({len(rows)} document(s) gave up after "
          f"{MAX_FAILED_ATTEMPTS} attempts):")
    for row in rows:
        size = f"{row['size_bytes'] / 1048576:.1f} MB" if row["size_bytes"] else "size unknown"
        print(f"  {row['name']} - {size} mimetype={row['mimetype']!r} "
              f"course={row['course_id']}")
        print(f"      {row['failures']} failure(s), last at "
              f"{_local(row['last_attempt_at'], tz)}: {row['last_error']}")


def _print_deferrals(conn: sqlite3.Connection, tz) -> None:
    """Resources evaluated and not ingested, largest first.

    This is the place to read before retuning the download limit: it shows
    what was actually skipped, how big it was, and which limit was in force
    at the time.
    """
    deferrals = ingestion_repo.list_deferrals(conn)
    if not deferrals:
        return
    print(f"\nNot ingested ({len(deferrals)} resource(s) waiting for a decision):")
    for row in deferrals:
        size = (
            f"{row['size_bytes'] / 1048576:.1f} MB"
            if row["size_bytes"] is not None
            else "size not declared"
        )
        print(
            f"  [{row['reason']}] {row['name']} - {size} "
            f"(limit in force: {row['limit_bytes'] / 1048576:.0f} MB) "
            f"course={row['course_id']} since {_local(row['deferred_at'], tz)}"
        )


# ---- helpers ------------------------------------------------------------

class _TimezoneFormatter(logging.Formatter):
    """Log timestamps in the configured timezone, not the host OS zone."""

    def __init__(self, fmt: str, tz) -> None:
        super().__init__(fmt)
        self._tz = tz

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        return datetime.fromtimestamp(record.created, self._tz).isoformat(timespec="seconds")


def _open_database(config: SchedulerConfig) -> sqlite3.Connection:
    config.database_path.parent.mkdir(parents=True, exist_ok=True)
    return connect(config.database_path)


def _hand_over_request(config: SchedulerConfig, job_name: str) -> int:
    conn = _open_database(config)
    try:
        requested_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        history.add_request(conn, job_name, requested_at)
    except sqlite3.OperationalError as exc:
        print(f"The scheduler database is busy ({exc}); please try again.", file=sys.stderr)
        return EXIT_UNAVAILABLE
    finally:
        conn.close()
    print(f"A scheduler process is running: the {job_name} request was handed to it. It runs as "
          "soon as the scheduler is free (or is dropped if it is already running/queued). "
          "Use --status to follow it.")
    return EXIT_OK


def _install_stop_handlers(scheduler: Scheduler) -> dict:
    """First Ctrl+C / Ctrl+Break / SIGTERM: finish the current item, run
    nothing more, exit cleanly. A second one aborts immediately. On Windows,
    closing the console or killing the process skips this; the next startup
    marks the abandoned attempt as failed."""
    previous: dict = {}

    def handle(signum, frame) -> None:
        logger.warning("Stop requested: finishing the current item, then exiting "
                       "(press Ctrl+C again to abort immediately)")
        scheduler.request_stop()
        _restore_handlers(previous)

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        signum = getattr(signal, name, None)
        if signum is not None:
            previous[signum] = signal.signal(signum, handle)
    return previous


def _restore_handlers(previous: dict) -> None:
    for signum, handler in list(previous.items()):
        signal.signal(signum, handler)
    previous.clear()


def _local(utc_iso: str, tz) -> str:
    return datetime.fromisoformat(utc_iso).astimezone(tz).isoformat(timespec="seconds")
