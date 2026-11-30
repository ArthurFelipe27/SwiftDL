import sqlite3
import os
import json
import threading
from datetime import datetime
from typing import List, Dict, Optional, Any


class Storage:
    """Gerencia persistência local em SQLite para fila, falhas e configurações."""

    def __init__(self, db_path: Optional[str] = None):
        if not db_path:
            # Salva na pasta do usuário ou diretório local de forma segura
            base_dir = os.path.join(os.path.expanduser("~"), ".swiftdl")
            os.makedirs(base_dir, exist_ok=True)
            db_path = os.path.join(base_dir, "swiftdl_data.db")

        self.db_path = db_path
        self._lock = threading.Lock()
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._lock, self._get_conn() as conn:
            cursor = conn.cursor()
            # Tabela da Fila de Downloads
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS queue_items (
                    id TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    title TEXT,
                    origin_type TEXT DEFAULT 'single',
                    playlist_title TEXT,
                    format_mode TEXT NOT NULL,
                    base_path TEXT NOT NULL,
                    folder_name TEXT DEFAULT '',
                    create_subfolder INTEGER DEFAULT 1,
                    status TEXT NOT NULL,
                    progress REAL DEFAULT 0.0,
                    downloaded_bytes INTEGER DEFAULT 0,
                    total_bytes INTEGER DEFAULT 0,
                    speed TEXT DEFAULT '-',
                    eta TEXT DEFAULT '-',
                    output_path TEXT DEFAULT '',
                    error_message TEXT DEFAULT '',
                    error_stage TEXT DEFAULT '',
                    retries INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT
                )
            """)

            # Tabela de Histórico Persistente de Falhas (Regra Obrigatória)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS failed_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT,
                    url TEXT NOT NULL,
                    title TEXT,
                    origin_type TEXT,
                    playlist_title TEXT,
                    format_mode TEXT,
                    base_path TEXT,
                    folder_name TEXT,
                    create_subfolder INTEGER,
                    failed_stage TEXT,
                    user_message TEXT,
                    technical_details TEXT,
                    failed_at TEXT NOT NULL
                )
            """)

            # Tabela de Configurações
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)
            conn.commit()

    def recover_interrupted_tasks(self) -> int:
        """
        Ao iniciar o app, tarefas que estavam em execução no fechamento abrupto
        voltam para 'Aguardando' para serem retomadas com segurança.
        """
        with self._lock, self._get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE queue_items
                SET status = 'Aguardando',
                    speed = '-',
                    eta = '-',
                    error_message = 'Retomado após reinicialização do aplicativo'
                WHERE status IN ('Preparando', 'Baixando', 'Processando', 'Cancelando')
            """)
            affected = cursor.rowcount
            conn.commit()
            return affected

    def add_queue_item(self, item: Dict[str, Any]) -> None:
        with self._lock, self._get_conn() as conn:
            conn.execute("""
                INSERT INTO queue_items (
                    id, url, title, origin_type, playlist_title, format_mode,
                    base_path, folder_name, create_subfolder, status,
                    progress, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                item['id'],
                item['url'],
                item.get('title') or item['url'],
                item.get('origin_type', 'single'),
                item.get('playlist_title', ''),
                item['format_mode'],
                item['base_path'],
                item.get('folder_name', ''),
                1 if item.get('create_subfolder', True) else 0,
                item.get('status', 'Aguardando'),
                0.0,
                item.get('created_at', datetime.now().isoformat())
            ))
            conn.commit()

    def update_queue_item(self, task_id: str, **fields) -> None:
        if not fields:
            return
        columns = ", ".join([f"{k} = ?" for k in fields.keys()])
        values = list(fields.values()) + [task_id]
        with self._lock, self._get_conn() as conn:
            conn.execute(f"UPDATE queue_items SET {columns} WHERE id = ?", values)
            conn.commit()

    def get_queue_item(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._get_conn() as conn:
            row = conn.execute("SELECT * FROM queue_items WHERE id = ?", (task_id,)).fetchone()
            return dict(row) if row else None

    def get_all_queue_items(self) -> List[Dict[str, Any]]:
        with self._lock, self._get_conn() as conn:
            rows = conn.execute("SELECT * FROM queue_items ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    def remove_queue_item(self, task_id: str) -> bool:
        with self._lock, self._get_conn() as conn:
            cur = conn.execute("DELETE FROM queue_items WHERE id = ?", (task_id,))
            conn.commit()
            return cur.rowcount > 0

    def clear_finished_queue_items(self) -> int:
        with self._lock, self._get_conn() as conn:
            cur = conn.execute("""
                DELETE FROM queue_items 
                WHERE status IN ('Concluído', 'Cancelado', 'Falhou')
            """)
            conn.commit()
            return cur.rowcount

    def has_active_duplicate(self, url: str, format_mode: str) -> bool:
        """Evita adicionar duplicatas que já estão aguardando ou em andamento."""
        with self._lock, self._get_conn() as conn:
            row = conn.execute("""
                SELECT 1 FROM queue_items
                WHERE url = ? AND format_mode = ?
                AND status IN ('Aguardando', 'Preparando', 'Baixando', 'Processando')
                LIMIT 1
            """, (url, format_mode)).fetchone()
            return row is not None

    # --- Registro Persistente de Falhas ---
    def log_failure(self, failure_data: Dict[str, Any]) -> int:
        with self._lock, self._get_conn() as conn:
            cur = conn.execute("""
                INSERT INTO failed_history (
                    task_id, url, title, origin_type, playlist_title,
                    format_mode, base_path, folder_name, create_subfolder,
                    failed_stage, user_message, technical_details, failed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                failure_data.get('task_id', ''),
                failure_data['url'],
                failure_data.get('title') or failure_data['url'],
                failure_data.get('origin_type', 'single'),
                failure_data.get('playlist_title', ''),
                failure_data.get('format_mode', 'video_audio'),
                failure_data.get('base_path', ''),
                failure_data.get('folder_name', ''),
                1 if failure_data.get('create_subfolder', True) else 0,
                failure_data.get('failed_stage', 'Download'),
                failure_data.get('user_message', 'Falha desconhecida'),
                failure_data.get('technical_details', ''),
                failure_data.get('failed_at', datetime.now().isoformat())
            ))
            conn.commit()
            return cur.lastrowid

    def get_failed_history(self) -> List[Dict[str, Any]]:
        with self._lock, self._get_conn() as conn:
            rows = conn.execute("SELECT * FROM failed_history ORDER BY id DESC").fetchall()
            return [dict(r) for r in rows]

    def get_failure_by_id(self, failure_id: int) -> Optional[Dict[str, Any]]:
        with self._lock, self._get_conn() as conn:
            row = conn.execute("SELECT * FROM failed_history WHERE id = ?", (failure_id,)).fetchone()
            return dict(row) if row else None

    def delete_failure_record(self, failure_id: int) -> bool:
        with self._lock, self._get_conn() as conn:
            cur = conn.execute("DELETE FROM failed_history WHERE id = ?", (failure_id,))
            conn.commit()
            return cur.rowcount > 0

    def clear_all_failures(self) -> int:
        with self._lock, self._get_conn() as conn:
            cur = conn.execute("DELETE FROM failed_history")
            conn.commit()
            return cur.rowcount

    # --- Configurações ---
    def get_settings(self, defaults: Dict[str, Any]) -> Dict[str, Any]:
        result = dict(defaults)
        with self._lock, self._get_conn() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            for r in rows:
                try:
                    result[r['key']] = json.loads(r['value'])
                except Exception:
                    result[r['key']] = r['value']
        return result

    def save_settings(self, settings: Dict[str, Any]) -> None:
        with self._lock, self._get_conn() as conn:
            for k, v in settings.items():
                conn.execute("""
                    INSERT INTO settings (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """, (k, json.dumps(v)))
            conn.commit()