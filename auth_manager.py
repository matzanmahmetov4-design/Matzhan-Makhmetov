from contextlib import contextmanager
import hashlib
import hmac
import os
import sqlite3
from pathlib import Path
from typing import Optional, Tuple


class AuthManager:
    def __init__(self, db_path: Optional[str] = None):
        if db_path is None:
            db_path = str(Path(__file__).resolve().parent / "studydesk.db")
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._init_db()
        self._ensure_default_demo_user()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    @contextmanager
    def _connection(self):
        conn = self._connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    full_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    salt TEXT NOT NULL,
                    avatar TEXT NOT NULL DEFAULT 'initials',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cols = {row[1] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
            if "avatar" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN avatar TEXT NOT NULL DEFAULT 'initials'")

    @staticmethod
    def _hash_password(password: str, salt_hex: Optional[str] = None) -> Tuple[str, str]:
        if salt_hex is None:
            salt = os.urandom(16)
            salt_hex = salt.hex()
        else:
            salt = bytes.fromhex(salt_hex)

        dk = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt,
            100_000,
        )
        return dk.hex(), salt_hex

    def _ensure_default_demo_user(self) -> None:
        """Создает тестового студента при первом запуске, чтобы можно было быстро проверить вход."""
        with self._connection() as conn:
            existing = conn.execute(
                "SELECT id FROM users WHERE username = ? COLLATE NOCASE",
                ("student",),
            ).fetchone()
            if not existing:
                pw_hash, salt_hex = self._hash_password("student123")
                conn.execute(
                    """
                    INSERT INTO users (username, full_name, password_hash, salt)
                    VALUES (?, ?, ?, ?)
                    """,
                    ("student", "Тестовый Студент", pw_hash, salt_hex),
                )

    def register(
        self,
        username: str,
        full_name: str,
        password: str,
        password_confirm: str,
    ) -> Tuple[bool, str]:
        username = username.strip()
        full_name = full_name.strip()

        if len(username) < 3:
            return False, "Логин должен содержать минимум 3 символа."
        if " " in username:
            return False, "Логин не должен содержать пробелов."
        if len(full_name) < 2:
            return False, "Укажите имя или ФИО (минимум 2 символа)."
        if len(password) < 6:
            return False, "Пароль должен содержать минимум 6 символов."
        if password != password_confirm:
            return False, "Пароли не совпадают."

        pw_hash, salt_hex = self._hash_password(password)

        try:
            with self._connection() as conn:
                conn.execute(
                    """
                    INSERT INTO users (username, full_name, password_hash, salt)
                    VALUES (?, ?, ?, ?)
                    """,
                    (username, full_name, pw_hash, salt_hex),
                )
            return True, "Регистрация прошла успешно! Теперь вы можете войти."
        except sqlite3.IntegrityError:
            return False, f"Пользователь с логином «{username}» уже существует."
        except sqlite3.Error as exc:
            return False, f"Ошибка базы данных при регистрации: {exc}"

    def login(self, username: str, password: str) -> Tuple[bool, str, Optional[dict]]:
        username = username.strip()
        if not username or not password:
            return False, "Введите логин и пароль.", None

        try:
            with self._connection() as conn:
                row = conn.execute(
                    """
                    SELECT id, username, full_name, password_hash, salt, avatar
                    FROM users
                    WHERE username = ? COLLATE NOCASE
                    """,
                    (username,),
                ).fetchone()
        except sqlite3.Error as exc:
            return False, f"Ошибка базы данных при входе: {exc}", None

        if not row:
            return False, "Неверный логин или пароль.", None

        candidate_hash, _ = self._hash_password(password, row["salt"])
        if not hmac.compare_digest(candidate_hash, row["password_hash"]):
            return False, "Неверный логин или пароль.", None

        user_data = {
            "id": row["id"],
            "username": row["username"],
            "full_name": row["full_name"],
            "avatar": str(row["avatar"] or "initials"),
        }
        return True, f"Добро пожаловать, {row['full_name']}!", user_data

    def get_avatar(self, username: str) -> str:
        clean = (username or "").strip()
        if not clean:
            return "initials"
        try:
            with self._connection() as conn:
                row = conn.execute(
                    "SELECT avatar FROM users WHERE username = ? COLLATE NOCASE",
                    (clean,),
                ).fetchone()
            return str(row["avatar"] or "initials") if row else "initials"
        except sqlite3.Error:
            return "initials"

    def set_avatar(self, username: str, avatar_id: str) -> None:
        clean = (username or "").strip()
        if not clean:
            return
        try:
            with self._connection() as conn:
                conn.execute(
                    "UPDATE users SET avatar = ? WHERE username = ? COLLATE NOCASE",
                    ((avatar_id or "initials").strip(), clean),
                )
        except sqlite3.Error:
            pass

    def change_password(
        self,
        username: str,
        old_password: str,
        new_password: str,
        password_confirm: str,
    ) -> Tuple[bool, str]:
        username = (username or "").strip()
        if not username:
            return False, "Не указан логин пользователя."
        if not old_password:
            return False, "Введите текущий пароль."
        if len(new_password) < 6:
            return False, "Новый пароль должен содержать минимум 6 символов."
        if new_password != password_confirm:
            return False, "Новые пароли не совпадают."
        if new_password == old_password:
            return False, "Новый пароль должен отличаться от текущего."

        try:
            with self._connection() as conn:
                row = conn.execute(
                    """
                    SELECT id, password_hash, salt
                    FROM users
                    WHERE username = ? COLLATE NOCASE
                    """,
                    (username,),
                ).fetchone()
                if not row:
                    return False, "Пользователь не найден."
                candidate_hash, _ = self._hash_password(old_password, row["salt"])
                if not hmac.compare_digest(candidate_hash, row["password_hash"]):
                    return False, "Неверный текущий пароль."
                new_hash, new_salt = self._hash_password(new_password)
                conn.execute(
                    "UPDATE users SET password_hash = ?, salt = ? WHERE id = ?",
                    (new_hash, new_salt, row["id"]),
                )
            return True, "Пароль успешно изменён."
        except sqlite3.Error as exc:
            return False, f"Ошибка базы данных при смене пароля: {exc}"