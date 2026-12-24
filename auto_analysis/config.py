import json
import os

from pathlib import Path


REQUIRED_KEYS = [
    'fastq_by_run_dir',
    'analysis_output_dir',
    'analysis_work_dir',
    'conda_cache_dir',
    'pipelines',
]


def load_config(config_path: Path) -> dict[str, object]:
    """
    Load auto-analysis config.

    :param config_path: Path to auto-analysis config file.
    :type config_path: Path
    :return: Parsed auto-analysis config
    :rtype: dict
    :raises ValueError: If the config isn't a valid JSON object, or a required key is missing.
    """
    with open(config_path, 'r') as f:
        config = json.load(f)

    if not isinstance(config, dict):
        raise ValueError("Config must be a JSON object")

    missing_keys = [key for key in REQUIRED_KEYS if not config.get(key)]
    if missing_keys:
        raise ValueError(f"Missing required config keys: {', '.join(missing_keys)}")

    if 'notification' in config:
        notification_system_config_file = config['notification'].get('system_config_file', None)
        if notification_system_config_file and os.path.exists(notification_system_config_file):
            with open(notification_system_config_file, 'r') as f:
                notification_system_config = json.load(f)
                for k, v in notification_system_config.items():
                    config['notification'][k] = v

    return config
