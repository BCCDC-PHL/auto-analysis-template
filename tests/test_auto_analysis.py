import json
import logging
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from pathlib import Path
from unittest import mock

import auto_analysis.__main__ as main
import auto_analysis.analysis as analysis
import auto_analysis.config
import auto_analysis.core as core
import auto_analysis.fastq as fastq

from auto_analysis.instrument import determine_instrument_type
from auto_analysis.model import Analysis, AnalysisStatus, Config, InstrumentType, SequencingRun
from auto_analysis.pre_analysis import prepare_analysis

RUN_1 = '240101_M00123_0001_000000000-ABCDE'
RUN_2 = '240102_M00123_0002_000000000-ABCDE'

# Records each time it's called, then does whatever the 'nextflow_script' file says.
FAKE_NEXTFLOW = '''#!/bin/bash
echo "$@" >> "$FAKE_NEXTFLOW_DIR/calls.txt"
echo "nextflow output"
source "$FAKE_NEXTFLOW_DIR/nextflow_script"
'''


class AutoAnalysisTestCase(unittest.TestCase):
    """
    Sets up a fake nextflow, and a config with one pipeline, in a temporary directory.
    """
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.config = {
            'fastq_by_run_dir': os.path.join(self.dir, 'fastq'),
            'analysis_output_dir': os.path.join(self.dir, 'output'),
            'analysis_work_dir': os.path.join(self.dir, 'work'),
            'conda_cache_dir': os.path.join(self.dir, 'conda'),
            'pipelines': [self.pipeline('pipeline-1')],
        }
        self.write_config()

        os.makedirs(os.path.join(self.dir, 'bin'))
        nextflow = self.write('bin/nextflow', FAKE_NEXTFLOW)
        os.chmod(nextflow, 0o755)
        self.nextflow('exit 0')

        env = mock.patch.dict(os.environ, {
            'PATH': os.path.join(self.dir, 'bin') + ':/usr/bin:/bin',
            'FAKE_NEXTFLOW_DIR': self.dir,
        })
        env.start()
        self.addCleanup(env.stop)

        poll_interval = mock.patch.object(analysis, 'POLL_INTERVAL_SECONDS', 0.02)
        poll_interval.start()
        self.addCleanup(poll_interval.stop)

        email = mock.patch.object(core, 'send_notification_email')
        self.send_notification_email = email.start()
        self.addCleanup(email.stop)

        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def pipeline(self, name, dependencies=None):
        return {'name': f'BCCDC-PHL/{name}', 'version': 'v0.1.0', 'dependencies': dependencies, 'parameters': {}}

    def write(self, path, text):
        path = os.path.join(self.dir, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write(text)
        return path

    def write_config(self):
        self.config_path = self.write('config.json', json.dumps(self.config))

    def nextflow(self, script):
        self.write('nextflow_script', script)

    def num_calls(self):
        try:
            with open(os.path.join(self.dir, 'calls.txt')) as f:
                return len(f.readlines())
        except FileNotFoundError:
            return 0

    def add_run(self, run_id):
        self.write(f'fastq/{run_id}/symlinks_complete.json', '{}')

    def outdir(self, run_id=RUN_1, pipeline='pipeline-1'):
        return os.path.join(self.config['analysis_output_dir'], run_id, f'{pipeline}-v0.1-output')

    def assert_complete(self, *args, **kwargs):
        self.assertTrue(os.path.exists(os.path.join(self.outdir(*args, **kwargs), 'analysis_complete.json')))

    def work_dirs(self):
        try:
            return os.listdir(self.config['analysis_work_dir'])
        except FileNotFoundError:
            return []

    def scan(self, stop=None):
        main.run_scan(self.config_path, auto_analysis.config.load_config(self.config_path), stop or threading.Event())

    def read_status_file(self, filename, **kwargs):
        with open(os.path.join(self.outdir(**kwargs), filename)) as f:
            return json.load(f)


class TestAnalyzeSequencingRun(AutoAnalysisTestCase):
    def test_successful_pipeline(self):
        self.add_run(RUN_1)
        self.scan()
        self.assertEqual(['analysis_complete.json'], os.listdir(self.outdir()))
        self.assertEqual([], self.work_dirs())
        self.scan()
        self.assertEqual(1, self.num_calls())

    def test_failed_pipeline_is_kept_and_flagged(self):
        self.add_run(RUN_1)
        self.add_run(RUN_2)
        self.nextflow('exit 3')
        self.scan()
        self.assertEqual(2, self.num_calls())
        failed = self.read_status_file('analysis_failed.json')
        self.assertEqual(3, failed['exit_status'])
        self.assertEqual('nextflow output\n', failed['nextflow_output'])
        self.assertTrue(os.path.exists(failed['work_dir']))

        # It's only tried again once the output directory has been deleted.
        self.nextflow('exit 0')
        self.scan()
        self.assertEqual(2, self.num_calls())
        os.remove(os.path.join(self.outdir(), 'analysis_failed.json'))
        os.rmdir(self.outdir())
        self.scan()
        self.assertEqual(3, self.num_calls())
        self.assert_complete()
        # The failed analysis's work directory isn't mistaken for the new one's.
        self.assertTrue(os.path.exists(failed['work_dir']))

    def test_existing_directories_are_not_deleted(self):
        config = Config.from_dict(self.config)
        for existing in ['work', 'out']:
            with self.subTest(existing=existing):
                path = self.write(f'{existing}-dir/keep.txt', '')
                a = Analysis(
                    sequencing_run=SequencingRun(RUN_1, config.fastq_by_run_dir / RUN_1, InstrumentType.miseq),
                    pipeline=config.pipelines[0],
                    outdir=Path(self.dir, 'out-dir' if existing == 'out' else 'new-out'),
                    work_dir=Path(self.dir, 'work-dir' if existing == 'work' else 'new-work'),
                )
                with self.assertRaises(FileExistsError):
                    analysis.run_analysis(config, a, threading.Event())
                self.assertTrue(os.path.exists(path))
        self.assertEqual(0, self.num_calls())

    def test_nextflow_cannot_be_started(self):
        self.add_run(RUN_1)
        nextflow = os.path.join(self.dir, 'bin', 'nextflow')
        os.chmod(nextflow, 0o644)
        self.scan()
        self.assertFalse(os.path.exists(self.outdir()))
        os.chmod(nextflow, 0o755)
        self.scan()
        self.assert_complete()

    def test_dependencies(self):
        dependency = {'pipeline_name': 'BCCDC-PHL/pipeline-1', 'pipeline_version': 'v0.1.0'}
        self.config['pipelines'].append(self.pipeline('pipeline-2', [dependency]))
        self.write_config()
        self.add_run(RUN_1)
        self.nextflow('exit 1')
        self.scan()
        self.assertEqual(1, self.num_calls())
        self.assertFalse(os.path.exists(self.outdir(pipeline='pipeline-2')))

        os.remove(os.path.join(self.outdir(), 'analysis_failed.json'))
        os.rmdir(self.outdir())
        self.nextflow('exit 0')
        self.scan()
        self.assert_complete(pipeline='pipeline-2')

    def test_failure_for_one_sequencing_run_does_not_stop_the_scan(self):
        self.add_run(RUN_1)
        self.add_run(RUN_2)
        analyze_sequencing_run = core.analyze_sequencing_run

        def fail_first(config, sequencing_run, stop):
            if sequencing_run.sequencing_run_id == RUN_1:
                raise ValueError
            analyze_sequencing_run(config, sequencing_run, stop)

        with mock.patch.object(core, 'analyze_sequencing_run', fail_first):
            self.scan()
        self.assert_complete(RUN_2)


class TestNotification(AutoAnalysisTestCase):
    def test_sent_once_when_enabled(self):
        self.config['notification'] = {'send_notification_emails': True}
        self.write_config()
        self.add_run(RUN_1)
        self.send_notification_email.side_effect = ValueError
        self.scan()
        self.scan()
        self.assertEqual(1, self.send_notification_email.call_count)

    def test_not_sent_when_disabled_or_failed(self):
        self.add_run(RUN_1)
        self.scan()
        self.config['notification'] = {'send_notification_emails': True}
        self.write_config()
        self.add_run(RUN_2)
        self.nextflow('exit 1')
        self.scan()
        self.send_notification_email.assert_not_called()


class TestPrepareAnalysis(AutoAnalysisTestCase):
    def test_pipeline_is_not_modified(self):
        self.config['pipelines'][0]['parameters'] = {'min_depth': 10, 'outdir': None}
        config = Config.from_dict(self.config)
        pipeline = config.pipelines[0]
        for sequencing_run_id in [RUN_1, RUN_2]:
            sequencing_run = SequencingRun(sequencing_run_id, config.fastq_by_run_dir / sequencing_run_id, InstrumentType.miseq)
            a = prepare_analysis(config, sequencing_run, pipeline)
            self.assertEqual(AnalysisStatus.not_started, analysis.get_analysis_status(a))
            self.assertEqual({
                'min_depth': 10,
                'outdir': Path(self.outdir(sequencing_run_id)),
                'fastq_input': sequencing_run.fastq_directory,
                'prefix': sequencing_run_id,
            }, a.parameters)
        self.assertEqual({'min_depth': 10, 'outdir': None}, pipeline.parameters)


class TestInterruptedAnalysis(AutoAnalysisTestCase):
    def add_in_progress(self, **kwargs):
        # A process that has exited, so its ID isn't in use.
        process = subprocess.Popen(['true'])
        process.wait()
        work_dir = os.path.dirname(self.write('work/work-1/file', ''))
        in_progress = {'hostname': socket.gethostname(), 'pid': process.pid, 'nextflow_pid': None, 'work_dir': work_dir, **kwargs}
        self.write(os.path.join(self.outdir(), 'analysis_in_progress.json'), json.dumps(in_progress))

    def test_interrupted_analysis_is_started_again(self):
        self.add_run(RUN_1)
        self.add_in_progress()
        self.scan()
        self.assertEqual(['analysis_complete.json'], os.listdir(self.outdir()))
        self.assertEqual([], self.work_dirs())

    def test_analysis_that_may_be_running_is_left_alone(self):
        self.add_run(RUN_1)
        for in_progress in [{'pid': os.getppid()}, {'nextflow_pid': os.getppid()}, {'hostname': 'other'}]:
            with self.subTest(in_progress=in_progress):
                self.add_in_progress(**in_progress)
                self.scan()
                self.assertEqual(0, self.num_calls())
                self.assertEqual(['work-1'], self.work_dirs())

    def test_output_with_unknown_status_is_left_alone(self):
        self.add_run(RUN_1)
        self.write(os.path.join(self.outdir(), 'results.csv'), '')
        self.scan()
        self.assertEqual(0, self.num_calls())
        self.assertEqual(['results.csv'], os.listdir(self.outdir()))


class TestSignalHandlers(unittest.TestCase):
    def run_script(self, script):
        script = 'import logging, os, signal, sys, threading\nfrom auto_analysis.__main__ import install_signal_handlers\n' + script
        result = subprocess.run(
            [sys.executable, '-W', 'ignore', '-c', script],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), timeout=30)
        self.assertEqual(0, result.returncode)

    def test_signal_while_main_thread_is_logging_or_starting_to_wait(self):
        # It holds these locks at those times.
        self.run_script("""
class Handler(logging.Handler):
    def emit(self, record):
        logged_by_main_thread.append(threading.current_thread() is threading.main_thread())

logged_by_main_thread = []
handler = Handler()
logging.basicConfig(level=logging.INFO, handlers=[handler])
stop = install_signal_handlers()
with handler.lock, stop._cond:
    signal.raise_signal(signal.SIGTERM)
sys.exit(0 if stop.wait(10) and logged_by_main_thread == [False] else 1)
""")

    def test_signal_that_does_not_interrupt_waiting(self):
        # As happens if it arrives just before the main thread starts to wait. Blocking the signal in the
        # main thread has the same effect, since another thread receives it.
        self.run_script("""
stop = install_signal_handlers()
threading.Timer(0.2, os.kill, (os.getpid(), signal.SIGTERM)).start()
signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGTERM])
sys.exit(0 if stop.wait(5) else 1)
""")


