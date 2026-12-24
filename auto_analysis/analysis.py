import datetime
import json
import logging
import os
import shutil
import signal
import socket
import subprocess
import threading

from typing import Optional

from auto_analysis.model import Analysis, AnalysisStatus, Config

# Files written to a pipeline's output dir, to keep track of its status.
IN_PROGRESS_FILENAME = 'analysis_in_progress.json'
COMPLETE_FILENAME = 'analysis_complete.json'
FAILED_FILENAME = 'analysis_failed.json'

# How long nextflow has to cancel its jobs and exit, before it's killed.
PIPELINE_STOP_TIMEOUT_SECONDS = 120

# How often to check if the pipeline has finished.
POLL_INTERVAL_SECONDS = 1


def build_pipeline_command(config: Config, analysis: Analysis) -> list[str]:
    """
    Builds the pipeline command to be executed.

    :param config: Application config.
    :type config: Config
    :param analysis: The analysis
    :type analysis: Analysis
    :return: The pipeline command to be executed
    :rtype: list[str]
    """
    pipeline_command = [
        'nextflow',
        '-log', analysis.log_path,
        'run',
        analysis.pipeline.name,
        '-r', analysis.pipeline.version,
        '-profile', 'conda',
        '--cache', config.conda_cache_dir,
        '-work-dir', analysis.work_dir,
        '-with-report', analysis.report_path,
        '-with-trace', analysis.trace_path,
        '-with-timeline', analysis.timeline_path,
    ]

    for flag, value in analysis.parameters.items():
        if value is None:
            pipeline_command += ['--' + flag]
        else:
            pipeline_command += ['--' + flag, value]

    return list(map(str, pipeline_command))


def write_json_atomic(path: str, obj: object) -> None:
    """
    Write `obj` to `path` as JSON, via a temporary file that is renamed over
    `path`, so that readers never see a partially-written file.
    """
    tmp_path = path + '.tmp'
    with open(tmp_path, 'w') as f:
        json.dump(obj, f, indent=2)
        f.write('\n')
    os.replace(tmp_path, path)


def _process_exists(pid: Optional[int]) -> bool:
    if pid is None:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # It exists, but belongs to another user.
        pass
    return True


def get_analysis_status(analysis: Analysis) -> AnalysisStatus:
    """
    Determine the status of an analysis from the files in its output directory.

    :param analysis: The analysis
    :type analysis: Analysis
    :return: Its status
    :rtype: AnalysisStatus
    """
    outdir = analysis.outdir
    if not os.path.exists(outdir):
        return AnalysisStatus.not_started
    if os.path.exists(os.path.join(outdir, COMPLETE_FILENAME)):
        return AnalysisStatus.complete
    if os.path.exists(os.path.join(outdir, FAILED_FILENAME)):
        return AnalysisStatus.failed

    try:
        with open(os.path.join(outdir, IN_PROGRESS_FILENAME), 'r') as f:
            in_progress = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return AnalysisStatus.unknown

    # We only run one pipeline at a time, so if this process started it, it isn't running any more.
    service_running = in_progress['pid'] != os.getpid() and _process_exists(in_progress['pid'])
    if in_progress['hostname'] != socket.gethostname() or service_running or _process_exists(in_progress['nextflow_pid']):
        return AnalysisStatus.in_progress

    return AnalysisStatus.interrupted


def _stop_pipeline(process: subprocess.Popen) -> None:
    """
    Ask nextflow to stop, so that it can cancel its jobs. Kill it if it takes too long.
    """
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=PIPELINE_STOP_TIMEOUT_SECONDS)
    except ProcessLookupError:
        pass
    except subprocess.TimeoutExpired:
        logging.warning({"event_type": "pipeline_stop_timed_out", "nextflow_pid": process.pid})
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def _run_command(command: list[str], cwd: str, output_path: str, stop: threading.Event, on_start) -> Optional[int]:
    """
    Run a command, writing its output to a file.

    :return: Exit status, or None if it was stopped because a shutdown was requested.
    """
    with open(output_path, 'w') as output:
        # Run it in its own session, so that Ctrl-C is only sent to us, and we decide what to do.
        process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            on_start(process.pid)
            while process.poll() is None:
                if stop.wait(POLL_INTERVAL_SECONDS):
                    _stop_pipeline(process)
                    return None
        except BaseException:
            # Never leave the pipeline running without us (eg. after a second Ctrl-C).
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            raise

    # systemd or a user may have signalled nextflow at the same time as us.
    if process.returncode != 0 and stop.is_set():
        return None

    return process.returncode


