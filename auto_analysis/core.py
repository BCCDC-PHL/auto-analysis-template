import copy
import glob
import logging
import os
import re
import threading

from typing import Iterator, Optional

import auto_analysis.pre_analysis as pre_analysis
import auto_analysis.analysis as analysis
import auto_analysis.post_analysis as post_analysis

from auto_analysis.notification import send_notification_email


def find_fastq_dirs(config, check_symlinks_complete=True):
    """
    Find all directories in the fastq_by_run_dir that match the expected format for a sequencing run directory.

    :param config: Application config.
    :type config: dict[str, object]
    :param check_symlinks_complete: Whether or not to check for the presence of a `symlinks_complete.json` file in each run directory.
    :type check_symlinks_complete: bool
    :return: A run directory to analyze, or None
    :rtype: Iterator[Optional[dict[str, object]]]
    """
    miseq_run_id_regex = "\\d{6}_M\\d{5}_\\d+_\\d{9}-[A-Z0-9]{5}"
    nextseq_run_id_regex = "\\d{6}_VH\\d{5}_\\d+_[A-Z0-9]{9}"
    gridion_run_id_regex = "\\d{8}_\\d{4}_X[1-5]_[A-Z0-9]+_[a-z0-9]{8}"
    promethion_run_id_regex = "\\d{8}_\\d{4}_P\\dS_\\d+-\\d_[A-Z0-9]+_[a-z0-9]{8}"

    fastq_by_run_dir = config['fastq_by_run_dir']
    subdirs = os.scandir(fastq_by_run_dir)
    if 'analyze_runs_in_reverse_order' in config and config['analyze_runs_in_reverse_order']:
        subdirs = sorted(subdirs, key=lambda x: os.path.basename(x.path), reverse=True)
    for subdir in subdirs:
        run_id = subdir.name
        run_fastq_directory = os.path.abspath(subdir.path)

        matches_miseq_regex = re.match(miseq_run_id_regex, run_id)
        matches_nextseq_regex = re.match(nextseq_run_id_regex, run_id)
        matches_gridion_regex = re.match(gridion_run_id_regex, run_id)
        matches_promethion_regex = re.match(promethion_run_id_regex, run_id)

        matches_sequencing_run_id_format = any([
            matches_miseq_regex,
            matches_nextseq_regex,
            matches_gridion_regex,
            matches_promethion_regex
        ])

        if check_symlinks_complete:
            ready_to_analyze = os.path.exists(os.path.join(subdir.path, "symlinks_complete.json"))
        else:
            ready_to_analyze = True
            
        conditions_checked = {
            "is_directory": subdir.is_dir(),
            "matches_sequencing_run_id_format": matches_sequencing_run_id_format,
            "ready_to_analyze": ready_to_analyze,
        }
        conditions_met = list(conditions_checked.values())
        
        analysis_parameters = {}
        if all(conditions_met):

            logging.info({
                "event_type": "fastq_directory_found",
                "sequencing_run_id": run_id,
                "fastq_directory_path": os.path.abspath(subdir.path),
            })
            run = {
                "sequencing_run_id": run_id,
                "fastq_directory": run_fastq_directory,
                "analysis_parameters": analysis_parameters
            }
            if matches_miseq_regex:
                run["instrument_type"] = "illumina"
            elif matches_nextseq_regex:
                run["instrument_type"] = "illumina"
            elif matches_gridion_regex:
                run["instrument_type"] = "nanopore"
            elif matches_promethion_regex:
                run["instrument_type"] = "nanopore"
            yield run
        else:
            logging.debug({
                "event_type": "directory_skipped",
                "fastq_directory": run_fastq_directory,
                "conditions_checked": conditions_checked,
            })
            yield None
    

def scan(config: dict[str, object]) -> Iterator[Optional[dict[str, object]]]:
    """
    Scanning involves looking for all existing runs and storing them to the database,
    then looking for all existing symlinks and storing them to the database.
    At the end of a scan, we should be able to determine which (if any) symlinks need to be created.

    :param config: Application config.
    :type config: dict[str, object]
    :return: A run directory to analyze, or None
    :rtype: Iterator[Optional[dict[str, object]]]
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


def analyze_run(config: dict[str, object], run: dict[str, object], stop: threading.Event) -> None:
    """
    Initiate an analysis on one directory of fastq files. We assume that the directory of fastq files is named using
    a sequencing run ID.

    Runs each pipeline that is defined in the config, with parameters configured for the run to be analyzed. Skips any
    analyses that have already been completed, or have failed. If an analysis was interrupted, it's started again.

    Some pipelines may specify that they depend on the outputs of another through their 'dependencies' config.
    For those pipelines, we confirm that all of the upstream analyses that we depend on are complete, or
    the analysis will be skipped.

    :param config: Application config.
    :type config: dict[str, object]
    :param run: Dictionary describing the run to be analyzed.
                Keys: ['sequencing_run_id', 'fastq_directory', 'instrument_type', 'analysis_parameters']
    :type run: dict[str, object]
    :param stop: Event that is set when a shutdown has been requested.
    :type stop: threading.Event
    :return: None
    :rtype: NoneType
    """
    sequencing_run_id = run['sequencing_run_id']
    any_pipeline_completed = False

    for pipeline_config in config['pipelines']:
        if stop.is_set():
            return

        pipeline_name = pipeline_config['name']
        # The parameters are modified while preparing and running the pipeline.
        pipeline = pre_analysis.prepare_analysis(config, copy.deepcopy(pipeline_config), run)
        if not pipeline:
            logging.error({"event_type": "prepare_analysis_failed", "sequencing_run_id": sequencing_run_id, "pipeline_name": pipeline_name})
            return
        logging.debug({"event_type": "prepare_analysis_complete", "sequencing_run_id": sequencing_run_id, "pipeline_name": pipeline_name})

        outdir = pipeline['parameters']['outdir']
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
                "pipeline_version": pipeline['version'],
                "pipeline_dependencies": pipeline.get('dependencies'),
                "sequencing_run_id": sequencing_run_id,
                "conditions_checked": conditions_checked,
                "analysis_status": analysis_status,
                "analysis_output_dir": outdir,
            })
            continue

        if analysis.run_pipeline(config, pipeline, run, stop) == 'complete':
            any_pipeline_completed = True
            post_analysis.post_analysis(config, pipeline, run)

    notification_config = config.get('notification', {})
    if any_pipeline_completed and notification_config.get('send_notification_emails', False):
        run_analysis_outdir = os.path.join(config['analysis_output_dir'], sequencing_run_id)
        try:
            send_notification_email(run_analysis_outdir, notification_config)
        except Exception:
            # The analysis itself is fine, so carry on.
            logging.exception({"event_type": "send_notification_email_failed", "sequencing_run_id": sequencing_run_id})
