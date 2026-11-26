import csv
import sqlite3
from datetime import datetime, timezone

StorageError = sqlite3.Error


class Stockage:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute('PRAGMA foreign_keys = ON')
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY,
                started_utc TEXT NOT NULL,
                ended_utc TEXT,
                port TEXT NOT NULL,
                setpoint REAL NOT NULL,
                status TEXT NOT NULL,
                mode TEXT NOT NULL DEFAULT 'UNKNOWN'
            );
            CREATE TABLE IF NOT EXISTS measurements (
                id INTEGER PRIMARY KEY,
                session_id INTEGER NOT NULL REFERENCES sessions(id),
                elapsed_s REAL NOT NULL,
                temperature REAL NOT NULL,
                setpoint REAL NOT NULL,
                duty_pct REAL NOT NULL,
                current REAL NOT NULL,
                power REAL NOT NULL
            );
        ''')
        with self.db:
            columns = {row[1] for row in self.db.execute('PRAGMA table_info(sessions)')}
            if 'mode' not in columns:
                self.db.execute("ALTER TABLE sessions ADD COLUMN mode TEXT NOT NULL DEFAULT 'UNKNOWN'")
            self.db.execute("UPDATE sessions SET status='interrupted' WHERE ended_utc IS NULL AND status='running'")

    def start_session(self, port, setpoint, mode='UNKNOWN'):
        # 0 is a placeholder for manual sessions (legacy NOT NULL schema).
        with self.db:
            cursor = self.db.execute('''INSERT INTO sessions
                (started_utc, port, setpoint, status, mode) VALUES (?, ?, ?, ?, ?)''',
                (datetime.now(timezone.utc).isoformat(), port, setpoint, 'running', mode))
        return cursor.lastrowid

    def finish_session(self, session_id, status):
        with self.db:
            self.db.execute('UPDATE sessions SET ended_utc=?, status=? WHERE id=?',
                (datetime.now(timezone.utc).isoformat(), status, session_id))

    def save_measurement(self, session_id, elapsed, temperature, setpoint, duty, current, power):
        with self.db:
            self.db.execute('''INSERT INTO measurements
                (session_id, elapsed_s, temperature, setpoint, duty_pct, current, power)
                VALUES (?, ?, ?, ?, ?, ?, ?)''',
                (session_id, elapsed, temperature, setpoint, duty, current, power))

    def last_session(self):
        return self.db.execute('SELECT MAX(id) FROM sessions').fetchone()[0]

    def list_sessions(self):
        return self.db.execute('''SELECT id, started_utc, setpoint, status, mode
            FROM sessions ORDER BY id DESC''').fetchall()

    def export_csv(self, session_id, path):
        with open(path, 'w', newline='', encoding='utf-8') as stream:
            writer = csv.writer(stream)
            writer.writerow(['elapsed_s', 'temperature_C', 'setpoint_C', 'duty_pct',
                             'current_A', 'power_W', 'mode'])
            writer.writerows(self.db.execute('''SELECT m.elapsed_s, m.temperature,
                CASE WHEN s.mode='MANUAL' THEN NULL ELSE m.setpoint END,
                m.duty_pct, m.current, m.power, s.mode
                FROM measurements m JOIN sessions s ON s.id=m.session_id
                WHERE m.session_id=? ORDER BY m.id''', (session_id,)))

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None
