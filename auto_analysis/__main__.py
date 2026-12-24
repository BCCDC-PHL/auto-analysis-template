#!/usr/bin/env python

import argparse
import datetime
import logging
import os
import signal
import sys
import threading

import auto_analysis.config
import auto_analysis.core as core
from auto_analysis.jsonl_logging import configure_logging
from auto_analysis.model import Config

LOG_LEVELS = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']


def install_signal_handlers() -> threading.Event:
    """
    Request a graceful shutdown on SIGINT (Ctrl-C) or SIGTERM.

    The first signal sets the returned event. It's checked between
    analyses, and while sleeping between scans. If a pipeline is running, it's stopped and
    its partial outputs are removed, so that the analysis is started again
    after a restart (see `analysis.run_analysis`). A second signal stops the process
    immediately, without waiting for the pipeline to stop cleanly.

    :return: Event that is set when a shutdown has been requested.
    :rtype: threading.Event
    """
    stop = threading.Event()

    # Python runs signal handlers in the main thread, in between whatever else it's doing. It may be
    # writing a log entry or holding the lock in `stop`, so logging or setting `stop` in a handler could fail or
    # deadlock. If it's just about to wait, the handler may not run until it's finished waiting.
    # So we have the signal number written to a pipe as soon as it arrives, and act on it in another thread.
    read_fd, write_fd = os.pipe()
    os.set_blocking(write_fd, False)
    signal.set_wakeup_fd(write_fd)

    def wait_for_signal():
        signum = os.read(read_fd, 1)[0]
        try:
            logging.info({"event_type": "shutdown_requested", "signal": signal.Signals(signum).name})
        finally:
            stop.set()

    threading.Thread(target=wait_for_signal, daemon=True).start()

    def restore_default_handlers(signum, frame):
        # Raises KeyboardInterrupt
        signal.signal(signal.SIGINT, signal.default_int_handler)
        signal.signal(signal.SIGTERM, signal.default_int_handler)

    signal.signal(signal.SIGINT, restore_default_handlers)
    signal.signal(signal.SIGTERM, restore_default_handlers)

    return stop


def reload_config(config_path: str, previous: Config) -> Config:
    """
    Reload the config file. If it can't be loaded, log an error and keep using
    the last valid config.

    :param config_path: Path to the config file.
    :type config_path: str
    :param previous: The last config that was loaded successfully.
    :type previous: Config
    :return: The newly-loaded config, or `previous` if loading failed.
    :rtype: Config
    """
    try:
        config = auto_analysis.config.load_config(config_path)
    except Exception:
        logging.exception({"event_type": "load_config_failed", "config_file": os.path.abspath(config_path)})
        return previous

    logging.debug({"event_type": "config_loaded", "config_file": os.path.abspath(config_path)})

    return config


def run_scan(config_path: str, config: Config, stop: threading.Event) -> Config:
    """
    Run one complete scan: analyze each sequencing run that is ready.

    A failure while analyzing one sequencing run is logged and the scan moves on to
    the next one. Any other failure propagates to the caller and ends this scan.

    :param config_path: Path to the config file, reloaded before each sequencing run.
    :type config_path: str
    :param config: Application config.
    :type config: Config
    :param stop: Event that is set when a shutdown has been requested.
    :type stop: threading.Event
    :return: The most recently loaded config.
    :rtype: Config
    """
    scan_start_timestamp = datetime.datetime.now()

    for sequencing_run in core.scan(config):
        # core.scan yields None for directories that it skips.
        if sequencing_run is None:
            continue
        if stop.is_set():
            break
        # Reload before each sequencing run so that changes to the config take effect without
        # waiting for the next scan, which could be hours away.
        config = reload_config(config_path, config)
        try:
            core.analyze_sequencing_run(config, sequencing_run, stop)
        except Exception:
            logging.exception({
                "event_type": "analyze_sequencing_run_failed",
                "sequencing_run_id": sequencing_run.sequencing_run_id,
            })

    if stop.is_set():
        logging.info({"event_type": "scan_interrupted"})
        return config

    scan_duration_seconds = (datetime.datetime.now() - scan_start_timestamp).total_seconds()
    logging.info({"event_type": "scan_complete", "scan_duration_seconds": scan_duration_seconds})

    return config


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('-c', '--config', required=True)
    parser.add_argument('--log-level', type=str.upper, choices=LOG_LEVELS, default='INFO')
    parser.add_argument('--log-file', help='Append logs to this file, rotated daily at midnight (default: log to stderr)')
    parser.add_argument('--log-retention-days', type=int, default=90, help='Number of rotated log files to keep. 0 keeps all of them (default: 90)')
    parser.add_argument('--once', action='store_true', help='Run a single scan, then exit (status 1 if the scan failed)')
    args = parser.parse_args()

    configure_logging(getattr(logging, args.log_level), args.log_file, args.log_retention_days)
    logging.debug({"event_type": "debug_logging_enabled"})

    # If the config can't be loaded at startup, there's nothing useful we can do.
    try:
        config = auto_analysis.config.load_config(args.config)
    except Exception:
        logging.critical({"event_type": "load_config_failed", "config_file": os.path.abspath(args.config)}, exc_info=True)
        return 1
    logging.info({"event_type": "config_loaded", "config_file": os.path.abspath(args.config)})

    stop = install_signal_handlers()

    try:
        while True:
            scan_failed = False
            try:
                config = run_scan(args.config, config, stop)
            except Exception:
                # Eg. the fastq or output dir is temporarily unavailable.
                # Log it and try again on the next scan.
                logging.exception({"event_type": "scan_failed"})
                scan_failed = True

            if args.once:
                return 1 if scan_failed else 0

            # Returns early (True) if a shutdown is requested while we're waiting.
            if stop.wait(config.scan_interval_seconds):
                break
            config = reload_config(args.config, config)
    except KeyboardInterrupt:
        # A second signal, after a shutdown was already requested.
        logging.warning({"event_type": "shutdown_forced"}, exc_info=True)
        return 130

    logging.info({"event_type": "shutdown_complete"})

    return 0


if __name__ == '__main__':
    sys.exit(main())
