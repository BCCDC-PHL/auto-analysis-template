import glob
import logging
import os
import threading

from typing import Iterator, Optional

from auto_analysis.analysis import clean_up_interrupted_analysis, get_analysis_status, run_analysis
from auto_analysis.instrument import determine_instrument_type, sequencing_run_id_sort_key
from auto_analysis.model import AnalysisStatus, Config, SequencingRun
from auto_analysis.notification import send_notification_email
from auto_analysis.post_analysis import post_analysis
from auto_analysis.pre_analysis import check_analysis_dependencies_complete, prepare_analysis


def find_sequencing_runs(config: Config, check_symlinks_complete: bool=True) -> Iterator[Optional[SequencingRun]]:
    """
    Find all sequencing runs in the fastq_by_run_dir.

    :param config: Application config.
    :type config: Config
    :param check_symlinks_complete: Whether or not to check for the presence of a `symlinks_complete.json` file in each directory.
    :type check_symlinks_complete: bool
    :return: A sequencing run to analyze, or None
    :rtype: Iterator[Optional[SequencingRun]]
    """
    with os.scandir(config.fastq_by_run_dir) as entries:
        subdirs = sorted(entries, key=lambda entry: sequencing_run_id_sort_key(entry.name), reverse=config.analyze_runs_in_reverse_order)

    for subdir in subdirs:
        sequencing_run_id = subdir.name
        fastq_directory = config.fastq_by_run_dir / sequencing_run_id
        instrument_type = determine_instrument_type(sequencing_run_id)

        if check_symlinks_complete:
            ready_to_analyze = (fastq_directory / 'symlinks_complete.json').exists()
        else:
            ready_to_analyze = True

        conditions_checked = {
            "is_directory": subdir.is_dir(),
            "matches_sequencing_run_id_format": instrument_type is not None,
            "ready_to_analyze": ready_to_analyze,
        }

        if all(conditions_checked.values()):
            logging.info({
                "event_type": "fastq_directory_found",
                "sequencing_run_id": sequencing_run_id,
                "fastq_directory_path": fastq_directory,
            })
            yield SequencingRun(
                sequencing_run_id=sequencing_run_id,
                fastq_directory=fastq_directory,
                instrument_type=instrument_type,
            )
        else:
            logging.debug({
                "event_type": "directory_skipped",
                "fastq_directory": fastq_directory,
                "conditions_checked": conditions_checked,
            })
            yield None


def scan(config: Config) -> Iterator[Optional[SequencingRun]]:
    """
    Find all sequencing runs that are ready to be analyzed.

    :param config: Application config.
    :type config: Config
    :return: A sequencing run to analyze, or None
    :rtype: Iterator[Optional[SequencingRun]]
    """
    logging.info({"event_type": "scan_start"})
    yield from find_sequencing_runs(config)


def get_library_fastq_paths(fastq_input_dir: str):
    """
    Get the paths to all of the fastq files in a directory.
    param: fastq_input_dir: Path to a directory containing fastq files.
    type: fastq_input_dir: str
    return: Paths to R1 and R2 fastq files, indexed by library ID. Keys of the dict are library IDs, values are dicts with keys: ['ID', 'R1', 'R2'].
    rtype: dict[str, dict[str, str]]
    """
    fastq_paths_by_library_id = {}
    for fastq_file in glob.glob(os.path.join(fastq_input_dir, '*.f*q.gz')):
        fastq_file_basename = os.path.basename(fastq_file)
        fastq_file_abspath = os.path.abspath(fastq_file)
        fastq_file_basename_parts = fastq_file_basename.split('_')
        library_id = fastq_file_basename_parts[0]
        if library_id not in fastq_paths_by_library_id:
            fastq_paths_by_library_id[library_id] = {
                'ID': library_id,
                'R1': None,
                'R2': None,
            }
        if '_R1' in fastq_file_basename:
            fastq_paths_by_library_id[library_id]['R1'] = fastq_file_abspath
        elif '_R2' in fastq_file_basename:
            fastq_paths_by_library_id[library_id]['R2'] = fastq_file_abspath

    return fastq_paths_by_library_id


def analyze_sequencing_run(config: Config, sequencing_run: SequencingRun, stop: threading.Event) -> None:
    """
    Analyze a sequencing run with each pipeline that is defined in the config. Skips any analyses that have already
    been completed, or have failed. If an analysis was interrupted, it's started again.

    Some pipelines may specify that they depend on the outputs of another through their 'dependencies' config.
    For those pipelines, we confirm that all of the upstream analyses that we depend on are complete, or
    the analysis will be skipped.

    :param config: Application config.
    :type config: Config
    :param sequencing_run: The sequencing run to be analyzed.
    :type sequencing_run: SequencingRun
    :param stop: Event that is set when a shutdown has been requested.
    :type stop: threading.Event
    :return: None
    :rtype: None
    """
    sequencing_run_id = sequencing_run.sequencing_run_id
    any_analysis_completed = False

    for pipeline in config.pipelines:
        if stop.is_set():
            return

        analysis = prepare_analysis(config, sequencing_run, pipeline)
        if not analysis:
            logging.error({"event_type": "prepare_analysis_failed", "sequencing_run_id": sequencing_run_id, "pipeline_name": pipeline.name})
            return
        logging.debug({"event_type": "prepare_analysis_complete", "sequencing_run_id": sequencing_run_id, "pipeline_name": pipeline.name})

        status = get_analysis_status(analysis)
        if status == AnalysisStatus.complete:
            logging.debug({"event_type": "analysis_already_complete", "sequencing_run_id": sequencing_run_id, "pipeline_name": pipeline.name})
            continue
        if status == AnalysisStatus.interrupted:
            clean_up_interrupted_analysis(analysis)
            status = AnalysisStatus.not_started

        conditions_checked = {
            'pipeline_dependencies_met': check_analysis_dependencies_complete(config, analysis),
            'analysis_not_already_started': status == AnalysisStatus.not_started,
        }
        if not all(conditions_checked.values()):
            logging.warning({
                "event_type": "analysis_skipped",
                "pipeline_name": pipeline.name,
                "pipeline_version": pipeline.version,
                "pipeline_dependencies": [dependency.pipeline_name for dependency in pipeline.dependencies],
                "sequencing_run_id": sequencing_run_id,
                "conditions_checked": conditions_checked,
                "analysis_status": status,
                "analysis_output_dir": analysis.outdir,
            })
            continue

        if run_analysis(config, analysis, stop) == AnalysisStatus.complete:
            any_analysis_completed = True
            post_analysis(config, analysis)

    if any_analysis_completed and config.notification.get('send_notification_emails', False):
        try:
            send_notification_email(config.analysis_output_dir / sequencing_run_id, config.notification)
        except Exception:
            # The analyses themselves are fine, so carry on.
            logging.exception({"event_type": "send_notification_email_failed", "sequencing_run_id": sequencing_run_id})
