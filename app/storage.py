"""配置与数据存储：JSON 为可读镜像，SQLite 为主存储，写入走增量 SQL"""

import datetime
import json
import logging
import os
import shutil
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from .constants import CONFIG_FILE, DATA_FILE, BACKUP_DIR, DEFAULT_API_URL, \
    DEFAULT_ROOM_ID, DEFAULT_SCHOOL_CALENDAR, TIME_FORMAT_FULL, \
    DEFAULT_PRICE_PER_KWH, DEFAULT_MONTHLY_BUDGET, DEFAULT_CHART_TYPE, \
    DEFAULT_NOTIFY_ENABLED
from .timeutils import TimeUtils

logger = logging.getLogger(__name__)

# 完整默认配置：配置文件缺失或损坏时，程序仍按这套默认值正常工作
DEFAULT_CONFIG = {
    "api_url": DEFAULT_API_URL,
    "default_room": DEFAULT_ROOM_ID,
    "school_calendar": DEFAULT_SCHOOL_CALENDAR,
    "price_per_kwh": DEFAULT_PRICE_PER_KWH,
    "monthly_budget": DEFAULT_MONTHLY_BUDGET,
    "chart_type": DEFAULT_CHART_TYPE,
    "notify_enabled": DEFAULT_NOTIFY_ENABLED,
    "theme_mode": "dark",
    "minimize_to_tray": False,
    "auto_query_interval_hours": 0,
    "auto_backup_days": 1,
    "room_members": {},
    "alert_rules": {
        "low_power": {"threshold": 20.0, "message": "⚠️ 电量不足，请及时充值"},
        "high_consumption": {"threshold": 15.0, "message": "📈 今日用电量异常偏高"},
        "over_budget": {"threshold_pct": 80.0,
                        "message": "💰 本月电费已使用 {pct}%，注意控制"},
        "prediction": {"enabled": True, "threshold_days": 3.0,
                       "message": "🔮 按当前用电速度，预计 {days} 天内用完电量"},
    },
    "notify_webhook": {"type": "serverchan", "enabled": False, "key": ""},
    "notify_email": {
        "enabled": False, "smtp_host": "smtp.qq.com", "smtp_port": 465,
        "ssl": True, "username": "", "password": "", "to_addrs": "",
    },
}


class ConfigManager:
    """配置管理：加载时与默认值深合并，保证新增键自动补齐"""

    def __init__(self, config_file: str = CONFIG_FILE):
        self.config_file = config_file
        self._config: Dict[str, Any] = {}

    def load(self, defaults: Optional[Dict] = None) -> Dict:
        base = defaults if defaults is not None else DEFAULT_CONFIG
        try:
            with open(self.config_file, "r", encoding="utf-8") as f:
                self._config = self._deep_merge(base, json.load(f))
        except FileNotFoundError:
            logger.info("配置文件不存在，使用默认配置")
            self._config = dict(base)
        except json.JSONDecodeError as e:
            logger.error("配置文件解析失败: %s，使用默认配置", e)
            self._config = dict(base)
        return self._config

    def save(self, config: Dict) -> bool:
        try:
            with open(self.config_file, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=4, ensure_ascii=False)
            self._config = dict(config)
            return True
        except OSError as e:
            logger.error("保存配置失败: %s", e)
            return False

    def get(self, key: str, default: Any = None) -> Any:
        if not self._config:
            self.load()
        return self._config.get(key, default)

    def set(self, key: str, value: Any) -> bool:
        if not self._config:
            self.load()
        self._config[key] = value
        return self.save(self._config)

    @staticmethod
    def _deep_merge(base: Dict, update: Dict) -> Dict:
        result = dict(base)
        for key, value in update.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = ConfigManager._deep_merge(result[key], value)
            else:
                result[key] = value
        return result


