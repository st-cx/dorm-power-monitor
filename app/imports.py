"""Prepare CSV rows before starting a single local storage transaction."""

import csv
import math

from .timeutils import TimeUtils


def read_balances(path):
    rows = []
    invalid = 0
    first = True
    try:
        with open(path, encoding="utf-8-sig", newline="") as stream:
            for cells in csv.reader(stream, strict=True):
                if not cells or not any(x.strip() for x in cells):
                    continue
                if first and cells[0].strip().lower() in {
                    "time",
                    "timestamp",
                    "date",
                    "日期",
                    "时间",
                    "日期时间",
                }:
                    first = False
                    continue
                first = False
                stamp = TimeUtils.normalize_time_str(cells[0])
                try:
                    value = float(cells[1])
                except (IndexError, ValueError):
                    value = None
                if not stamp or value is None or not math.isfinite(value) or value < 0:
                    invalid += 1
                    continue
                rows.append(
                    dict(
                        time=stamp,
                        balance=value,
                        is_recharge=False,
                        source="csv_import",
                        time_source="csv",
                        query_status="imported",
                    )
                )
    except UnicodeError as error:
        raise ValueError("请将文件另存为 UTF-8 编码再试") from error
    except csv.Error as error:
        raise ValueError("引号或分隔符格式错误") from error
    return rows, invalid
