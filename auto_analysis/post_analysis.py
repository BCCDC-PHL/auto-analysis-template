import dataclasses
import logging
import shutil

from auto_analysis.model import Analysis, Config


def post_analysis_pipeline_1(config: Config, analysis: Analysis) -> None:
    """
    Perform post-analysis tasks for the first pipeline.

    :param config: Application config.
    :type config: Config
    :param analysis: The analysis
    :type analysis: Analysis
    :return: None
    :rtype: None
    """
    logging.info({
        "event_type": "post_analysis_started",
        "sequencing_run_id": analysis.sequencing_run.sequencing_run_id,
        "analysis": dataclasses.asdict(analysis),
    })

    #
    # ...do whatever you need to do after this pipeline completes. Its outputs are in `analysis.outdir`.


def post_analysis_pipeline_2(config: Config, analysis: Analysis) -> None:
    """
    Perform post-analysis tasks for the second pipeline.

    :param config: Application config.
    :type config: Config
    :param analysis: The analysis
    :type analysis: Analysis
    :return: None
    :rtype: None
    """
    logging.info({
        "event_type": "post_analysis_started",
        "sequencing_run_id": analysis.sequencing_run.sequencing_run_id,
        "analysis": dataclasses.asdict(analysis),
    })


def post_analysis(config: Config, analysis: Analysis) -> None:
    """
    Perform post-analysis tasks for an analysis that has completed successfully.

    :param config: Application config.
    :type config: Config
    :param analysis: The analysis
    :type analysis: Analysis
    :return: None
    :rtype: None
    """
    sequencing_run_id = analysis.sequencing_run.sequencing_run_id

    if analysis.pipeline.delete_work_dir:
        try:
            shutil.rmtree(analysis.work_dir)
            logging.info({
                "event_type": "analysis_work_dir_deleted",
                "sequencing_run_id": sequencing_run_id,
                "analysis_work_dir_path": analysis.work_dir
            })
        except OSError as e:
            logging.error({
                "event_type": "delete_analysis_work_dir_failed",
                "sequencing_run_id": sequencing_run_id,
                "analysis_work_dir_path": analysis.work_dir,
                "error": str(e)
            })
    else:
        logging.info({
            "event_type": "skipped_deletion_of_analysis_work_dir",
            "sequencing_run_id": sequencing_run_id,
            "analysis_work_dir_path": analysis.work_dir
        })

    if analysis.pipeline.name == 'BCCDC-PHL/pipeline-1':
        post_analysis_pipeline_1(config, analysis)
    elif analysis.pipeline.name == 'BCCDC-PHL/pipeline-2':
        post_analysis_pipeline_2(config, analysis)
    else:
        logging.warning({
            "event_type": "post_analysis_not_implemented",
            "sequencing_run_id": sequencing_run_id,
            "pipeline_name": analysis.pipeline.name
        })
