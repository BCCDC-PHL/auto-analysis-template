import datetime
import logging

from typing import Optional

from auto_analysis.model import Analysis, Config, Pipeline, SequencingRun


def check_analysis_dependencies_complete(config: Config, analysis: Analysis) -> bool:
    """
    Check that all of the pipelines that an analysis depends on have completed for the same sequencing run.
    If so (or if it has no dependencies), return True. Return False otherwise.

    Completion is determined by the presence of an `analysis_complete.json` file in the pipeline's output directory.

    :param config: Application config.
    :type config: Config
    :param analysis: The analysis
    :type analysis: Analysis
    :return: Whether or not all of the analysis's dependencies have completed.
    :rtype: bool
    """
    dependencies = analysis.pipeline.dependencies
    if not dependencies:
        return True

    sequencing_run_id = analysis.sequencing_run.sequencing_run_id
    dependency_infos = []
    for dependency in dependencies:
        analysis_complete_path = config.analysis_output_dir / sequencing_run_id / dependency.output_dirname / 'analysis_complete.json'
        dependency_infos.append({
            'pipeline_name': dependency.pipeline_name,
            'pipeline_version': dependency.pipeline_version,
            'analysis_complete_path': analysis_complete_path,
            'analysis_complete': analysis_complete_path.exists(),
        })
    all_dependencies_complete = all(info['analysis_complete'] for info in dependency_infos)
    logging.info({
        "event_type": "checked_analysis_dependencies",
        "sequencing_run_id": sequencing_run_id,
        "pipeline_name": analysis.pipeline.name,
        "all_analysis_dependencies_complete": all_dependencies_complete,
        "analysis_dependencies": dependency_infos,
    })

    return all_dependencies_complete


def pre_analysis_pipeline_1(config: Config, analysis: Analysis) -> None:
    """
    Set the parameters for an analysis with the first pipeline.

    :param config: Application config.
    :type config: Config
    :param analysis: The analysis
    :type analysis: Analysis
    :return: None
    :rtype: None
    """
    analysis.parameters['fastq_input'] = analysis.sequencing_run.fastq_directory
    analysis.parameters['prefix'] = analysis.sequencing_run.sequencing_run_id


def pre_analysis_pipeline_2(config: Config, analysis: Analysis) -> None:
    """
    Set the parameters for an analysis with the second pipeline.

    :param config: Application config.
    :type config: Config
    :param analysis: The analysis
    :type analysis: Analysis
    :return: None
    :rtype: None
    """
    analysis.parameters['fastq_input'] = analysis.sequencing_run.fastq_directory
    analysis.parameters['prefix'] = analysis.sequencing_run.sequencing_run_id


def prepare_analysis(config: Config, sequencing_run: SequencingRun, pipeline: Pipeline) -> Optional[Analysis]:
    """
    Prepare to analyze a sequencing run with a pipeline.

    :param config: Application config.
    :type config: Config
    :param sequencing_run: The sequencing run
    :type sequencing_run: SequencingRun
    :param pipeline: The pipeline
    :type pipeline: Pipeline
    :return: The analysis, or None if the pipeline isn't supported.
    :rtype: Optional[Analysis]
    """
    sequencing_run_id = sequencing_run.sequencing_run_id
    timestamp = datetime.datetime.now().strftime('%Y%m%d%H%M%S%f')
    outdir = config.analysis_output_dir / sequencing_run_id / pipeline.output_dirname

    analysis = Analysis(
        sequencing_run=sequencing_run,
        pipeline=pipeline,
        outdir=outdir,
        work_dir=config.analysis_work_dir / f"work-{sequencing_run_id}_{pipeline.short_name}_{timestamp}",
        parameters={**pipeline.parameters, 'outdir': outdir},
    )

    if pipeline.name == 'BCCDC-PHL/pipeline-1':
        pre_analysis_pipeline_1(config, analysis)
    elif pipeline.name == 'BCCDC-PHL/pipeline-2':
        pre_analysis_pipeline_2(config, analysis)
    else:
        logging.error({
            "event_type": "pipeline_not_supported",
            "pipeline_name": pipeline.name,
            "sequencing_run_id": sequencing_run_id
        })
        return None

    return analysis
