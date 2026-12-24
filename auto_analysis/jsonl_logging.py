import json
import logging
import logging.handlers
import os

from typing import Optional


class JsonLinesFormatter(logging.Formatter):
    """
    Format each log record as a single line of JSON.

    Log calls should pass a dict as the message, with at least an `event_type` key:

        logging.info({"event_type": "config_loaded", "config_file": path})

    Plain-string messages (eg. from third-party libraries or the `warnings` module)
    are wrapped so that every line is still valid JSON. If the record carries
    exception info (eg. from `logging.exception(...)`), the formatted traceback is
    added to the log entry under a top-level `exception` key.
    """
    def format(self, record: logging.LogRecord) -> str:
        if isinstance(record.msg, dict):
            message = record.msg
        else:
            message = {"event_type": "log_message", "text": record.getMessage()}

        entry = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S") + f".{int(record.msecs):03d}",
            "level": record.levelname,
            "module": record.module,
            "function_name": record.funcName,
            "line_num": record.lineno,
            "message": message,
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)

        # `default=str` lets us log values like Path, set or datetime without
        # converting them at every call site.
        return json.dumps(entry, default=str)


def make_log_handler(log_file: Optional[str] = None, log_retention_days: int = 90) -> logging.Handler:
    """
    Make the handler that log records are written to.

    If a log file is given, logs are appended to it (so restarting doesn't overwrite
    it), and it's rotated at midnight. Rotated logs are named with the date they
    cover (eg. 'auto-analysis.log.jsonl.2026-10-05').

    :param log_file: Path to the log file. If None, log to stderr.
    :type log_file: Optional[str]
    :param log_retention_days: Number of rotated log files to keep. 0 keeps all of them.
    :type log_retention_days: int
    :return: The log handler.
    :rtype: logging.Handler
    """
    if log_file is None:
        return logging.StreamHandler()

    os.makedirs(os.path.dirname(os.path.abspath(log_file)), exist_ok=True)

    return logging.handlers.TimedRotatingFileHandler(
        log_file, when='midnight', backupCount=log_retention_days, encoding='utf-8')


def configure_logging(level: int = logging.INFO, log_file: Optional[str] = None, log_retention_days: int = 90) -> None:
    """
    Send JSON Lines-formatted logs to stderr, or to a file that's rotated daily.

    :param level: Minimum log level to emit.
    :type level: int
    :param log_file: Path to the log file. If None, log to stderr.
    :type log_file: Optional[str]
    :param log_retention_days: Number of rotated log files to keep. 0 keeps all of them.
    :type log_retention_days: int
    :return: None
    :rtype: None
    """
    handler = make_log_handler(log_file, log_retention_days)
    handler.setFormatter(JsonLinesFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    logging.captureWarnings(True)
