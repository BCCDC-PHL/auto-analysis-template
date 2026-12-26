import re

from typing import Optional

from auto_analysis.model import InstrumentType

# Add or remove instrument types here as necessary.
SEQUENCING_RUN_ID_REGEX_BY_INSTRUMENT_TYPE = {
    InstrumentType.miseq: r"\d{6}_M\d{5}_\d+_\d{9}-[A-Z0-9]{5}",
    InstrumentType.i100: r"\d{8}_SH\d{5}_\d+_[A-Z0-9]{10}-[A-Z0-9]{3}",
    InstrumentType.nextseq: r"\d{6}_VH\d{5}_\d+_[A-Z0-9]{9}",
    InstrumentType.gridion: r"\d{8}_\d{4}_X[1-5]_[A-Z0-9]+_[a-z0-9]{8}",
    InstrumentType.promethion: r"\d{8}_\d{4}_P\dS_\d+-[A-Z0-9]+_[A-Z0-9]+_[a-z0-9]{8}",
}


def determine_instrument_type(sequencing_run_id: str) -> Optional[InstrumentType]:
    """
    Determine the instrument type from a sequencing run ID.

    The whole ID must match, so renamed copies of a sequencing run's directory (eg. '<SEQUENCING_RUN_ID>_old')
    aren't recognized.

    :param sequencing_run_id: Sequencing run ID.
    :type sequencing_run_id: str
    :return: Instrument type, or None if the ID isn't in a recognized format.
    :rtype: Optional[InstrumentType]
    """
    for instrument_type, regex in SEQUENCING_RUN_ID_REGEX_BY_INSTRUMENT_TYPE.items():
        if re.fullmatch(regex, sequencing_run_id):
            return instrument_type

    return None


def sequencing_run_id_sort_key(sequencing_run_id: str) -> tuple[str, str]:
    """
    Sort key that puts sequencing runs in date order, whether their IDs start with a
    6-digit (YYMMDD) or 8-digit (YYYYMMDD) date.

    :param sequencing_run_id: Sequencing run ID.
    :type sequencing_run_id: str
    :return: Sort key.
    :rtype: tuple[str, str]
    """
    date = sequencing_run_id.split('_', 1)[0]
    if len(date) == 8:
        date = date[2:]

    return date, sequencing_run_id
