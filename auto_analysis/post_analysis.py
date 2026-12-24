import csv
import datetime
import glob
import logging
import os
import shutil

from . import parsers


def post_analysis_pipeline_1(config, pipeline, run):
    """
    Perform post-analysis tasks for the first pipeline.

    :param config: The config dictionary
    :type config: dict
    :param pipeline: The pipeline dictionary
    :type pipeline: dict
    :param run: The run dictionary
    :type run: dict
    :return: None
    :rtype: None
    """
    logging.info({
        "event_type": "post_analysis_started",
        "sequencing_run_id": run['sequencing_run_id'],
        "pipeline": pipeline,
        "run": run,
    })
    sequencing_run_id = run['sequencing_run_id']
    analysis_run_output_dir = os.path.join(config['analysis_output_dir'], sequencing_run_id)
    pipeline_short_name = pipeline['name'].split('/')[1]
    pipeline_minor_version = ''.join(pipeline['version'].rsplit('.', 1)[0])
    analysis_pipeline_output_dir = pipeline.get('parameters', {}).get('outdir', None)
    logging.debug({
        "event_type": "analysis_pipeline_output_dir",
        "sequencing_run_id": sequencing_run_id,
        "analysis_pipeline_output_dir": analysis_pipeline_output_dir
    })

    #
    # ...do whatever you need to do after this pipeline completes

    return None


def post_analysis_pipeline_2(config, pipeline, run):
    """
    Perform post-analysis tasks for the basic-nanopore-qc pipeline.

    :param config: The config dictionary
    :type config: dict
    :param pipeline: The pipeline dictionary
    :type pipeline: dict
    :param run: The run dictionary
    :type run: dict
    :return: None
    :rtype: None
    """
    logging.info({
        "event_type": "post_analysis_started",
        "sequencing_run_id": run['sequencing_run_id'],
        "pipeline": pipeline,
        "run": run,
    })
    sequencing_run_id = run['sequencing_run_id']
    analysis_run_output_dir = os.path.join(config['analysis_output_dir'], sequencing_run_id)

    pipeline_short_name = pipeline['name'].split('/')[1]
    pipeline_minor_version = ''.join(pipeline['version'].rsplit('.', 1)[0])
    analysis_pipeline_output_dir = pipeline.get('parameters', {}).get('outdir', None)
    logging.debug({
        "event_type": "analysis_pipeline_output_dir",
        "sequencing_run_id": sequencing_run_id,
        "analysis_pipeline_output_dir": analysis_pipeline_output_dir
    })
    
    return None


def post_analysis(config, pipeline, run):
    """
    Perform post-analysis tasks for a pipeline that has completed successfully.

    :param config: The config dictionary
    :type config: dict
    :param pipeline: The pipeline dictionary
    :type pipeline: dict
    :param run: The run dictionary
    :type run: dict
    :return: None
    """
    pipeline_name = pipeline['name']
    delete_pipeline_work_dir = pipeline.get('delete_work_dir', True)
    sequencing_run_id = run['sequencing_run_id']
    work_dir = pipeline['parameters']['work_dir']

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
