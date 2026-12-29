"""
Copyright (C) 2020-2021 Jiri Borovec <...>
"""

import codecs
import json
import logging
import os
import secrets
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any
from warnings import warn

import pandas as pd
from packaging.version import Version

from repo_stats import __version__

JSON_CACHE_NAME = "dump-%s_%s.json"


def _make_json_name(repo_name: str, host: str = "") -> str:
    """Create standard file name."""
    return JSON_CACHE_NAME % (host, repo_name.replace("/", "-"))


def load_data(path_dir: str, repo_name: str, host: str = "") -> dict:
    """Load dumped data.

    Args:
        path_dir: folder for saving data
        repo_name: repository name, it shall be uniques for given provider
        host: host or Git server provider

    Returns:
        loaded processing data

    Example:
        >>> data = {'item': 123}
        >>> pj = save_data(data, path_dir='.', repo_name='my/repo')
        >>> data2 = load_data(path_dir='.', repo_name='my/repo')
        >>> from pprint import pprint
        >>> pprint(data2)  # doctest: +ELLIPSIS
        {'host-name': '',
         'item': 123,
         'repo-name': 'my/repo',
         'updated_at': '...',
         'version': '...'}
        >>> os.remove(pj)
    """
    assert os.path.isdir(path_dir), f"Wrong folder: {path_dir}"
    cache_path = os.path.join(path_dir, _make_json_name(repo_name, host))
    logging.info(f"Loading data from: {cache_path}")

    if os.path.isfile(cache_path):
        with codecs.open(cache_path, "r", encoding="utf8") as fp:
            data = json.load(fp)
        data["version"] = data.get("version", "0.0")

        if Version(data["version"]) < Version("0.1.4"):
            warn(
                f"Your last dump was made with {data['version']} which has missing review comments.\n"
                " We highly recommend to invalidate this cache and fetch all data from the ground..."
            )
    else:
        data = {}
    return data


def save_data(data: dict, path_dir: str, repo_name: str, host: str = "", keep_stamps: bool = False) -> str:
    """Replace the cache only after writing a complete JSON dump.

    Args:
        data: saving processing data
        path_dir: folder for saving data
        repo_name: repository name, it shall be uniques for given provider
        host: host or Git server provider
        keep_stamps: keep the version and date that `data` already has, because its issues and pull requests are
            not newer than before

    Returns:
        path to the saved file
    """
    assert os.path.isdir(path_dir)
    cache_path = os.path.join(path_dir, _make_json_name(repo_name, host))
    logging.info(f"Saving data to: {cache_path}")

    if not keep_stamps or "version" not in data:
        data.update(version=__version__, updated_at=str(datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ")))
    data.update({"host-name": host, "repo-name": repo_name})

    # same folder, so that the replacement stays on one file system; a plain `open` keeps the usual file permissions
    target = Path(cache_path).resolve()  # a linked cache stays a link
    temporary = target.with_name(f".{secrets.token_hex(8)}.tmp")  # short, so a long cache name stays usable
    fopen = temporary.open("x", encoding="utf-8")  # outside `try`, so that the cleanup removes only a file made here
    try:
        with fopen:
            if target.exists():
                shutil.copymode(target, temporary)
            json.dump(data, fopen, ensure_ascii=False)
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.chmod(0o600)  # Windows does not delete a file with the mode of a read-only cache
            temporary.unlink()

    return cache_path


def convert_date(date: Any):
    """Convert date-time if possible

    >>> convert_date("2020-08")
    Timestamp('2020-08-01 00:00:00+0000', tz='UTC')
    >>> convert_date(pd.NaT) is None
    True
    """
    if date is None or pd.isnull(date):
        return None
    try:
        date = pd.to_datetime(date)
    except ValueError:  # parsing and out-of-bounds errors of pandas are both its subclasses
        warn(f"Unrecognised/invalid date format for input: {date}")
        date = None
    # need to set TimeZone for comparison
    if not pd.isnull(date) and not date.tzname():
        date = date.tz_localize(tz="UTC")
    return date


def is_in_time_period(
    dt: datetime | str,
    datetime_from: datetime | str = None,
    datetime_to: datetime | str = None,
) -> bool:
    """Check if particular date is in range.

    >>> is_in_time_period('2020', datetime_from=pd.to_datetime('2019'))
    True
    >>> is_in_time_period('2020-08-02', datetime_to='2020-09')
    True
    """
    # convert to comparable format
    dt, datetime_from, datetime_to = convert_date(dt), convert_date(datetime_from), convert_date(datetime_to)
    # initial setting - in case no range given all is fine
    is_in = True

    if not datetime_from and not datetime_to:
        is_in = True
    # in case there is no date spec, it is automatically false
    if not dt and (datetime_from or datetime_to):
        is_in = False
    else:
        # step-by-step checking
        if datetime_from:
            is_in &= dt >= datetime_from
        if datetime_to:
            is_in &= dt <= datetime_to
    return is_in