class TestService(AutoAnalysisTestCase):
    def start(self, *args):
        process = subprocess.Popen(
            [sys.executable, '-m', 'auto_analysis', '--config', self.config_path, *args],
            stderr=subprocess.PIPE, text=True)
        self.addCleanup(process.stderr.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def wait_for_file(self, name):
        for _ in range(500):
            if os.path.exists(os.path.join(self.dir, name)):
                return
            time.sleep(0.02)
        self.fail(f'{name} not found')

    def events(self, process):
        return [json.loads(line)['message']['event_type'] for line in process.stderr]

    def test_pipeline_is_stopped_cleanly_and_redone(self):
        self.add_run(RUN_1)
        self.add_run(RUN_2)
        self.nextflow('trap "touch $FAKE_NEXTFLOW_DIR/stopped; exit 143" TERM; touch $FAKE_NEXTFLOW_DIR/running; while true; do sleep 0.1; done')
        process = self.start()
        self.wait_for_file('running')
        process.send_signal(signal.SIGTERM)
        events = self.events(process)
        self.assertEqual(0, process.wait(timeout=30))
        self.assertIn('analysis_interrupted', events)
        self.assertEqual(['scan_interrupted', 'shutdown_complete'], events[-2:])
        self.assertTrue(os.path.exists(os.path.join(self.dir, 'stopped')))
        self.assertEqual(1, self.num_calls())
        self.assertFalse(os.path.exists(self.outdir(RUN_1)) or os.path.exists(self.outdir(RUN_2)))
        self.assertEqual([], self.work_dirs())

        self.nextflow('exit 0')
        self.scan()
        self.assert_complete(RUN_1)

    def test_second_signal_kills_the_pipeline(self):
        self.add_run(RUN_1)
        self.nextflow('trap "touch $FAKE_NEXTFLOW_DIR/ignored" TERM; echo $$ > $FAKE_NEXTFLOW_DIR/pid; touch $FAKE_NEXTFLOW_DIR/running; while true; do sleep 0.1; done')
        process = self.start()
        self.wait_for_file('running')
        process.send_signal(signal.SIGTERM)
        self.wait_for_file('ignored')
        process.send_signal(signal.SIGTERM)
        self.events(process)
        self.assertEqual(130, process.wait(timeout=30))
        with open(os.path.join(self.dir, 'pid')) as f:
            self.assertFalse(analysis._process_exists(int(f.read())))
        self.assertFalse(os.path.exists(self.outdir()))

    def test_scan_failed(self):
        process = self.start('--once')
        self.assertEqual('scan_failed', self.events(process)[-1])
        self.assertEqual(1, process.wait(timeout=30))

    def test_invalid_config_at_startup(self):
        del self.config['pipelines']
        self.write_config()
        process = self.start()
        self.assertEqual(['load_config_failed'], self.events(process))
        self.assertEqual(1, process.wait(timeout=30))

    def test_log_file(self):
        self.add_run(RUN_1)
        log_file = os.path.join(self.dir, 'logs', 'x.jsonl')
        process = self.start('--once', '--log-file', log_file)
        self.assertEqual([], self.events(process))
        with open(log_file) as f:
            events = [json.loads(line)['message']['event_type'] for line in f]
        self.assertIn('analysis_complete', events)


class TestConfig(AutoAnalysisTestCase):
    def test_config_template(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config_template.json')
        config = auto_analysis.config.load_config(path)
        self.assertEqual('routine-assembly-v0.4-output', config.pipelines[1].output_dirname)
        self.assertEqual('basic-sequence-qc-v0.3-output', config.pipelines[1].dependencies[0].output_dirname)
        self.assertEqual([], config.pipelines[0].dependencies)

    def test_notification_system_config(self):
        self.config['notification'] = {'system_config_file': self.write('n.json', '{"client_id": "x"}')}
        self.write_config()
        self.assertEqual('x', auto_analysis.config.load_config(self.config_path).notification['client_id'])

    def test_invalid_values(self):
        for key, value in [('fastq_by_run_dir', ''), ('pipelines', []), ('pipelines', [self.pipeline('a/b')]),
                           ('scan_interval_seconds', 0), ('scan_interval_seconds', 'nan'), ('scan_interval_seconds', 1e12)]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                Config.from_dict({**self.config, key: value})

    def test_invalid_config_is_ignored_on_reload(self):
        config = auto_analysis.config.load_config(self.config_path)
        self.write('config.json', '{}')
        self.assertIs(config, main.reload_config(self.config_path, config))


class TestInstrument(AutoAnalysisTestCase):
    # In date order
    RUNS = [
        ('240101_M00123_0001_000000000-ABCDE', 'miseq', 'illumina'),
        ('20240201_SH00123_0001_ASC2139476-SC3', 'i100', 'illumina'),
        ('240301_VH00123_1_AAAAAAAAA', 'nextseq', 'illumina'),
        ('20240401_1200_X1_FAX12345_abcdef12', 'gridion', 'nanopore'),
        ('20240501_1200_P2S_00123-1_PAX12345_abcdef12', 'promethion', 'nanopore'),
        ('20240601_1200_P2S_00123-A_PAX12345_abcdef12', 'promethion', 'nanopore'),
    ]

    def test_determine_instrument_type(self):
        for run_id, instrument_type, platform in self.RUNS:
            self.assertEqual(instrument_type, determine_instrument_type(run_id))
            self.assertEqual(platform, determine_instrument_type(run_id).platform)
            self.assertIsNone(determine_instrument_type(run_id + '_old'))

    def test_runs_are_found_in_date_order(self):
        for run_id, _, _ in self.RUNS:
            self.add_run(run_id)
        self.add_run('not-a-run')
        os.makedirs(os.path.join(self.dir, 'fastq', '240601_M00123_0001_000000000-ABCDE'))
        run_ids = [run_id for run_id, _, _ in self.RUNS]
        for reverse in [False, True]:
            config = Config.from_dict({**self.config, 'analyze_runs_in_reverse_order': reverse})
            found = [sequencing_run.sequencing_run_id for sequencing_run in core.scan(config) if sequencing_run is not None]
            self.assertEqual(run_ids[::-1] if reverse else run_ids, found)


class TestFastq(unittest.TestCase):
    def test_estimate_read_length(self):
        for length, expected in [(76, 100), (149, 150), (190, 200), (250, 250)]:
            self.assertEqual(expected, fastq.estimate_read_length([{'seq': 'A' * length}]))


if __name__ == '__main__':
    unittest.main()