class DataManager:
    """数据管理：SQLite 主存储 + JSON 全量镜像（供备份与人工查看）

    写入策略：
    - 常规写入（新增/更新记录、房间增删）执行增量 SQL，JSON 同步全量镜像；
    - 仅在数据修复（load 时去重排序）后全量重写 SQLite。
    - load 失败后拒绝一切保存，防止内存空数据覆盖磁盘。
    """

    _INSERT_ROOM = "INSERT OR IGNORE INTO rooms(room_id, created_at) VALUES(?, ?)"
    _INSERT_RECORD = """
        INSERT INTO records(room_id, time, balance, is_recharge, source,
                            time_source, fetched_at, query_status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)"""
    _UPDATE_RECORD = """
        UPDATE records SET time=?, balance=?, is_recharge=?, source=?,
                           time_source=?, fetched_at=?, query_status=?
        WHERE id=?"""

    def __init__(self, data_file: str = DATA_FILE):
        self.data_file = data_file
        self.db_file = os.path.splitext(data_file)[0] + ".db"
        self._data: Dict[str, List[Dict[str, Any]]] = {}
        self._loaded = False
        self._load_failed = False
        self._lock = threading.RLock()
        self._last_write_fingerprint: Dict[str, Tuple[Any, datetime.datetime]] = {}
        self._recharges: Dict[str, List[Dict[str, Any]]] = {}
        self._tables_ready = False
        self._db_fp: Optional[tuple] = None   # 数据库内容指纹，用于跳过无效重读

    # ── SQLite 基础设施 ──
    def _connect_db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_file)
        conn.row_factory = sqlite3.Row
        if not self._tables_ready:
            self._tables_ready = True
            self._create_tables(conn)
        return conn

    def _create_tables(self, conn: sqlite3.Connection):
        conn.execute("""CREATE TABLE IF NOT EXISTS rooms (
            room_id TEXT PRIMARY KEY, created_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id TEXT NOT NULL,
            time TEXT NOT NULL,
            balance REAL NOT NULL,
            is_recharge INTEGER NOT NULL DEFAULT 0,
            source TEXT, time_source TEXT,
            fetched_at TEXT, query_status TEXT)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS recharges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id TEXT NOT NULL,
            time TEXT NOT NULL,
            amount_kwh REAL NOT NULL,
            note TEXT DEFAULT '')""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_records_room_time "
                     "ON records(room_id, time)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_recharges_room "
                     "ON recharges(room_id, time)")
        conn.commit()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> Dict[str, Any]:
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

    def _db_counts(self) -> int:
        conn = self._connect_db()
        try:
            return int(conn.execute("SELECT COUNT(1) FROM records").fetchone()[0])
        finally:
            conn.close()

    def _db_fingerprint(self) -> tuple:
        """轻量指纹（计数/最大id/最大时间），检测本进程外的写入"""
        conn = self._connect_db()
        try:
            r = conn.execute(
                "SELECT COUNT(1), COALESCE(MAX(id), 0), COALESCE(MAX(time), ''),"
                "       COALESCE(MAX(fetched_at), '') FROM records").fetchone()
            h = conn.execute(
                "SELECT COUNT(1), COALESCE(MAX(id), 0) FROM recharges").fetchone()
            n = conn.execute("SELECT COUNT(1) FROM rooms").fetchone()
            return (int(r[0]), int(r[1]), r[2], r[3], int(h[0]), int(h[1]), int(n[0]))
        finally:
            conn.close()

    def _write_all_to_db(self):
        """全量重写 SQLite（仅用于迁移/数据修复路径）"""
        conn = self._connect_db()
        try:
            cur = conn.cursor()
            cur.execute("DELETE FROM records")
            cur.execute("DELETE FROM rooms")
            cur.execute("DELETE FROM recharges")
            now = TimeUtils.now_str()
            for room_id, records in self._data.items():
                cur.execute(self._INSERT_ROOM, (room_id, now))
                cur.executemany(
                    """INSERT INTO records(room_id, time, balance, is_recharge,
                       source, time_source, fetched_at, query_status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    [(room_id, r.get("time", now), float(r.get("balance", 0.0)),
                      1 if r.get("is_recharge", False) else 0,
                      r.get("source", "legacy"), r.get("time_source", "unknown"),
                      r.get("fetched_at", ""), r.get("query_status", ""))
                     for r in records])
            for room_id, items in self._recharges.items():
                cur.executemany(
                    "INSERT INTO recharges(room_id, time, amount_kwh, note) "
                    "VALUES (?, ?, ?, ?)",
                    [(room_id, x.get("time", now), float(x.get("amount_kwh", 0)),
                      x.get("note", "")) for x in items])
            conn.commit()
        finally:
            conn.close()

    # ── 加载 ──
    def load(self) -> Dict:
        """从 SQLite 加载全部数据；DB 为空时从 JSON 迁移"""
        with self._lock:
            try:
                self._migrate_json_if_needed()
                self._data = self._sync_from_db()
                self._dedupe_and_sort()
                self._loaded = True
                self._load_failed = False
                self._db_fp = self._db_fingerprint()
                logger.info("数据加载完成，共 %d 个房间", len(self._data))
                return self._data
            except Exception as e:
                logger.error("数据加载失败: %s", e, exc_info=True)
                self._data = {}
                self._loaded = False
                self._load_failed = True
                return self._data

    def load_if_stale(self) -> Dict:
        """仅当数据库内容指纹变化（含外部进程写入）时才全量重载，
        否则直接复用内存数据，避免一次 UI 刷新触发多次全量读库"""
        with self._lock:
            if self._loaded and not self._load_failed and self._db_fp is not None:
                try:
                    fp = self._db_fingerprint()
                except sqlite3.Error as e:
                    logger.warning("指纹检测失败，回退全量加载: %s", e)
                    return self.load()
                if fp == self._db_fp:
                    return self._data
            return self.load()

    def _note_db_written(self):
        """本进程增量写入后同步指纹，使后续 load_if_stale 无需重读"""
        try:
            self._db_fp = self._db_fingerprint()
        except sqlite3.Error:
            self._db_fp = None

    def has_external_changes(self) -> bool:
        """数据库是否被本进程之外的写入改动（后台任务每 2 小时写一次，界面靠它感知）"""
        with self._lock:
            if not self._loaded or self._db_fp is None:
                return True
            try:
                return self._db_fingerprint() != self._db_fp
            except sqlite3.Error:
                return False

    def _sync_from_db(self) -> Dict[str, List[Dict]]:
        data: Dict[str, List[Dict]] = {}
        conn = self._connect_db()
        try:
            cur = conn.cursor()
            cur.execute("SELECT room_id FROM rooms ORDER BY room_id")
            data = {r["room_id"]: [] for r in cur.fetchall()}
            cur.execute("""SELECT id, room_id, time, balance, is_recharge,
                                  source, time_source, fetched_at, query_status
                           FROM records ORDER BY room_id, time""")
            for row in cur.fetchall():
                data.setdefault(row["room_id"], []).append(self._row_to_record(row))
            self._recharges = {}
            cur.execute("SELECT room_id, time, amount_kwh, note "
                        "FROM recharges ORDER BY room_id, time")
            for row in cur.fetchall():
                self._recharges.setdefault(row["room_id"], []).append({
                    "time": row["time"], "amount_kwh": float(row["amount_kwh"]),
                    "note": row["note"] or ""})
            return data
        finally:
            conn.close()

    def _migrate_json_if_needed(self):
        """SQLite 无数据且 JSON 存在时，把 JSON 导入 SQLite（含充值账本）"""
        if self._db_counts() > 0:
            return
        if not os.path.exists(self.data_file):
            return
        try:
            with open(self.data_file, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                self._recharges = raw.pop("recharges", {}) or {}
                self._data = raw
                self._write_all_to_db()
                logger.info("已从 JSON 迁移 %d 条数据到 SQLite",
                            sum(len(v) for v in raw.values()))
        except (OSError, ValueError) as e:
            logger.warning("JSON 迁移失败: %s", e)

    def _dedupe_and_sort(self):
        """按时间排序；相邻同余额记录合并为一条（仅时间推进）"""
        changed = False
        for room_id, records in self._data.items():
            if len(records) < 2:
                continue
            original = list(records)
            sorted_data = sorted(records, key=lambda x: x["time"])
            clean = [sorted_data[0]]
            for curr in sorted_data[1:]:
                last = clean[-1]
                if abs(curr["balance"] - last["balance"]) < 0.01:
                    if curr["time"] > last["time"]:
                        for k in ("time", "source", "time_source",
                                  "fetched_at", "query_status"):
                            if k in curr:
                                last[k] = curr[k]
                    continue
                clean.append(curr)
            if len(clean) != len(original) or sorted_data != original:
                self._data[room_id] = clean
                changed = True
        if changed:
            self._write_all_to_db()
            self._write_json()

    # ── 持久化 ──
    def _write_json(self) -> bool:
        """JSON 全量镜像（不含内部 id 字段；含充值账本 recharges 节）"""
        try:
            payload = {
                room: [{k: v for k, v in rec.items() if k != "id"} for rec in records]
                for room, records in self._data.items()
            }
            payload["recharges"] = self._recharges
            with open(self.data_file, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=4, ensure_ascii=False)
            return True
        except OSError as e:
            logger.error("写入 JSON 失败: %s", e)
            return False

    def save(self) -> bool:
        """写 JSON 镜像（SQLite 已由各写入方法增量维护）"""
        with self._lock:
            if self._load_failed:
                logger.error("拒绝保存：上次加载失败，为防止覆盖现有数据已中止写入")
                return False
            return self._write_json()

    def _db_insert(self, room_id: str, rec: Dict) -> int:
        conn = self._connect_db()
        try:
            conn.execute(self._INSERT_ROOM, (room_id, TimeUtils.now_str()))
            cur = conn.execute(self._INSERT_RECORD, (
                room_id, rec.get("time", TimeUtils.now_str()),
                float(rec.get("balance", 0.0)),
                1 if rec.get("is_recharge", False) else 0,
                rec.get("source", "legacy"), rec.get("time_source", "unknown"),
                rec.get("fetched_at", ""), rec.get("query_status", "")))
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def _db_update_record(self, rec: Dict):
        if rec.get("id") is None:
            return
        conn = self._connect_db()
        try:
            conn.execute(self._UPDATE_RECORD, (
                rec.get("time", TimeUtils.now_str()), float(rec.get("balance", 0.0)),
                1 if rec.get("is_recharge", False) else 0,
                rec.get("source", "legacy"), rec.get("time_source", "unknown"),
                rec.get("fetched_at", ""), rec.get("query_status", ""),
                rec["id"]))
            conn.commit()
        finally:
            conn.close()

    # ── 房间与记录读写 ──
    def list_rooms(self) -> List[str]:
        if not self._loaded:
            self.load()
        return sorted(self._data.keys())

    def add_room(self, room_id: str) -> Tuple[bool, str]:
        with self._lock:
            room_id = room_id.strip()
            if not room_id:
                return False, "房间号不能为空"
            if not self._loaded:
                self.load()
            if self._load_failed:
                return False, "数据加载失败，无法新增房间"
            if room_id in self._data:
                return False, "房间已存在"
            self._data[room_id] = []
            try:
                conn = self._connect_db()
                try:
                    conn.execute(self._INSERT_ROOM, (room_id, TimeUtils.now_str()))
                    conn.commit()
                finally:
                    conn.close()
            except sqlite3.Error as e:
                logger.error("新增房间写库失败: %s", e)
                return False, "新增房间失败（数据库错误）"
            self._note_db_written()
            return (True, "已新增房间") if self._write_json() else (False, "新增房间失败（写入失败）")

    def delete_room(self, room_id: str) -> Tuple[bool, str]:
        with self._lock:
            if not self._loaded:
                self.load()
            if room_id not in self._data:
                return False, "房间不存在"
            del self._data[room_id]
            try:
                conn = self._connect_db()
                try:
                    conn.execute("DELETE FROM records WHERE room_id=?", (room_id,))
                    conn.execute("DELETE FROM rooms WHERE room_id=?", (room_id,))
                    conn.commit()
                finally:
                    conn.close()
            except sqlite3.Error as e:
                logger.error("删除房间写库失败: %s", e)
                return False, "删除房间失败（数据库错误）"
            self._note_db_written()
            return (True, "已删除房间") if self._write_json() else (False, "删除房间失败（写入失败）")

    def get_room_data(self, room_id: str) -> List[Dict]:
        if not self._loaded:
            self.load()
        return self._data.get(room_id, [])

    def add_records_batch(self, room_id: str, records: List[Dict]) -> int:
        with self._lock:
            if not self._loaded:
                self.load()
            if room_id not in self._data:
                self._data[room_id] = []
            existing = self._data[room_id]
            fingerprints = {(r["time"], r["balance"]) for r in existing}
            added = 0
            conn = self._connect_db()
            try:
                conn.execute(self._INSERT_ROOM, (room_id, TimeUtils.now_str()))
                for rec in records:
                    fp = (rec["time"], rec["balance"])
                    if fp in fingerprints:
                        continue
                    rec = dict(rec)
                    rec.setdefault("is_recharge", False)
                    rec.setdefault("source", "legacy")
                    rec.setdefault("time_source", "unknown")
                    rec.setdefault("fetched_at", "")
                    rec.setdefault("query_status", "")
                    cur = conn.execute(self._INSERT_RECORD, (
                        room_id, rec["time"], float(rec["balance"]),
                        1 if rec["is_recharge"] else 0, rec["source"],
                        rec["time_source"], rec["fetched_at"], rec["query_status"]))
                    rec["id"] = int(cur.lastrowid)
                    existing.append(rec)
                    fingerprints.add(fp)
                    added += 1
                conn.commit()
            finally:
                conn.close()
            if added:
                existing.sort(key=lambda x: x["time"])
                self._note_db_written()
                self._write_json()
            return added

    def add_record(self, room_id: str, balance: float,
                   time_str: Optional[str] = None, is_recharge: bool = False,
                   source: str = "api", time_source: str = "local_time",
                   query_status: Optional[str] = None,
                   min_interval_seconds: int = 30) -> Dict[str, Any]:
        """写入单条记录；短时间重复查询与余额无变化会自动去抖"""
        with self._lock:
            if not self._loaded:
                self.load()
            if self._load_failed:
                return {"saved": False, "action": "error", "record": None,
                        "reason": "数据加载失败，无法写入"}
            if room_id not in self._data:
                self._data[room_id] = []

            normalized = (TimeUtils.normalize_time_str(time_str)
                          if time_str else None) or TimeUtils.now_str()
            fetched_at = TimeUtils.now_str()
            record = {
                "time": normalized, "balance": float(balance),
                "is_recharge": is_recharge, "source": source,
                "time_source": time_source, "fetched_at": fetched_at,
                "query_status": query_status or "unknown",
            }

            fp = (round(float(balance), 3), normalized, source, time_source)
            now_dt = datetime.datetime.now()
            last_fp = self._last_write_fingerprint.get(room_id)
            if last_fp and last_fp[0] == fp \
                    and (now_dt - last_fp[1]).total_seconds() < max(1, min_interval_seconds):
                return {"saved": False, "action": "skip_debounce", "record": None,
                        "reason": "短时间内重复查询"}

            history = self._data[room_id]
            if history:
                last = history[-1]
                if abs(last.get("balance", 0.0) - float(balance)) < 1e-9:
                    if time_str:
                        last_parsed = TimeUtils.parse_flexible_time(last.get("time"))
                        new_time = TimeUtils.parse_flexible_time(normalized)
                        if new_time and (last_parsed is None or new_time > last_parsed):
                            last.update(time=normalized, time_source=time_source,
                                        source=source, fetched_at=fetched_at,
                                        query_status=query_status or "time_advanced")
                            self._db_update_record(last)
                            self._note_db_written()
                            saved = self._write_json()
                            self._last_write_fingerprint[room_id] = (fp, now_dt)
                            return {"saved": saved, "action": "update_time",
                                    "record": last, "reason": "余额相同，仅更新时间"}
                    self._last_write_fingerprint[room_id] = (fp, now_dt)
                    return {"saved": False, "action": "skip_duplicate",
                            "record": last, "reason": "无变化"}

            record["id"] = self._db_insert(room_id, record)
            history.append(record)
            history.sort(key=lambda x: x["time"])
            self._note_db_written()
            saved = self._write_json()
            self._last_write_fingerprint[room_id] = (fp, now_dt)
            return {"saved": saved, "action": "append",
                    "record": record, "reason": "新增记录"}

    def delete_records(self, room_id: str, records: List[Dict]) -> int:
        """按 (时间, 余额) 精确删除记录（数据修复用；同步 SQLite 与 JSON 镜像）"""
        with self._lock:
            if not self._loaded:
                self.load()
            if self._load_failed:
                return 0
            keys = {(r.get("time"), round(float(r.get("balance", 0)), 4))
                    for r in records}
            history = self._data.get(room_id, [])
            keep = [r for r in history
                    if (r.get("time"), round(float(r.get("balance", 0)), 4)) not in keys]
            removed = len(history) - len(keep)
            if not removed:
                return 0
            try:
                conn = self._connect_db()
                try:
                    for t, bal in keys:
                        conn.execute("DELETE FROM records WHERE room_id=? AND time=? "
                                     "AND ABS(balance-?) < 0.0001", (room_id, t, bal))
                    conn.commit()
                finally:
                    conn.close()
            except sqlite3.Error as e:
                logger.error("删除记录写库失败: %s", e)
                return 0
            self._data[room_id] = keep
            self._note_db_written()
            self._write_json()
            return removed

    # ── 充值账本 ──
    def list_recharges(self, room_id: str) -> List[Dict]:
        """已确认的充值记录（按时间升序）"""
        if not self._loaded:
            self.load()
        return sorted(self._recharges.get(room_id, []), key=lambda x: x["time"])

    def add_recharge(self, room_id: str, amount_kwh: float,
                     time_str: Optional[str] = None, note: str = "") -> Tuple[bool, str]:
        with self._lock:
            if not self._loaded:
                self.load()
            if self._load_failed:
                return False, "数据加载失败，无法写入"
            amount = float(amount_kwh)
            if amount <= 0:
                return False, "充值金额必须大于0"
            t = TimeUtils.normalize_time_str(time_str) if time_str else TimeUtils.now_str()
            if not t:
                return False, "时间格式错误"
            items = self._recharges.setdefault(room_id, [])
            if any(abs(x["amount_kwh"] - amount) < 0.01 and x["time"] == t for x in items):
                return False, "相同时间与金额的充值已存在"
            rec = {"time": t, "amount_kwh": round(amount, 2), "note": note.strip()}
            try:
                conn = self._connect_db()
                try:
                    conn.execute("INSERT INTO recharges(room_id, time, amount_kwh, note) "
                                 "VALUES (?, ?, ?, ?)",
                                 (room_id, t, rec["amount_kwh"], rec["note"]))
                    conn.commit()
                finally:
                    conn.close()
            except sqlite3.Error as e:
                logger.error("充值写库失败: %s", e)
                return False, "充值保存失败（数据库错误）"
            items.append(rec)
            items.sort(key=lambda x: x["time"])
            self._note_db_written()
            return (True, "已记录充值") if self._write_json() else (False, "充值保存失败（写入失败）")

    def delete_recharge(self, room_id: str, time_str: str) -> Tuple[bool, str]:
        with self._lock:
            if not self._loaded:
                self.load()
            items = self._recharges.get(room_id, [])
            target = next((x for x in items if x["time"] == time_str), None)
            if target is None:
                return False, "未找到该充值记录"
            try:
                conn = self._connect_db()
                try:
                    conn.execute("DELETE FROM recharges WHERE room_id=? AND time=?",
                                 (room_id, time_str))
                    conn.commit()
                finally:
                    conn.close()
            except sqlite3.Error as e:
                logger.error("删除充值写库失败: %s", e)
                return False, "删除失败（数据库错误）"
            items.remove(target)
            self._note_db_written()
            return (True, "已删除充值记录") if self._write_json() else (False, "删除失败（写入失败）")

    # ── 备份与恢复 ──
    def create_backup(self, backup_dir: str = BACKUP_DIR) -> Optional[str]:
        with self._lock:
            if not os.path.exists(self.data_file):
                return None
            os.makedirs(backup_dir, exist_ok=True)
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = os.path.join(backup_dir, f"power_data_{stamp}.json")
            # 用 copyfile 而非 copy2：备份文件时间戳应是"备份时刻"，
            # 否则会被数据文件的修改时间带着走，轮换与界面展示都会被误导
            shutil.copyfile(self.data_file, backup_path)
            return backup_path

    def _backup_files(self, backup_dir: str) -> List[str]:
        files = [os.path.join(backup_dir, f) for f in os.listdir(backup_dir)
                 if f.startswith("power_data_") and f.endswith(".json")]
        return sorted(files, key=os.path.getmtime, reverse=True)

    def prune_backups(self, backup_dir: str = BACKUP_DIR, keep: int = 30) -> int:
        """只保留最近 keep 个备份，返回删除数量"""
        try:
            if not os.path.isdir(backup_dir):
                return 0
            removed = 0
            for old in self._backup_files(backup_dir)[max(0, keep):]:
                try:
                    os.remove(old)
                    removed += 1
                except OSError:
                    pass
            return removed
        except OSError as e:
            logger.warning("清理备份失败: %s", e)
            return 0

    def maybe_auto_backup(self, backup_dir: str = BACKUP_DIR,
                          min_interval_hours: float = 24.0,
                          keep: int = 30) -> Optional[str]:
        """距上次备份超过 min_interval_hours 才备份一次（供应用启动调用），并轮换旧备份"""
        with self._lock:
            if not os.path.exists(self.data_file):
                return None
            try:
                if os.path.isdir(backup_dir):
                    files = self._backup_files(backup_dir)
                    if files:
                        latest_age_h = (time.time()
                                        - os.path.getmtime(files[0])) / 3600.0
                        if latest_age_h < min_interval_hours:
                            self.prune_backups(backup_dir, keep)
                            return None
                path = self.create_backup(backup_dir)
                self.prune_backups(backup_dir, keep)
                return path
            except OSError as e:
                logger.warning("自动备份失败: %s", e)
                return None

    def prune_backups_by_age(self, backup_dir: str = BACKUP_DIR, days: float = 30.0,
                             keep_min: int = 30) -> int:
        """按天数轮换旧备份：只清理"排在最近 keep_min 份之外、且早于 days 天"的文件

        默认 keep_min=30 与保留份数上限一致，因此只有备份积累超过 30 份时才会真正删除，
        不会因为调小了保留天数就把已有历史备份删掉。
        """
        try:
            if not os.path.isdir(backup_dir) or days <= 0:
                return 0
            cutoff = datetime.datetime.now() - datetime.timedelta(days=days)
            removed = 0
            for path in self._backup_files(backup_dir)[keep_min:]:
                try:
                    mtime = datetime.datetime.fromtimestamp(os.path.getmtime(path))
                    if mtime < cutoff:
                        os.remove(path)
                        removed += 1
                except OSError:
                    pass
            return removed
        except OSError as e:
            logger.warning("按天清理备份失败: %s", e)
            return 0

    def backup_status(self, backup_dir: str = BACKUP_DIR) -> Dict[str, Any]:
        """备份现状：份数与最近备份时间（设置面板展示用）"""
        if not os.path.isdir(backup_dir):
            return {"count": 0, "latest_time": "", "latest_ago": "从未备份"}
        files = self._backup_files(backup_dir)
        if not files:
            return {"count": 0, "latest_time": "", "latest_ago": "从未备份"}
        mtime = datetime.datetime.fromtimestamp(os.path.getmtime(files[0]))
        return {"count": len(files),
                "latest_time": mtime.strftime(TIME_FORMAT_FULL),
                "latest_ago": TimeUtils.format_ago(mtime)}

    def restore_latest_backup(self, backup_dir: str = BACKUP_DIR) -> Tuple[bool, str]:
        """恢复最新备份：JSON 数据覆盖内存与 SQLite"""
        with self._lock:
            if not os.path.isdir(backup_dir):
                return False, "备份目录不存在"
            files = [os.path.join(backup_dir, f) for f in os.listdir(backup_dir)
                     if f.startswith("power_data_") and f.endswith(".json")]
            if not files:
                return False, "未找到可恢复备份"
            latest = max(files, key=os.path.getmtime)
            try:
                with open(latest, "r", encoding="utf-8") as f:
                    restored = json.load(f)
                if not isinstance(restored, dict):
                    return False, "备份文件格式错误"
            except (OSError, ValueError) as e:
                return False, f"读取备份失败: {e}"
            self._recharges = restored.pop("recharges", {}) or {}
            self._data = restored
            self._loaded = True
            self._load_failed = False
            self._write_all_to_db()
            self._note_db_written()
            self._write_json()
            return True, f"已恢复: {os.path.basename(latest)}"

    def export_room_csv(self, room_id: str, output_path: str) -> Tuple[bool, str]:
        room_data = self.get_room_data(room_id)
        if not room_data:
            return False, "房间暂无可导出数据"
        try:
            import csv
            fields = ["time", "balance", "is_recharge", "source",
                      "time_source", "fetched_at", "query_status"]
            with open(output_path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=fields)
                writer.writeheader()
                for row in room_data:
                    writer.writerow({k: row.get(k, "") for k in fields})
            return True, output_path
        except OSError as e:
            return False, f"导出失败: {e}"


config_manager = ConfigManager()
data_manager = DataManager()
