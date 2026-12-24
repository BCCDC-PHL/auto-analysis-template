import json
import os

from pathlib import Path

from auto_analysis.model import Config


def load_config(config_path: Path) -> Config:
    """
    Load auto-analysis config.

    :param config_path: Path to auto-analysis config file.
    :type config_path: Path
    :return: Parsed auto-analysis config
    :rtype: Config
    :raises ValueError: If the config isn't a valid JSON object, or a value is missing or invalid.
    """
    with open(config_path, 'r') as f:
        config = json.load(f)

    if not isinstance(config, dict):
        raise ValueError("Config must be a JSON object")

    if 'notification' in config:
        notification_system_config_file = config['notification'].get('system_config_file', None)
        if notification_system_config_file and os.path.exists(notification_system_config_file):
            with open(notification_system_config_file, 'r') as f:
                config['notification'].update(json.load(f))

    return Config.from_dict(config)
