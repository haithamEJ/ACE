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
                status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS measurements (
                id INTEGER PRIMARY KEY,
                session_id INTEGER NOT NULL REFERENCES sessions(id),
                elapsed_s REAL NOT NULL,
                board_ms REAL NOT NULL,
                temperature REAL NOT NULL,
                setpoint REAL NOT NULL,
                duty_pct REAL NOT NULL
            );
        ''')
        self.db.execute("UPDATE sessions SET status='interrupted' WHERE ended_utc IS NULL AND status='running'")
        self.db.commit()

    def start_session(self, port, setpoint):
        with self.db:
            cursor = self.db.execute('INSERT INTO sessions(started_utc, port, setpoint, status) VALUES (?, ?, ?, ?)', (datetime.now(timezone.utc).isoformat(), port, setpoint, 'running'))
        return cursor.lastrowid

    def finish_session(self, session_id, status):
        with self.db:
            self.db.execute('UPDATE sessions SET ended_utc=?, status=? WHERE id=?', (datetime.now(timezone.utc).isoformat(), status, session_id))

    def save_measurement(self, session_id, elapsed, board_ms, temperature, setpoint, duty):
        with self.db:
            self.db.execute('INSERT INTO measurements(session_id, elapsed_s, board_ms, temperature, setpoint, duty_pct) VALUES (?, ?, ?, ?, ?, ?)', (session_id, elapsed, board_ms, temperature, setpoint, duty))

    def last_session(self):
        return self.db.execute('SELECT MAX(id) FROM sessions').fetchone()[0]

    def export_csv(self, session_id, path):
        with open(path, 'w', newline='', encoding='utf-8') as stream:
            writer = csv.writer(stream)
            writer.writerow(['elapsed_s', 'board_ms', 'temperature_C', 'setpoint_C', 'duty_pct'])
            writer.writerows(self.db.execute('SELECT elapsed_s, board_ms, temperature, setpoint, duty_pct FROM measurements WHERE session_id=? ORDER BY id', (session_id,)))

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None
