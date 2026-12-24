import dataclasses
import logging
import shutil

from auto_analysis.model import Config, Pipeline, Run


def post_analysis_pipeline_1(config: Config, pipeline: Pipeline, run: Run) -> None:
    """
    Perform post-analysis tasks for the first pipeline.

    :param config: Application config.
    :type config: Config
    :param pipeline: The pipeline
    :type pipeline: Pipeline
    :param run: The sequencing run
    :type run: Run
    :return: None
    :rtype: None
    """
    logging.info({
        "event_type": "post_analysis_started",
        "sequencing_run_id": run.sequencing_run_id,
        "pipeline": dataclasses.asdict(pipeline),
        "run": dataclasses.asdict(run),
    })
    sequencing_run_id = run.sequencing_run_id
    analysis_pipeline_output_dir = pipeline.parameters['outdir']
    logging.debug({
        "event_type": "analysis_pipeline_output_dir",
        "sequencing_run_id": sequencing_run_id,
        "analysis_pipeline_output_dir": analysis_pipeline_output_dir
    })

    #
    # ...do whatever you need to do after this pipeline completes

    return None


def post_analysis_pipeline_2(config: Config, pipeline: Pipeline, run: Run) -> None:
    """
    Perform post-analysis tasks for the second pipeline.

    :param config: Application config.
    :type config: Config
    :param pipeline: The pipeline
    :type pipeline: Pipeline
    :param run: The sequencing run
    :type run: Run
    :return: None
    :rtype: None
    """
    logging.info({
        "event_type": "post_analysis_started",
        "sequencing_run_id": run.sequencing_run_id,
        "pipeline": dataclasses.asdict(pipeline),
        "run": dataclasses.asdict(run),
    })
    sequencing_run_id = run.sequencing_run_id
    analysis_pipeline_output_dir = pipeline.parameters['outdir']
    logging.debug({
        "event_type": "analysis_pipeline_output_dir",
        "sequencing_run_id": sequencing_run_id,
        "analysis_pipeline_output_dir": analysis_pipeline_output_dir
    })
    
    return None


def post_analysis(config: Config, pipeline: Pipeline, run: Run) -> None:
    """
    Perform post-analysis tasks for a pipeline that has completed successfully.

    :param config: Application config.
    :type config: Config
    :param pipeline: The pipeline
    :type pipeline: Pipeline
    :param run: The sequencing run
    :type run: Run
    :return: None
    """
    pipeline_name = pipeline.name
    delete_pipeline_work_dir = pipeline.delete_work_dir
    sequencing_run_id = run.sequencing_run_id
    work_dir = pipeline.parameters['work_dir']

    if delete_pipeline_work_dir:
        try:
            shutil.rmtree(work_dir)
            logging.info({
                "event_type": "analysis_work_dir_deleted",
                "sequencing_run_id": sequencing_run_id,
                "analysis_work_dir_path": work_dir
            })
        except OSError as e:
            logging.error({
                "event_type": "delete_analysis_work_dir_failed",
                "sequencing_run_id": sequencing_run_id,
                "analysis_work_dir_path": work_dir,
                "error": str(e)
            })
    else:
        logging.info({
            "event_type": "skipped_deletion_of_analysis_work_dir",
            "sequencing_run_id": sequencing_run_id,
            "analysis_work_dir_path": work_dir
        })

    if pipeline_name == 'BCCDC-PHL/pipeline-1':
        return post_analysis_pipeline_1(config, pipeline, run)
    elif pipeline_name == 'BCCDC-PHL/pipeline-2':
        return post_analysis_pipeline_2(config, pipeline, run)
    else:
        logging.warning({
            "event_type": "post_analysis_not_implemented",
            "sequencing_run_id": sequencing_run_id,
            "pipeline_name": pipeline_name
        })
        return None