def run_analysis(config: Config, analysis: Analysis, stop: threading.Event) -> AnalysisStatus:
    """
    Run an analysis that hasn't been started yet.

    - If the pipeline completes, `analysis_complete.json` is written to the output directory.
    - If it fails, `analysis_failed.json` is written instead. The output and work directories are
      kept for debugging, and it isn't tried again until the output directory is deleted.
    - If a shutdown is requested, the pipeline is stopped. The output and work directories
      are deleted, so that the analysis is started again after a restart.
    - If the pipeline can't be started at all (eg. nextflow isn't installed), the directories are deleted
      and an exception is raised, so that it's tried again on the next scan.

    :param config: Application config.
    :type config: Config
    :param analysis: The analysis
    :type analysis: Analysis
    :param stop: Event that is set when a shutdown has been requested.
    :type stop: threading.Event
    :return: Its status: complete, failed or interrupted
    :rtype: AnalysisStatus
    """
    sequencing_run_id = analysis.sequencing_run.sequencing_run_id
    pipeline_command = build_pipeline_command(config, analysis)
    outdir = str(analysis.outdir)
    work_dir = str(analysis.work_dir)
    # Nextflow writes a description of what went wrong here, if it fails.
    nextflow_output_path = os.path.join(work_dir, 'nextflow_output.txt')
    in_progress_path = os.path.join(outdir, IN_PROGRESS_FILENAME)

    analysis_tracking = {"timestamp_analysis_start": datetime.datetime.now().isoformat()}

    def write_in_progress(nextflow_pid=None):
        write_json_atomic(in_progress_path, {
            **analysis_tracking,
            "hostname": socket.gethostname(),
            "pid": os.getpid(),
            "nextflow_pid": nextflow_pid,
            "work_dir": work_dir,
        })

    # If either of these already exists, it isn't ours to delete, so create them before the `try` block.
    os.makedirs(work_dir)
    try:
        os.makedirs(outdir)
    except OSError:
        os.rmdir(work_dir)
        raise

    try:
        write_in_progress()
        logging.info({
            "event_type": "analysis_started",
            "sequencing_run_id": sequencing_run_id,
            "pipeline_command": pipeline_command,
        })
        returncode = _run_command(pipeline_command, work_dir, nextflow_output_path, stop, write_in_progress)
    except BaseException:
        shutil.rmtree(outdir, ignore_errors=True)
        shutil.rmtree(work_dir, ignore_errors=True)
        raise

    if returncode is None:
        shutil.rmtree(outdir, ignore_errors=True)
        shutil.rmtree(work_dir, ignore_errors=True)
        logging.warning({
            "event_type": "analysis_interrupted",
            "sequencing_run_id": sequencing_run_id,
            "pipeline_command": pipeline_command,
        })
        return AnalysisStatus.interrupted

    if returncode != 0:
        with open(nextflow_output_path, 'r', errors='replace') as f:
            nextflow_output = f.read()[-5000:]
        write_json_atomic(os.path.join(outdir, FAILED_FILENAME), {
            **analysis_tracking,
            "timestamp_analysis_failed": datetime.datetime.now().isoformat(),
            "exit_status": returncode,
            "work_dir": work_dir,
            "nextflow_output": nextflow_output,
        })
        os.remove(in_progress_path)
        logging.error({
            "event_type": "analysis_failed",
            "sequencing_run_id": sequencing_run_id,
            "pipeline_command": pipeline_command,
            "exit_status": returncode,
            "analysis_output_dir": outdir,
            "analysis_work_dir": work_dir,
            "nextflow_output": nextflow_output,
        })
        return AnalysisStatus.failed

    analysis_tracking["timestamp_analysis_complete"] = datetime.datetime.now().isoformat()
    write_json_atomic(os.path.join(outdir, COMPLETE_FILENAME), analysis_tracking)
    os.remove(in_progress_path)
    logging.info({
        "event_type": "analysis_complete",
        "sequencing_run_id": sequencing_run_id,
        "pipeline_command": pipeline_command,
    })

    return AnalysisStatus.complete


def clean_up_interrupted_analysis(analysis: Analysis) -> None:
    """
    Delete the output directory of an interrupted analysis, and the work directory of the attempt that was interrupted.

    :param analysis: An analysis with status `interrupted`.
    :type analysis: Analysis
    :return: None
    :rtype: None
    """
    # Each attempt has its own work directory, so this isn't the same as `analysis.work_dir`.
    with open(os.path.join(analysis.outdir, IN_PROGRESS_FILENAME), 'r') as f:
        work_dir = json.load(f)['work_dir']
    logging.warning({
        "event_type": "interrupted_analysis_deleted",
        "sequencing_run_id": analysis.sequencing_run.sequencing_run_id,
        "analysis_output_dir": analysis.outdir,
        "analysis_work_dir": work_dir,
    })
    shutil.rmtree(work_dir, ignore_errors=True)
    shutil.rmtree(analysis.outdir)
