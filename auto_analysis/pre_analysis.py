import datetime
import logging

from typing import Optional

from auto_analysis.model import Config, Pipeline, Run


def check_analysis_dependencies_complete(config: Config, pipeline: Pipeline, run: Run) -> bool:
    """
    Check that all of the pipeline's dependencies have completed. If so (or if it has none), return True. Return False otherwise.

    Pipeline completion is determined by the presence of an `analysis_complete.json` file in the analysis output directory.

    :param config: Application config.
    :type config: Config
    :param pipeline: The pipeline
    :type pipeline: Pipeline
    :param run: The sequencing run
    :type run: Run
    :return: Whether or not all of the pipeline's dependencies have completed.
    :rtype: bool
    """
    if not pipeline.dependencies:
        return True

    dependency_infos = []
    for dependency in pipeline.dependencies:
        analysis_complete_path = config.analysis_output_dir / run.sequencing_run_id / dependency.output_dirname / 'analysis_complete.json'
        dependency_infos.append({
            'pipeline_name': dependency.pipeline_name,
            'pipeline_version': dependency.pipeline_version,
            'analysis_complete_path': analysis_complete_path,
            'analysis_complete': analysis_complete_path.exists(),
        })
    all_dependencies_complete = all(info['analysis_complete'] for info in dependency_infos)
    logging.info({"event_type": "checked_analysis_dependencies", "all_analysis_dependencies_complete": all_dependencies_complete, "analysis_dependencies": dependency_infos})

    return all_dependencies_complete


def pre_analysis_pipeline_1(config: Config, pipeline: Pipeline, run: Run) -> Pipeline:
    """
    Prepare the first analysis pipeline for execution.

    :param config: Application config.
    :type config: Config
    :param pipeline: The pipeline
    :type pipeline: Pipeline
    :param run: The sequencing run
    :type run: Run
    :return: The prepared pipeline
    :rtype: Pipeline
    """
    pipeline.parameters['fastq_input'] = run.fastq_directory
    pipeline.parameters['prefix'] = run.sequencing_run_id

    return pipeline


def pre_analysis_pipeline_2(config: Config, pipeline: Pipeline, run: Run) -> Pipeline:
    """
    Prepare the second analysis pipeline for execution.

    :param config: Application config.
    :type config: Config
    :param pipeline: The pipeline
    :type pipeline: Pipeline
    :param run: The sequencing run
    :type run: Run
    :return: The prepared pipeline
    :rtype: Pipeline
    """
    pipeline.parameters['fastq_input'] = run.fastq_directory
    pipeline.parameters['prefix'] = run.sequencing_run_id

    return pipeline


def prepare_analysis(config: Config, pipeline: Pipeline, run: Run) -> Optional[Pipeline]:
    """
    Prepare the pipeline for execution, by adding the parameters that depend on the run.

    :param config: Application config.
    :type config: Config
    :param pipeline: The pipeline. Its parameters are modified in place.
    :type pipeline: Pipeline
    :param run: The sequencing run
    :type run: Run
    :return: The prepared pipeline, or None if the pipeline isn't supported.
    :rtype: Optional[Pipeline]
    """
    analysis_timestamp = datetime.datetime.now().strftime('%Y%m%d%H%M%S%f')
    outdir = config.analysis_output_dir / run.sequencing_run_id / pipeline.output_dirname
    file_prefix = f"{run.sequencing_run_id}_{pipeline.short_name}"

    pipeline.parameters['work_dir'] = config.analysis_work_dir / f"work-{file_prefix}_{analysis_timestamp}"
    pipeline.parameters['outdir'] = outdir
    pipeline.parameters['report_path'] = outdir / f"{file_prefix}_report.html"
    pipeline.parameters['trace_path'] = outdir / f"{file_prefix}_trace.tsv"
    pipeline.parameters['timeline_path'] = outdir / f"{file_prefix}_timeline.html"
    pipeline.parameters['log_path'] = outdir / f"{file_prefix}_nextflow.log"

    if pipeline.name == 'BCCDC-PHL/pipeline-1':
        return pre_analysis_pipeline_1(config, pipeline, run)
    elif pipeline.name == 'BCCDC-PHL/pipeline-2':
        return pre_analysis_pipeline_2(config, pipeline, run)
    else:
        logging.error({
            "event_type": "pipeline_not_supported",
            "pipeline_name": pipeline.name,
            "sequencing_run_id": run.sequencing_run_id
        })
        return None
