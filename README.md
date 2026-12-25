# Auto Analysis Template

This repo is intended as a starter template that can be used to create new nextflow-based analysis automation tools. It follows the 
conventions used by our [auto-ncov](https://github.com/BCCDC-PHL/auto-ncov), [auto-cpo](https://github.com/BCCDC-PHL/auto-cpo) 
and [auto-flu](https://github.com/BCCDC-PHL/auto-flu) tools, and several others.

# Usage

1. "Import" into a separate GitHub repo
Start by "Importing" this repo on GitHub into a separate repo with a uniqe name (BCCDC-PHL/auto-<YOUR_PROJECT>).
Using the "Import" function as opposed to "forking" the repo allows the new repo to diverge freely from this codebase
without any ongoing connection between them.

2. "Clone" the repo onto your development system
Run:

```
git clone git@github.com:BCCDC-PHL/auto-<YOUR_PROJECT>.git
cd auto-<YOUR_PROJECT>
```

3. Rename the entry point script

Edit the `setup.py` file:

```python
entry_points={
    "console_scripts": [
        "auto-analysis = auto_analysis.__main__:main",
    ]
},
```


```python
entry_points={
    "console_scripts": [
        "auto-<YOUR_PROJECT> = auto_analysis.__main__:main",
    ]
},
```

**Optional**: You may want to rename the `auto_analysis` module itself. If you do that, then you'll need to edit any imports or
references in the codebase to match the change, including `packages` and `package_data` in `setup.py`.

4. Create and activate a conda environment

Create a conda environment that can be used for development of your tool. You should only need python (3.12 or later) & pip to get started.

```
conda create -n auto-<YOUR_PROJECT> "python>=3.12" pip
```

Activate the conda env:

```
conda activate auto-<YOUR_PROJECT>
```

5. Install this codebase in 'editable' mode.

Run:

```
pip install -e .
```

Now any changes made to the codebase will automatically be reflected in the program when it is run.

6. Prepare a `dev-config.json` file

Copy the `config_template.json` file to create a `dev-config.json`

```
cp config_template.json dev-config.json
```

Edit the `dev-config.json` file to point to the input & output locations you'd like to use while developing your tool.

If you'd like to take advantage of the analysis notification system then you'll also need a valid notification config file.
A `notification_config_template.json` file has been provided. Fill it out and reference it from your `dev-config.json`.

7. Run the auto-analysis tool

```
auto-<YOUR_PROJECT> --config dev-config.json
```

Add `--once` to run a single scan and then exit, which is convenient during development.

You should see [JSON Lines-formatted](https://jsonlines.org/) logging output similar to:

```
{"timestamp": "2025-06-02T16:05:20.315", "level": "INFO", "module": "__main__", "function_name": "main", "line_num": 163, "message": {"event_type": "config_loaded", "config_file": "/path/to/dev-config.json"}}
{"timestamp": "2025-06-02T16:05:20.315", "level": "INFO", "module": "core", "function_name": "scan", "line_num": 114, "message": {"event_type": "scan_start"}}
{"timestamp": "2025-06-02T16:05:20.318", "level": "INFO", "module": "__main__", "function_name": "run_scan", "line_num": 145, "message": {"event_type": "scan_complete", "scan_duration_seconds": 0.003}}
```

The formatting of these log messages is important for compatibility with our [Genomics Services Monitor](https://github.com/BCCDC-PHL/genomics-services-monitor). When adding logging to your project, please ensure that:

1. Each line is a valid JSON-formatted object
2. It includes the keys: `timestamp`, `level`, `module`, `function_name`, `line_num`, `message`
3. The value for the `message` key is a valid JSON-formatted object.

This is taken care of by the `JsonLinesFormatter` in `auto_analysis/jsonl_logging.py`. Pass a dict with an `event_type` key as the log message (don't call `json.dumps` yourself).
Use `logging.exception({...})` inside an `except` block to include the traceback under a top-level `exception` key, alongside `message`.

## Log files

By default, logs are written to stderr. Use `--log-file` to append them to a file instead, which is rotated at midnight.
Rotated logs are named with the date they cover (eg. `auto-analysis.log.jsonl.2026-10-05`). The last 90 are kept, which can be changed with `--log-retention-days`.

## Analysis status

One of these files in a pipeline's output directory records its status:

| File | Meaning | What happens next |
|---|---|---|
| `analysis_in_progress.json` | The pipeline is running | If the service is killed while it's running (eg. by a power failure), the output and work directories are deleted at the next scan, and the analysis is started again |
| `analysis_complete.json` | It completed | The work directory is deleted, unless `delete_work_dir` is `false` for the pipeline |
| `analysis_failed.json` | It failed. The file includes the exit status, the work directory and the end of nextflow's output | Both directories are kept for debugging. **Delete the output directory to try again** |

An output directory with none of these files is left alone, and the analysis is skipped.
Only run one instance of the service for each `analysis_output_dir`.

## Errors

If a sequencing run can't be analyzed for some other reason (eg. nextflow can't be started), it's logged as `analyze_sequencing_run_failed`, and tried again at the next scan.
If a whole scan fails (eg. the fastq directory is unavailable), it's logged as `scan_failed`, and tried again after `scan_interval_seconds`.
If the config is invalid at startup, the service logs `load_config_failed` and exits with status 1. If it becomes invalid later, the last valid config is used.

Notification emails are sent when at least one pipeline has completed for a sequencing run, if `send_notification_emails` is `true` in the config.

## Shutdown

On `SIGINT` (Ctrl-C) or `SIGTERM`, a running pipeline is stopped, and its output and work directories are deleted so that the analysis is started again after a restart.
Nextflow is given 2 minutes to cancel its jobs. A second signal kills it immediately.

## Running as a service

[`systemd/auto-analysis.service`](systemd/auto-analysis.service) runs the tool as a systemd user service, using the [`systemd/start-auto-analysis`](systemd/start-auto-analysis) script to activate
the conda environment, so that `nextflow` and `conda` are available. Rename both files, and the names and paths in them, to match your project. Then install and start the service:

```
mkdir -p ~/bin ~/.config/systemd/user
cp systemd/start-auto-<YOUR_PROJECT> ~/bin/
cp systemd/auto-<YOUR_PROJECT>.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable auto-<YOUR_PROJECT>
systemctl --user restart auto-<YOUR_PROJECT>
```

For the service to run while the user isn't logged in, lingering must be enabled for the user (`loginctl enable-linger`).

If the service exits with an error, it's restarted after a minute. If it's started 5 times within an hour, systemd gives up, and it stays in the `failed` state.
Once you've fixed the problem, start it again:

```
systemctl --user reset-failed auto-<YOUR_PROJECT>
systemctl --user start auto-<YOUR_PROJECT>
```

Starting or restarting the service yourself counts towards the limit too. If systemd refuses to start it, use `reset-failed`.

8. Edit the codebase to suit the needs of your project.

The code distinguishes between these entities, which are defined in `model.py`:

| Entity | Meaning |
|---|---|
| `SequencingRun` | The output of a sequencer, with an ID, a directory of fastq files and an instrument type |
| `Pipeline` | A nextflow pipeline that sequencing runs are analyzed with, as defined in the config |
| `Analysis` | One pipeline, applied to one sequencing run. It has its own parameters, output directory and work directory |

A sequencing run has several analyses if there are several pipelines in the config. To avoid confusion, use "sequencing run" and "analysis" in
your code, rather than "run" on its own. If your tool can analyze a sequencing run in several ways (eg. short-read or hybrid assembly), add a field for that to `Analysis`.

The places you're most likely to need to change are:

| What | Where |
|---|---|
| Config settings | `Config` in `model.py`. Fields without a default are required, and keys with no field are ignored |
| Which sequencing runs are recognized | `InstrumentType` in `model.py`, and `SEQUENCING_RUN_ID_REGEX_BY_INSTRUMENT_TYPE` in `instrument.py` |
| When a sequencing run is ready to analyze | `find_sequencing_runs` in `core.py` |
| Parameters for each pipeline | `pre_analysis.py` |
| What to do after each pipeline completes | `post_analysis.py` |
| Notification emails | `_collect_email_data` in `notification.py`, and `templates/` |

Use `sequencing_run.instrument_type` or `sequencing_run.platform` for anything that depends on how it was sequenced.

9. Run the tests

```
python -m unittest
```
