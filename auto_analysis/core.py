import copy
import glob
import logging
import os
import threading

from typing import Iterator, Optional

import auto_analysis.pre_analysis as pre_analysis
import auto_analysis.analysis as analysis
import auto_analysis.post_analysis as post_analysis

from auto_analysis.instrument import determine_instrument_type, run_id_sort_key
from auto_analysis.model import Config, Run
from auto_analysis.notification import send_notification_email


def find_fastq_dirs(config: Config, check_symlinks_complete: bool=True) -> Iterator[Optional[Run]]:
    """
    Find all directories in the fastq_by_run_dir that match the expected format for a sequencing run directory.

    :param config: Application config.
    :type config: Config
    :param check_symlinks_complete: Whether or not to check for the presence of a `symlinks_complete.json` file in each run directory.
    :type check_symlinks_complete: bool
    :return: A sequencing run to analyze, or None
    :rtype: Iterator[Optional[Run]]
    """
    with os.scandir(config.fastq_by_run_dir) as entries:
        subdirs = sorted(entries, key=lambda entry: run_id_sort_key(entry.name), reverse=config.analyze_runs_in_reverse_order)

    for subdir in subdirs:
        run_id = subdir.name
        run_fastq_directory = config.fastq_by_run_dir / run_id
        instrument_type = determine_instrument_type(run_id)

        if check_symlinks_complete:
            ready_to_analyze = (run_fastq_directory / 'symlinks_complete.json').exists()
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
                "sequencing_run_id": run_id,
                "fastq_directory_path": run_fastq_directory,
            })
            yield Run(
                sequencing_run_id=run_id,
                fastq_directory=run_fastq_directory,
                instrument_type=instrument_type,
            )
        else:
            logging.debug({
                "event_type": "directory_skipped",
                "fastq_directory": run_fastq_directory,
                "conditions_checked": conditions_checked,
            })
            yield None


def scan(config: Config) -> Iterator[Optional[Run]]:
    """
    Find all sequencing runs that are ready to be analyzed.

    :param config: Application config.
    :type config: Config
    :return: A sequencing run to analyze, or None
    :rtype: Iterator[Optional[Run]]
    """
    logging.info({"event_type": "scan_start"})
    for symlinks_dir in find_fastq_dirs(config):    
        yield symlinks_dir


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


def analyze_run(config: Config, run: Run, stop: threading.Event) -> None:
    """
    Initiate an analysis on one directory of fastq files. We assume that the directory of fastq files is named using
    a sequencing run ID.

    Runs each pipeline that is defined in the config, with parameters configured for the run to be analyzed. Skips any
    analyses that have already been completed, or have failed. If an analysis was interrupted, it's started again.

    Some pipelines may specify that they depend on the outputs of another through their 'dependencies' config.
    For those pipelines, we confirm that all of the upstream analyses that we depend on are complete, or
    the analysis will be skipped.

    :param config: Application config.
    :type config: Config
    :param run: The sequencing run to be analyzed.
    :type run: Run
    :param stop: Event that is set when a shutdown has been requested.
    :type stop: threading.Event
    :return: None
    :rtype: NoneType
    """
    sequencing_run_id = run.sequencing_run_id
    any_pipeline_completed = False

    for pipeline_config in config.pipelines:
        if stop.is_set():
            return

        pipeline_name = pipeline_config.name
        # The parameters are modified while preparing and running the pipeline.
        pipeline = pre_analysis.prepare_analysis(config, copy.deepcopy(pipeline_config), run)
        if not pipeline:
            logging.error({"event_type": "prepare_analysis_failed", "sequencing_run_id": sequencing_run_id, "pipeline_name": pipeline_name})
            return
        logging.debug({"event_type": "prepare_analysis_complete", "sequencing_run_id": sequencing_run_id, "pipeline_name": pipeline_name})

        outdir = pipeline.parameters['outdir']
        analysis_status = analysis.get_analysis_status(outdir)
        if analysis_status == 'complete':
            logging.debug({"event_type": "analysis_already_complete", "sequencing_run_id": sequencing_run_id, "pipeline_name": pipeline_name})
            continue
        if analysis_status == 'interrupted':
            analysis.clean_up_interrupted_analysis(outdir)
            analysis_status = 'not_started'

        conditions_checked = {
            'pipeline_dependencies_met': pre_analysis.check_analysis_dependencies_complete(config, pipeline, run),
            'analysis_not_already_started': analysis_status == 'not_started',
        }
        if not all(conditions_checked.values()):
            logging.warning({
                "event_type": "analysis_skipped",
                "pipeline_name": pipeline_name,
                "pipeline_version": pipeline.version,
                "pipeline_dependencies": [dependency.pipeline_name for dependency in pipeline.dependencies],
                "sequencing_run_id": sequencing_run_id,
                "conditions_checked": conditions_checked,
                "analysis_status": analysis_status,
                "analysis_output_dir": outdir,
            })
            continue

        if analysis.run_pipeline(config, pipeline, run, stop) == 'complete':
            any_pipeline_completed = True
            post_analysis.post_analysis(config, pipeline, run)

    if any_pipeline_completed and config.notification.get('send_notification_emails', False):
        run_analysis_outdir = config.analysis_output_dir / sequencing_run_id
        try:
            send_notification_email(run_analysis_outdir, config.notification)
        except Exception:
            # The analysis itself is fine, so carry on.
            logging.exception({"event_type": "send_notification_email_failed", "sequencing_run_id": sequencing_run_id})
