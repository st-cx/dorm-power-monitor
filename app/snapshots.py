"""Verify backup sets independently of the live database and its writer locks."""

import hashlib
import json
import math
import os
import sqlite3
from pathlib import Path
from typing import Any

from .timeutils import TimeUtils


def connection(path):
    # Completed backups contain a checkpointed, self-contained database. Never create
    # WAL sidecars or require a writable folder just to inspect them.
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro&immutable=1", uri=True)


def mirror_payload(snapshot):
    data = {
        room: [{k: v for k, v in row.items() if k != "id"} for row in rows]
        for room, rows in snapshot.items()
        if room != "recharges"
    }
    data["recharges"] = snapshot["recharges"]
    return data


def row_to_record(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "time": row["time"],
        "balance": float(row["balance"]),
        "is_recharge": bool(row["is_recharge"]),
        "source": row["source"] or "legacy",
        "time_source": row["time_source"] or "unknown",
        "fetched_at": row["fetched_at"] or "",
        "query_status": row["query_status"] or "",
    }


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def backup_sidecar(json_path: str, suffix: str) -> str:
    return os.path.splitext(json_path)[0] + suffix


def snapshot_payload(db_path: str) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    recharges: dict[str, list[dict[str, Any]]] = {}
    conn = connection(db_path)
    conn.row_factory = sqlite3.Row
    try:
        for row in conn.execute("SELECT room_id FROM rooms ORDER BY room_id"):
            payload[row["room_id"]] = []
        for row in conn.execute("SELECT * FROM records ORDER BY room_id, time, id"):
            payload.setdefault(row["room_id"], []).append(row_to_record(row))
        for row in conn.execute(
            "SELECT room_id, time, amount_kwh, amount_yuan, note "
            "FROM recharges ORDER BY room_id, time, id"
        ):
            recharges.setdefault(row["room_id"], []).append(
                {
                    "time": row["time"],
                    "amount_kwh": row["amount_kwh"],
                    "amount_yuan": row["amount_yuan"],
                    "note": row["note"] or "",
                }
            )
    finally:
        conn.close()
    payload["recharges"] = recharges
    return payload


def validated_snapshot(
    raw: Any,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    if not isinstance(raw, dict):
        raise ValueError("数据必须是 JSON 对象")
    data = {}
    recharges = {}
    for room_id, records in raw.items():
        if room_id == "recharges":
            continue
        if not isinstance(records, list):
            raise ValueError(f"房间 {room_id} 的记录格式错误")
        clean = []
        for record in records:
            if not isinstance(record, dict):
                raise ValueError(f"房间 {room_id} 存在无效记录")
            balance = float(record["balance"])
            normalized = TimeUtils.normalize_time_str(record.get("time"))
            if not normalized or not math.isfinite(balance):
                raise ValueError(f"房间 {room_id} 的时间或余额无效")
            clean.append(
                {
                    "time": normalized,
                    "balance": balance,
                    "is_recharge": bool(record.get("is_recharge", False)),
                    "source": str(record.get("source") or "legacy"),
                    "time_source": str(record.get("time_source") or "unknown"),
                    "fetched_at": str(record.get("fetched_at") or ""),
                    "query_status": str(record.get("query_status") or ""),
                }
            )
        data[str(room_id)] = clean
    ledger = raw.get("recharges", {})
    if not isinstance(ledger, dict):
        raise ValueError("充值账本格式错误")
    for room_id, records in ledger.items():
        if not isinstance(records, list):
            raise ValueError("充值账本格式错误")
        clean = []
        for record in records:
            if not isinstance(record, dict):
                raise ValueError("充值记录格式错误")
            amount = float(record["amount_kwh"])
            paid = record.get("amount_yuan")
            paid = float(paid) if paid is not None else None
            normalized = TimeUtils.normalize_time_str(record.get("time"))
            if not normalized or not math.isfinite(amount) or amount <= 0:
                raise ValueError("充值时间或电量无效")
            if paid is not None and (not math.isfinite(paid) or paid <= 0):
                raise ValueError("充值金额无效")
            clean.append(
                {
                    "time": normalized,
                    "amount_kwh": amount,
                    "amount_yuan": paid,
                    "note": str(record.get("note") or ""),
                }
            )
        recharges[str(room_id)] = clean
    return data, recharges


def verify_backup(json_path: str) -> tuple[bool, str]:
    """校验备份文件和 SQLite 完整性，绝不改动当前数据。"""
    manifest_path = backup_sidecar(json_path, ".manifest.json")
    if not os.path.isfile(manifest_path):
        try:
            with open(json_path, "r", encoding="utf-8") as stream:
                payload = json.load(stream)
            if not isinstance(payload, dict):
                return False, "旧版备份格式错误"
            validated_snapshot(payload)
            return True, "旧版 JSON 备份"
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return False, f"旧版备份校验失败: {exc}"
    try:
        with open(manifest_path, "r", encoding="utf-8") as stream:
            manifest = json.load(stream)
        if not isinstance(manifest, dict) or manifest.get("format_version") != 2:
            return False, "备份校验失败：不支持的备份格式"
        if not isinstance(manifest.get("files"), dict) or not isinstance(manifest.get("sha256"), dict):
            return False, "备份校验失败：清单格式错误"
        if set(manifest["sha256"]) != set(manifest["files"].values()):
            return False, "备份校验失败：清单文件列表不完整"
        if any(
            os.path.basename(filename) != filename or filename in ("", ".", "..")
            for filename in manifest["sha256"]
        ):
            return False, "备份校验失败：清单包含无效文件名"
        expected_names = {
            os.path.basename(json_path),
            os.path.basename(backup_sidecar(json_path, ".db")),
        }
        if not expected_names.issubset(manifest["sha256"]):
            return False, "备份校验失败：清单未对应当前备份"
        files = manifest["files"]
        if files.get("data.json") != os.path.basename(json_path) or files.get(
            "data.db"
        ) != os.path.basename(backup_sidecar(json_path, ".db")):
            return False, "备份校验失败，清单角色与文件名不对应"
        if "config.json" in files and files["config.json"] != os.path.basename(
            backup_sidecar(json_path, ".config.json")
        ):
            return False, "备份校验失败，配置与快照不对应"
        db_path = backup_sidecar(json_path, ".db")
        if not os.path.isfile(json_path) or not os.path.isfile(db_path):
            return False, "备份校验失败：数据文件不完整"
        for filename, expected in manifest["sha256"].items():
            path = os.path.join(os.path.dirname(json_path), filename)
            if not os.path.isfile(path) or sha256(path) != expected:
                return False, f"备份校验失败：{filename} 已损坏或被修改"
        conn = connection(db_path)
        try:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                return False, "备份校验失败：SQLite 完整性检查未通过"
        finally:
            conn.close()
        payload = mirror_payload(snapshot_payload(db_path))
        with open(json_path, encoding="utf-8") as stream:
            mirror = json.load(stream)
        if payload != mirror:
            return False, "备份校验失败：数据库与 JSON 镜像不一致"
        return True, "数据库、JSON 与校验和均有效"
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        return False, f"备份校验失败: {exc}"
