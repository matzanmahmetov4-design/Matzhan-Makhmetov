from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
from typing import Optional, Tuple

VALID_SHARE_KINDS = ("task", "event", "subject", "plan")


class FriendsManager:
    def __init__(self, db_path: Optional[str] = None):
        if db_path is None:
            db_path = str(Path(__file__).resolve().parent / "studydesk.db")
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._init_db()

    @contextmanager
    def _connection(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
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
            conn.execute("""
                CREATE TABLE IF NOT EXISTS pinned_friends (
                    username TEXT NOT NULL COLLATE NOCASE,
                    friend_username TEXT NOT NULL COLLATE NOCASE,
                    pinned_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (username, friend_username)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS friend_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    from_username TEXT NOT NULL COLLATE NOCASE,
                    to_username TEXT NOT NULL COLLATE NOCASE,
                    body TEXT NOT NULL,
                    is_read INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS friend_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    from_username TEXT NOT NULL COLLATE NOCASE,
                    to_username TEXT NOT NULL COLLATE NOCASE,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(from_username, to_username)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS shared_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    from_username TEXT NOT NULL COLLATE NOCASE,
                    to_username TEXT NOT NULL COLLATE NOCASE,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    message TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_fr_to_status ON friend_requests(to_username, status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_fr_from_to ON friend_requests(from_username, to_username)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sh_to_status ON shared_items(to_username, status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sh_from ON shared_items(from_username)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_msg_pair ON friend_messages(from_username, to_username)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_msg_to_unread ON friend_messages(to_username, is_read)")

    def search_users(self, current_username: str, query: str = "", prefix_only: bool = True) -> list[dict]:
        me = (current_username or "").strip()
        q = (query or "").strip().lower()
        if not me or (prefix_only and not q):
            return []
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT username, full_name, avatar
                FROM users
                WHERE username != ? COLLATE NOCASE
                ORDER BY full_name COLLATE NOCASE, username COLLATE NOCASE
                """,
                (me,),
            ).fetchall()
            rel_rows = conn.execute(
                """
                SELECT from_username, to_username, status
                FROM friend_requests
                WHERE from_username = ? COLLATE NOCASE OR to_username = ? COLLATE NOCASE
                """,
                (me, me),
            ).fetchall()

        relations: dict[str, str] = {}
        me_low = me.lower()
        for r in rel_rows:
            fu = str(r["from_username"]).lower()
            tu = str(r["to_username"]).lower()
            st = str(r["status"])
            other = tu if fu == me_low else fu
            if st == "accepted":
                relations[other] = "friend"
            elif st == "pending":
                if other not in relations:
                    relations[other] = "outgoing" if fu == me_low else "incoming"

        out = []
        for row in rows:
            uname = str(row["username"])
            fname = str(row["full_name"])
            if q:
                if prefix_only:
                    name_words = fname.lower().split()
                    if not (uname.lower().startswith(q) or any(w.startswith(q) for w in name_words)):
                        continue
                else:
                    if q not in uname.lower() and q not in fname.lower():
                        continue
            out.append({
                "username": uname,
                "full_name": fname,
                "avatar": str(row["avatar"] or "initials"),
                "relation": relations.get(uname.lower(), "none"),
            })
            if prefix_only and len(out) >= 8:
                break
        return out

    def are_friends(self, u1: str, u2: str) -> bool:
        a = (u1 or "").strip()
        b = (u2 or "").strip()
        if not a or not b or a.lower() == b.lower():
            return False
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT id FROM friend_requests
                WHERE status = 'accepted'
                  AND (
                    (from_username = ? COLLATE NOCASE AND to_username = ? COLLATE NOCASE)
                    OR (from_username = ? COLLATE NOCASE AND to_username = ? COLLATE NOCASE)
                  )
                LIMIT 1
                """,
                (a, b, b, a),
            ).fetchone()
        return row is not None

    def send_request(self, from_username: str, to_username: str) -> Tuple[bool, str]:
        sender = (from_username or "").strip()
        target = (to_username or "").strip()
        if not sender or not target:
            return False, "Укажите логин пользователя."
        if sender.lower() == target.lower():
            return False, "Нельзя отправить запрос самому себе."

        try:
            with self._connection() as conn:
                user_row = conn.execute(
                    "SELECT username FROM users WHERE username = ? COLLATE NOCASE",
                    (target,),
                ).fetchone()
                if not user_row:
                    return False, f"Пользователь «{target}» не найден."
                canonical_target = str(user_row["username"])

                existing_pair = conn.execute(
                    """
                    SELECT id, from_username, to_username, status
                    FROM friend_requests
                    WHERE (from_username = ? COLLATE NOCASE AND to_username = ? COLLATE NOCASE)
                       OR (from_username = ? COLLATE NOCASE AND to_username = ? COLLATE NOCASE)
                    """,
                    (sender, canonical_target, canonical_target, sender),
                ).fetchall()

                for r in existing_pair:
                    if r["status"] == "accepted":
                        return False, "Вы уже друзья."
                    if str(r["from_username"]).lower() == canonical_target.lower() and r["status"] == "pending":
                        conn.execute(
                            "UPDATE friend_requests SET status = 'accepted' WHERE id = ?",
                            (r["id"],),
                        )
                        return True, f"Вы и {canonical_target} теперь друзья!"
                    if str(r["from_username"]).lower() == sender.lower() and r["status"] == "pending":
                        return False, "Запрос уже отправлен и ожидает ответа."

                for r in existing_pair:
                    if str(r["from_username"]).lower() == sender.lower() and r["status"] == "declined":
                        conn.execute(
                            """
                            UPDATE friend_requests
                            SET status = 'pending', created_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                            """,
                            (r["id"],),
                        )
                        return True, f"Запрос отправлен пользователю {canonical_target}."

                conn.execute(
                    """
                    INSERT INTO friend_requests (from_username, to_username, status)
                    VALUES (?, ?, 'pending')
                    """,
                    (sender, canonical_target),
                )
            return True, f"Запрос отправлен пользователю {canonical_target}."
        except sqlite3.Error as exc:
            return False, f"Ошибка базы данных: {exc}"

    def respond_request(self, request_id: int, acting_username: str, accept: bool) -> Tuple[bool, str]:
        actor = (acting_username or "").strip()
        new_status = "accepted" if accept else "declined"
        try:
            with self._connection() as conn:
                row = conn.execute(
                    """
                    SELECT id, from_username, to_username, status
                    FROM friend_requests
                    WHERE id = ?
                    """,
                    (int(request_id),),
                ).fetchone()
                if not row:
                    return False, "Запрос не найден."
                if str(row["to_username"]).lower() != actor.lower():
                    return False, "Недостаточно прав для ответа на этот запрос."
                if row["status"] != "pending":
                    return False, "На этот запрос уже дан ответ."
                conn.execute(
                    "UPDATE friend_requests SET status = ? WHERE id = ?",
                    (new_status, int(request_id)),
                )
            return True, "Запрос принят!" if accept else "Запрос отклонён."
        except sqlite3.Error as exc:
            return False, f"Ошибка базы данных: {exc}"

    def remove_friend(self, username: str, friend_username: str) -> Tuple[bool, str]:
        a = (username or "").strip()
        b = (friend_username or "").strip()
        if not a or not b:
            return False, "Не указаны пользователи."
        try:
            with self._connection() as conn:
                cur = conn.execute(
                    """
                    DELETE FROM friend_requests
                    WHERE (from_username = ? COLLATE NOCASE AND to_username = ? COLLATE NOCASE)
                       OR (from_username = ? COLLATE NOCASE AND to_username = ? COLLATE NOCASE)
                    """,
                    (a, b, b, a),
                )
                if cur.rowcount == 0:
                    return False, "Друг не найден."
                conn.execute(
                    """
                    DELETE FROM pinned_friends
                    WHERE (username = ? COLLATE NOCASE AND friend_username = ? COLLATE NOCASE)
                       OR (username = ? COLLATE NOCASE AND friend_username = ? COLLATE NOCASE)
                    """,
                    (a, b, b, a),
                )
            return True, "Пользователь удалён из друзей."
        except sqlite3.Error as exc:
            return False, f"Ошибка базы данных: {exc}"

    def list_friends(self, username: str) -> list[dict]:
        me = (username or "").strip()
        if not me:
            return []
        me_low = me.lower()
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT fr.from_username, fr.to_username,
                       uf.full_name AS from_name, ut.full_name AS to_name,
                       uf.avatar AS from_avatar, ut.avatar AS to_avatar
                FROM friend_requests fr
                LEFT JOIN users uf ON uf.username = fr.from_username COLLATE NOCASE
                LEFT JOIN users ut ON ut.username = fr.to_username COLLATE NOCASE
                WHERE fr.status = 'accepted'
                  AND (fr.from_username = ? COLLATE NOCASE OR fr.to_username = ? COLLATE NOCASE)
                ORDER BY fr.created_at DESC
                """,
                (me, me),
            ).fetchall()
            pin_rows = conn.execute(
                "SELECT friend_username FROM pinned_friends WHERE username = ? COLLATE NOCASE",
                (me,),
            ).fetchall()
            unread_rows = conn.execute(
                """
                SELECT LOWER(from_username) AS sender, COUNT(*) AS cnt
                FROM friend_messages
                WHERE to_username = ? COLLATE NOCASE AND is_read = 0
                GROUP BY LOWER(from_username)
                """,
                (me,),
            ).fetchall()

        pinned_set = {str(r["friend_username"]).lower() for r in pin_rows}
        unread_map = {str(r["sender"]): int(r["cnt"]) for r in unread_rows}
        seen = set()
        result = []
        for r in rows:
            if str(r["from_username"]).lower() == me_low:
                uname = str(r["to_username"])
                fname = str(r["to_name"] or uname)
                avatar = str(r["to_avatar"] or "initials")
            else:
                uname = str(r["from_username"])
                fname = str(r["from_name"] or uname)
                avatar = str(r["from_avatar"] or "initials")
            key = uname.lower()
            if key in seen:
                continue
            seen.add(key)
            result.append({
                "username": uname,
                "full_name": fname,
                "avatar": avatar,
                "pinned": key in pinned_set,
                "unread_messages": unread_map.get(key, 0),
            })
        result.sort(key=lambda item: (0 if item["pinned"] else 1, item["full_name"].lower(), item["username"].lower()))
        return result

    def toggle_pin_friend(self, username: str, friend_username: str) -> Tuple[bool, bool]:
        me = (username or "").strip()
        friend = (friend_username or "").strip()
        if not self.are_friends(me, friend):
            return False, False
        with self._connection() as conn:
            existing = conn.execute(
                "SELECT 1 FROM pinned_friends WHERE username = ? COLLATE NOCASE AND friend_username = ? COLLATE NOCASE",
                (me, friend),
            ).fetchone()
            if existing:
                conn.execute(
                    "DELETE FROM pinned_friends WHERE username = ? COLLATE NOCASE AND friend_username = ? COLLATE NOCASE",
                    (me, friend),
                )
                return True, False
            conn.execute(
                "INSERT INTO pinned_friends (username, friend_username) VALUES (?, ?)",
                (me, friend),
            )
            return True, True

    def send_message(self, from_username: str, to_username: str, body: str) -> Tuple[bool, str]:
        sender = (from_username or "").strip()
        target = (to_username or "").strip()
        text = (body or "").strip()
        if not text:
            return False, "Пустое сообщение."
        if not self.are_friends(sender, target):
            return False, "Писать можно только подтверждённым друзьям."
        try:
            with self._connection() as conn:
                conn.execute(
                    "INSERT INTO friend_messages (from_username, to_username, body, is_read) VALUES (?, ?, ?, 0)",
                    (sender, target, text),
                )
            return True, "Отправлено."
        except sqlite3.Error as exc:
            return False, f"Ошибка базы данных: {exc}"

    def list_messages(self, u1: str, u2: str, limit: int = 100) -> list[dict]:
        a = (u1 or "").strip()
        b = (u2 or "").strip()
        if not a or not b:
            return []
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT id, from_username, to_username, body, is_read, created_at
                FROM friend_messages
                WHERE (from_username = ? COLLATE NOCASE AND to_username = ? COLLATE NOCASE)
                   OR (from_username = ? COLLATE NOCASE AND to_username = ? COLLATE NOCASE)
                ORDER BY id DESC
                LIMIT ?
                """,
                (a, b, b, a, int(limit)),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "from_username": str(r["from_username"]),
                "to_username": str(r["to_username"]),
                "body": str(r["body"]),
                "is_read": bool(r["is_read"]),
                "created_at": str(r["created_at"] or ""),
            }
            for r in reversed(rows)
        ]

    def mark_messages_read(self, reader_username: str, friend_username: str) -> None:
        me = (reader_username or "").strip()
        friend = (friend_username or "").strip()
        if not me or not friend:
            return
        with self._connection() as conn:
            conn.execute(
                """
                UPDATE friend_messages
                SET is_read = 1
                WHERE to_username = ? COLLATE NOCASE
                  AND from_username = ? COLLATE NOCASE
                  AND is_read = 0
                """,
                (me, friend),
            )

    def list_incoming_requests(self, username: str) -> list[dict]:
        me = (username or "").strip()
        if not me:
            return []
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT fr.id, fr.from_username, fr.created_at, u.full_name, u.avatar
                FROM friend_requests fr
                LEFT JOIN users u ON u.username = fr.from_username COLLATE NOCASE
                WHERE fr.to_username = ? COLLATE NOCASE AND fr.status = 'pending'
                ORDER BY fr.created_at DESC, fr.id DESC
                """,
                (me,),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "username": str(r["from_username"]),
                "full_name": str(r["full_name"] or r["from_username"]),
                "avatar": str(r["avatar"] or "initials"),
                "created_at": str(r["created_at"] or ""),
            }
            for r in rows
        ]

    def list_outgoing_requests(self, username: str) -> list[dict]:
        me = (username or "").strip()
        if not me:
            return []
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT fr.id, fr.to_username, fr.created_at, u.full_name
                FROM friend_requests fr
                LEFT JOIN users u ON u.username = fr.to_username COLLATE NOCASE
                WHERE fr.from_username = ? COLLATE NOCASE AND fr.status = 'pending'
                ORDER BY fr.created_at DESC, fr.id DESC
                """,
                (me,),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "username": str(r["to_username"]),
                "full_name": str(r["full_name"] or r["to_username"]),
                "created_at": str(r["created_at"] or ""),
            }
            for r in rows
        ]

    def share_item(
        self,
        from_username: str,
        to_username: str,
        kind: str,
        title: str,
        payload: dict,
        message: str = "",
    ) -> Tuple[bool, str]:
        sender = (from_username or "").strip()
        target = (to_username or "").strip()
        if kind not in VALID_SHARE_KINDS:
            return False, "Неверный тип элемента."
        if not self.are_friends(sender, target):
            return False, "Делиться планами можно только с подтверждёнными друзьями."
        clean_title = (title or "").strip() or kind
        if not isinstance(payload, dict):
            return False, "Некорректные данные для отправки."
        try:
            payload_json = json.dumps(payload, ensure_ascii=False)
            with self._connection() as conn:
                conn.execute(
                    """
                    INSERT INTO shared_items (from_username, to_username, kind, title, payload_json, message, status)
                    VALUES (?, ?, ?, ?, ?, ?, 'pending')
                    """,
                    (sender, target, kind, clean_title, payload_json, (message or "").strip()),
                )
            return True, f"Отправлено другу {target}."
        except (sqlite3.Error, TypeError, ValueError) as exc:
            return False, f"Не удалось отправить: {exc}"

    @staticmethod
    def _decode_share_row(r: sqlite3.Row, peer_key: str) -> dict:
        try:
            payload = json.loads(r["payload_json"])
            if not isinstance(payload, dict):
                payload = {}
        except (ValueError, TypeError):
            payload = {}
        return {
            "id": int(r["id"]),
            "from_username": str(r["from_username"]),
            "to_username": str(r["to_username"]),
            "peer_full_name": str(r[peer_key] or ""),
            "kind": str(r["kind"]),
            "title": str(r["title"]),
            "payload": payload,
            "message": str(r["message"] or ""),
            "status": str(r["status"]),
            "created_at": str(r["created_at"] or ""),
        }

    def list_incoming_shares(self, username: str) -> list[dict]:
        me = (username or "").strip()
        if not me:
            return []
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT s.*, u.full_name AS sender_name
                FROM shared_items s
                LEFT JOIN users u ON u.username = s.from_username COLLATE NOCASE
                WHERE s.to_username = ? COLLATE NOCASE
                ORDER BY (CASE WHEN s.status = 'pending' THEN 0 ELSE 1 END), s.created_at DESC, s.id DESC
                """,
                (me,),
            ).fetchall()
        return [self._decode_share_row(r, "sender_name") for r in rows]

    def list_outgoing_shares(self, username: str) -> list[dict]:
        me = (username or "").strip()
        if not me:
            return []
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT s.*, u.full_name AS recipient_name
                FROM shared_items s
                LEFT JOIN users u ON u.username = s.to_username COLLATE NOCASE
                WHERE s.from_username = ? COLLATE NOCASE
                ORDER BY s.created_at DESC, s.id DESC
                LIMIT 30
                """,
                (me,),
            ).fetchall()
        return [self._decode_share_row(r, "recipient_name") for r in rows]

    def respond_share(
        self, share_id: int, acting_username: str, accept: bool
    ) -> Tuple[bool, str, Optional[dict]]:
        actor = (acting_username or "").strip()
        new_status = "accepted" if accept else "declined"
        try:
            with self._connection() as conn:
                row = conn.execute(
                    """
                    SELECT s.*, u.full_name AS sender_name
                    FROM shared_items s
                    LEFT JOIN users u ON u.username = s.from_username COLLATE NOCASE
                    WHERE s.id = ?
                    """,
                    (int(share_id),),
                ).fetchone()
                if not row:
                    return False, "Запись не найдена.", None
                if str(row["to_username"]).lower() != actor.lower():
                    return False, "Недостаточно прав для этого действия.", None
                if row["status"] != "pending":
                    return False, "На эту запись уже дан ответ.", None
                conn.execute(
                    "UPDATE shared_items SET status = ? WHERE id = ?",
                    (new_status, int(share_id)),
                )
                decoded = self._decode_share_row(row, "sender_name")
                decoded["status"] = new_status
            return True, "Добавлено в ваш StudyDesk!" if accept else "Отклонено.", decoded
        except sqlite3.Error as exc:
            return False, f"Ошибка базы данных: {exc}", None

    def pending_badge_count(self, username: str) -> int:
        me = (username or "").strip()
        if not me:
            return 0
        with self._connection() as conn:
            req_cnt = conn.execute(
                "SELECT COUNT(*) FROM friend_requests WHERE to_username = ? COLLATE NOCASE AND status = 'pending'",
                (me,),
            ).fetchone()[0]
            share_cnt = conn.execute(
                "SELECT COUNT(*) FROM shared_items WHERE to_username = ? COLLATE NOCASE AND status = 'pending'",
                (me,),
            ).fetchone()[0]
            msg_cnt = conn.execute(
                "SELECT COUNT(*) FROM friend_messages WHERE to_username = ? COLLATE NOCASE AND is_read = 0",
                (me,),
            ).fetchone()[0]
        return int(req_cnt) + int(share_cnt) + int(msg_cnt)
