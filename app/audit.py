# -*- coding: utf-8 -*-
import json
import os
import sqlite3
import threading
from datetime import datetime


class AuditLogger:
    def __init__(self, db_path='data/runtime.db'):
        self.db_path = db_path
        self.lock = threading.Lock()
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self._init_db()

    def _conn(self):
        conn = sqlite3.connect(self.db_path, timeout=30, check_same_thread=False)
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA synchronous=FULL')
        conn.execute('PRAGMA busy_timeout=30000')
        return conn

    def _add_column_if_missing(self, cur, table_name, column_name, ddl):
        cur.execute(f"PRAGMA table_info({table_name})")
        cols = {row[1] for row in cur.fetchall()}
        if column_name not in cols:
            cur.execute(f"ALTER TABLE {table_name} ADD COLUMN {ddl}")

    def _init_db(self):
        with self.lock:
            conn = self._conn()
            cur = conn.cursor()
            cur.execute("CREATE TABLE IF NOT EXISTS audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, username TEXT NOT NULL, action TEXT NOT NULL, detail_json TEXT NOT NULL)")
            cur.execute("CREATE TABLE IF NOT EXISTS mqtt_event_log (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, direction TEXT NOT NULL, topic TEXT NOT NULL, payload_json TEXT NOT NULL, status TEXT NOT NULL, note TEXT)")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS mqtt_queue ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "created_at TEXT NOT NULL, "
                "device_type TEXT NOT NULL, "
                "device_name TEXT NOT NULL, "
                "payload_json TEXT NOT NULL, "
                "status TEXT NOT NULL DEFAULT 'pending', "
                "attempt_count INTEGER NOT NULL DEFAULT 0, "
                "last_attempt_at TEXT, "
                "last_error TEXT, "
                "claimed_by TEXT, "
                "claimed_at TEXT"
                ")"
            )
            self._add_column_if_missing(cur, 'mqtt_queue', 'status', "status TEXT NOT NULL DEFAULT 'pending'")
            self._add_column_if_missing(cur, 'mqtt_queue', 'attempt_count', "attempt_count INTEGER NOT NULL DEFAULT 0")
            self._add_column_if_missing(cur, 'mqtt_queue', 'last_attempt_at', "last_attempt_at TEXT")
            self._add_column_if_missing(cur, 'mqtt_queue', 'last_error', "last_error TEXT")
            self._add_column_if_missing(cur, 'mqtt_queue', 'claimed_by', "claimed_by TEXT")
            self._add_column_if_missing(cur, 'mqtt_queue', 'claimed_at', "claimed_at TEXT")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_mqtt_queue_status_id ON mqtt_queue(status, id)")
            conn.commit()
            conn.close()

    def log_action(self, username, action, detail):
        with self.lock:
            conn = self._conn()
            cur = conn.cursor()
            cur.execute(
                'INSERT INTO audit_log (created_at, username, action, detail_json) VALUES (?, ?, ?, ?)',
                (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), username or 'anonymous', action, json.dumps(detail, ensure_ascii=False)),
            )
            conn.commit()
            conn.close()

    def log_mqtt_event(self, direction, topic, payload, status, note=''):
        with self.lock:
            conn = self._conn()
            cur = conn.cursor()
            payload_json = json.dumps(payload, ensure_ascii=False) if not isinstance(payload, str) else payload
            cur.execute(
                'INSERT INTO mqtt_event_log (created_at, direction, topic, payload_json, status, note) VALUES (?, ?, ?, ?, ?, ?)',
                (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), direction, topic, payload_json, status, note),
            )
            conn.commit()
            conn.close()

    def get_recent_actions(self, limit=50):
        conn = self._conn()
        cur = conn.cursor()
        cur.execute('SELECT created_at, username, action, detail_json FROM audit_log ORDER BY id DESC LIMIT ?', (limit,))
        rows = cur.fetchall()
        conn.close()
        return [{'created_at': r[0], 'username': r[1], 'action': r[2], 'detail': json.loads(r[3])} for r in rows]

    def get_recent_mqtt_events(self, limit=50):
        conn = self._conn()
        cur = conn.cursor()
        cur.execute('SELECT created_at, direction, topic, payload_json, status, note FROM mqtt_event_log ORDER BY id DESC LIMIT ?', (limit,))
        rows = cur.fetchall()
        conn.close()
        out = []
        for r in rows:
            try:
                payload = json.loads(r[3])
            except Exception:
                payload = r[3]
            out.append({'created_at': r[0], 'direction': r[1], 'topic': r[2], 'payload': payload, 'status': r[4], 'note': r[5]})
        return out
