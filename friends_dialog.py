from datetime import date, datetime, timezone
from html import escape
from typing import Callable, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from app.db.friends_manager import FriendsManager
from app.models.calendar_events import events_on
from app.ui.avatars import apply_avatar_to_label


def _plain_btn(text: str = "") -> QPushButton:
    btn = QPushButton(text)
    btn.setAutoDefault(False)
    btn.setDefault(False)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    return btn


def _format_local_time(ts_str: str) -> str:
    raw = (ts_str or "").strip()
    if not raw:
        return ""
    try:
        dt_utc = datetime.strptime(raw[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        return dt_utc.astimezone().strftime("%H:%M")
    except ValueError:
        return raw[11:16] if len(raw) >= 16 else ""


def _initials(name: str) -> str:
    parts = [p for p in (name or "").strip().split() if p]
    if not parts:
        return "SD"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[1][0]).upper()


def _theme_palette(dark: bool) -> dict:
    if dark:
        return {
            "bg": "#0F172A",
            "surface": "#111827",
            "surface_alt": "#243247",
            "border": "#64748B",
            "text": "#F8FAFC",
            "text_muted": "#94A3B8",
            "accent": "#3B82F6",
            "accent_hover": "#2563EB",
            "accent_soft": "#1E3A8A",
            "accent_soft_text": "#EFF6FF",
            "danger_bg": "#450A0A",
            "danger_text": "#FECACA",
            "danger_border": "#EF4444",
            "user_bubble": "#1D4ED8",
            "user_text": "#FFFFFF",
            "peer_bubble": "#1E293B",
            "peer_text": "#F1F5F9",
        }
    return {
        "bg": "#F4F6FB",
        "surface": "#FFFFFF",
        "surface_alt": "#F1F5F9",
        "border": "#CBD5E1",
        "text": "#0F172A",
        "text_muted": "#475569",
        "accent": "#2563EB",
        "accent_hover": "#1D4ED8",
        "accent_soft": "#EFF6FF",
        "accent_soft_text": "#1D4ED8",
        "danger_bg": "#FFFFFF",
        "danger_text": "#DC2626",
        "danger_border": "#FECACA",
        "user_bubble": "#2563EB",
        "user_text": "#FFFFFF",
        "peer_bubble": "#F1F5F9",
        "peer_text": "#0F172A",
    }


def _primary_css(p: dict) -> str:
    return f"""
        QPushButton {{
            background-color: {p['accent']};
            color: #FFFFFF;
            border: none;
            border-radius: 8px;
            padding: 6px 12px;
            font-size: 12px;
            font-weight: 700;
        }}
        QPushButton:hover {{
            background-color: {p['accent_hover']};
        }}
        QPushButton:disabled {{
            background-color: {p['border']};
            color: {p['text_muted']};
        }}
    """


def _soft_css(p: dict) -> str:
    return f"""
        QPushButton {{
            background-color: {p['surface_alt']};
            color: {p['text']};
            border: 1px solid {p['border']};
            border-radius: 8px;
            padding: 5px 10px;
            font-size: 12px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            border-color: {p['accent']};
            color: {p['accent_soft_text']};
        }}
    """


def _danger_css(p: dict) -> str:
    return f"""
        QPushButton {{
            background-color: {p['danger_bg']};
            color: {p['danger_text']};
            border: 1px solid {p['danger_border']};
            border-radius: 8px;
            padding: 5px 10px;
            font-size: 12px;
            font-weight: 700;
        }}
    """


class _ClickableFriendHeader(QFrame):
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class QuickShareDialog(QDialog):
    def __init__(
        self,
        parent: Optional[QWidget],
        friends_manager: FriendsManager,
        get_state: Callable[[], dict],
        friend_username: str,
        friend_full_name: str,
    ):
        super().__init__(parent)
        self.friends_manager = friends_manager
        self.get_state = get_state
        self.friend_username = friend_username
        self.friend_full_name = friend_full_name
        self.setMinimumWidth(420)
        self._build_ui()
        self._populate_items()

    def _state(self) -> dict:
        st = self.get_state() if callable(self.get_state) else {}
        return st if isinstance(st, dict) else {}

    def _lang(self) -> str:
        return str(self._state().get("settings", {}).get("lang", "ru"))

    def _text(self, ru: str, kz: str, en: str) -> str:
        return {"ru": ru, "kz": kz, "en": en}.get(self._lang(), ru)

    def _sub_name(self, sub_id: str) -> str:
        lang = self._lang()
        for s in self._state().get("subjects", []):
            if str(s.get("id")) == str(sub_id):
                raw = s.get("name", "")
                if isinstance(raw, dict):
                    return str(raw.get(lang) or raw.get("ru") or "")
                return str(raw)
        return self._text("Без предмета", "Пәнсіз", "No subject")

    def _build_ui(self) -> None:
        dark = bool(self._state().get("settings", {}).get("dark_theme", False))
        p = _theme_palette(dark)
        self.setWindowTitle(
            self._text(
                f"Поделиться с {self.friend_full_name}",
                f"{self.friend_full_name} доспен бөлісу",
                f"Share with {self.friend_full_name}",
            )
        )
        self.setStyleSheet(f"""
            QDialog {{ background-color: {p['bg']}; color: {p['text']}; }}
            QLabel {{ background: transparent; color: {p['text']}; }}
            QLineEdit, QComboBox {{
                background-color: {p['surface']};
                color: {p['text']};
                border: 1px solid {p['border']};
                border-radius: 9px;
                padding: 7px 10px;
                font-size: 13px;
            }}
        """)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        hdr = QLabel(f"<b>{escape(self.friend_full_name)}</b>  (@{escape(self.friend_username)})")
        hdr.setStyleSheet("font-size: 14px;")
        lay.addWidget(hdr)

        form = QFormLayout()
        form.setSpacing(10)
        self.kind_cb = QComboBox()
        for kind, label in (
            ("task", self._text("Задача", "Тапсырма", "Task")),
            ("event", self._text("Событие расписания", "Кесте оқиғасы", "Schedule Event")),
            ("subject", self._text("Предмет", "Пән", "Subject")),
            ("plan", self._text("План на сегодня", "Бүгінгі жоспар", "Today's Plan")),
        ):
            self.kind_cb.addItem(label, kind)
        self.kind_cb.currentIndexChanged.connect(lambda _: self._populate_items())

        self.item_cb = QComboBox()
        self.msg_edit = QLineEdit()
        self.msg_edit.setPlaceholderText(self._text("Комментарий (необязательно)…", "Түсініктеме (міндетті емес)…", "Optional note…"))

        form.addRow(self._text("Что отправить", "Не жіберу", "Type"), self.kind_cb)
        form.addRow(self._text("Элемент", "Элемент", "Item"), self.item_cb)
        form.addRow(self._text("Комментарий", "Түсініктеме", "Note"), self.msg_edit)
        lay.addLayout(form)

        btns = QHBoxLayout()
        btns.addStretch()
        cancel_btn = _plain_btn(self._text("Отмена", "Бас тарту", "Cancel"))
        cancel_btn.setStyleSheet(_soft_css(p))
        cancel_btn.clicked.connect(self.reject)
        self.send_btn = _plain_btn(self._text("Отправить", "Жіберу", "Send"))
        self.send_btn.setStyleSheet(_primary_css(p))
        self.send_btn.clicked.connect(self._submit)
        btns.addWidget(cancel_btn)
        btns.addWidget(self.send_btn)
        lay.addLayout(btns)

    def _populate_items(self) -> None:
        kind = self.kind_cb.currentData() or "task"
        state = self._state()
        lang = self._lang()
        self.item_cb.clear()
        if kind == "task":
            self.item_cb.setEnabled(True)
            for t in state.get("tasks", []):
                self.item_cb.addItem(f"{t.get('title', '')} ({t.get('deadline', '')})", t)
        elif kind == "event":
            self.item_cb.setEnabled(True)
            for ev in state.get("schedule", []):
                title = ev.get("title") or self._sub_name(ev.get("subject_id", ""))
                when = ev.get("date") or ev.get("day", "")
                self.item_cb.addItem(f"{title} ({when} {ev.get('time', '')})", ev)
        elif kind == "subject":
            self.item_cb.setEnabled(True)
            for s in state.get("subjects", []):
                raw = s.get("name", "")
                name = raw.get(lang) or raw.get("ru", "") if isinstance(raw, dict) else str(raw)
                self.item_cb.addItem(name, s)
        else:
            today = date.today()
            today_iso = today.isoformat()
            due_tasks = [t for t in state.get("tasks", []) if t.get("status") != "done" and t.get("deadline") == today_iso]
            evs = events_on(state.get("schedule", []), today)
            summary = self._text(
                f"Сегодня ({today:%d.%m}): задач {len(due_tasks)}, событий {len(evs)}",
                f"Бүгін ({today:%d.%m}): тапсырма {len(due_tasks)}, оқиға {len(evs)}",
                f"Today ({today:%d.%m}): {len(due_tasks)} tasks, {len(evs)} events",
            )
            self.item_cb.addItem(summary, {"tasks": due_tasks, "events": evs, "date": today_iso})
            self.item_cb.setEnabled(False)

    def _submit(self) -> None:
        me = str(self._state().get("user", {}).get("username") or "").strip()
        kind = self.kind_cb.currentData() or "task"
        payload = self.item_cb.currentData()
        if not isinstance(payload, dict):
            QMessageBox.warning(self, "StudyDesk", self._text("Нет элемента для отправки.", "Жіберетін элемент жоқ.", "No item selected."))
            return
        if kind == "plan" and not payload.get("tasks") and not payload.get("events"):
            QMessageBox.warning(
                self, "StudyDesk",
                self._text("На сегодня нет активных задач и событий.", "Бүгінге белсенді тапсырмалар мен оқиғалар жоқ.", "No active tasks or events for today."),
            )
            return
        ok, msg = self.friends_manager.share_item(
            me, self.friend_username, kind, self.item_cb.currentText(), dict(payload), self.msg_edit.text().strip()
        )
        if ok:
            self.accept()
        else:
            QMessageBox.warning(self, "StudyDesk", msg)


class FriendChatDialog(QDialog):
    def __init__(
        self,
        parent: Optional[QWidget],
        friends_manager: FriendsManager,
        get_state: Callable[[], dict],
        friend: dict,
        on_share: Optional[Callable[[dict], None]] = None,
        on_changed: Optional[Callable[[], None]] = None,
    ):
        super().__init__(parent)
        self.friends_manager = friends_manager
        self.get_state = get_state
        self.friend = dict(friend)
        self.on_share = on_share
        self.on_changed = on_changed
        self.resize(460, 540)
        self.setMinimumSize(380, 420)
        self._build_ui()
        self.refresh_theme()
        self.refresh_labels()

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(3000)
        self._poll_timer.timeout.connect(self._poll)
        self._poll_timer.start()

    def _state(self) -> dict:
        st = self.get_state() if callable(self.get_state) else {}
        return st if isinstance(st, dict) else {}

    def _me(self) -> str:
        return str(self._state().get("user", {}).get("username") or "").strip()

    def _lang(self) -> str:
        return str(self._state().get("settings", {}).get("lang", "ru"))

    def _dark(self) -> bool:
        return bool(self._state().get("settings", {}).get("dark_theme", False))

    def _text(self, ru: str, kz: str, en: str) -> str:
        return {"ru": ru, "kz": kz, "en": en}.get(self._lang(), ru)

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        hdr = QHBoxLayout()
        av = QLabel()
        fname = self.friend.get("full_name") or self.friend.get("username", "")
        apply_avatar_to_label(av, self.friend.get("avatar", "initials"), _initials(fname), 34)
        self.name_lbl = QLabel()
        self.share_btn = _plain_btn()
        self.share_btn.clicked.connect(lambda: self.on_share(self.friend) if callable(self.on_share) else None)
        hdr.addWidget(av)
        hdr.addWidget(self.name_lbl, 1)
        hdr.addWidget(self.share_btn)
        lay.addLayout(hdr)

        self.chat_view = QTextBrowser()
        self.chat_view.setOpenExternalLinks(True)
        lay.addWidget(self.chat_view, 1)

        in_row = QHBoxLayout()
        in_row.setSpacing(8)
        self.input_edit = QLineEdit()
        self.input_edit.setMinimumHeight(38)
        self.input_edit.returnPressed.connect(self._send)
        self.send_btn = _plain_btn()
        self.send_btn.setMinimumHeight(38)
        self.send_btn.clicked.connect(self._send)
        in_row.addWidget(self.input_edit, 1)
        in_row.addWidget(self.send_btn)
        lay.addLayout(in_row)

    def refresh_theme(self) -> None:
        p = _theme_palette(self._dark())
        fname = self.friend.get("full_name") or self.friend.get("username", "")
        funame = self.friend.get("username", "")
        self.setStyleSheet(f"""
            QDialog {{ background-color: {p['bg']}; color: {p['text']}; }}
            QLabel {{ background: transparent; color: {p['text']}; }}
            QTextBrowser {{
                background-color: {p['surface']};
                color: {p['text']};
                border: 1px solid {p['border']};
                border-radius: 12px;
                padding: 8px;
                font-size: 13px;
            }}
            QLineEdit {{
                background-color: {p['surface']};
                color: {p['text']};
                border: 1.5px solid {p['border']};
                border-radius: 10px;
                padding: 8px 12px;
                font-size: 13px;
            }}
            QLineEdit:focus {{ border-color: {p['accent']}; }}
        """)
        self.name_lbl.setText(
            f"<b>{escape(fname)}</b> <span style='color:{p['text_muted']};font-size:11px;'>@{escape(funame)}</span>"
        )
        self.share_btn.setStyleSheet(_soft_css(p))
        self.send_btn.setStyleSheet(_primary_css(p))
        self.refresh_messages()

    def refresh_labels(self) -> None:
        fname = self.friend.get("full_name") or self.friend.get("username", "")
        self.setWindowTitle(self._text(f"Чат · {fname}", f"Чат · {fname}", f"Chat · {fname}"))
        self.share_btn.setText(self._text("📤 Поделиться", "📤 Бөлісу", "📤 Share"))
        self.input_edit.setPlaceholderText(self._text("Напишите сообщение…", "Хабарлама жазыңыз…", "Write a message…"))
        self.send_btn.setText(self._text("Отправить", "Жіберу", "Send"))
        self.refresh_messages()

    def _poll(self) -> None:
        if self.isVisible():
            self.refresh_messages()

    def refresh_messages(self) -> None:
        me = self._me()
        friend_u = self.friend.get("username", "")
        if not me or not friend_u:
            return
        msgs = self.friends_manager.list_messages(me, friend_u)
        self.friends_manager.mark_messages_read(me, friend_u)
        p = _theme_palette(self._dark())
        if not msgs:
            empty = self._text("Напишите первое сообщение!", "Алғашқы хабарламаны жазыңыз!", "Send the first message!")
            self.chat_view.setHtml(
                f"<div style='color:{p['text_muted']};text-align:center;padding:24px;'>{escape(empty)}</div>"
            )
        else:
            blocks = []
            me_low = me.lower()
            for m in msgs:
                mine = m["from_username"].lower() == me_low
                text = escape(m["body"]).replace("\n", "<br>")
                ts = _format_local_time(m["created_at"])
                if mine:
                    blocks.append(
                        f"<table width='100%' cellspacing='0' cellpadding='0' style='margin:4px 0;'>"
                        f"<tr><td width='20%'></td>"
                        f"<td bgcolor='{p['user_bubble']}' style='color:{p['user_text']};padding:8px 11px;border-radius:10px;'>"
                        f"{text}<div style='font-size:10px;opacity:0.75;text-align:right;margin-top:2px;'>{ts}</div></td></tr></table>"
                    )
                else:
                    blocks.append(
                        f"<table width='100%' cellspacing='0' cellpadding='0' style='margin:4px 0;'>"
                        f"<tr><td bgcolor='{p['peer_bubble']}' style='color:{p['peer_text']};padding:8px 11px;border-radius:10px;'>"
                        f"{text}<div style='font-size:10px;color:{p['text_muted']};text-align:right;margin-top:2px;'>{ts}</div></td>"
                        f"<td width='20%'></td></tr></table>"
                    )
            self.chat_view.setHtml("".join(blocks))
            sb = self.chat_view.verticalScrollBar()
            sb.setValue(sb.maximum())
        if callable(self.on_changed):
            self.on_changed()

    def _send(self) -> None:
        text = self.input_edit.text().strip()
        if not text:
            return
        ok, msg = self.friends_manager.send_message(self._me(), self.friend.get("username", ""), text)
        if ok:
            self.input_edit.clear()
            self.refresh_messages()
            self.input_edit.setFocus()
        else:
            QMessageBox.warning(self, "StudyDesk", msg)

    def closeEvent(self, event) -> None:
        self._poll_timer.stop()
        super().closeEvent(event)


class FriendsDialog(QDialog):
    def __init__(
        self,
        parent: Optional[QWidget],
        friends_manager: FriendsManager,
        get_state: Callable[[], dict],
        on_accept_share: Callable[[dict], int],
        on_changed: Optional[Callable[[], None]] = None,
    ):
        super().__init__(parent)
        self.friends_manager = friends_manager
        self.get_state = get_state
        self.on_accept_share = on_accept_share
        self.on_changed = on_changed
        self._expanded_friend: Optional[str] = None
        self._chat_dialogs: dict[str, FriendChatDialog] = {}

        self.setModal(False)
        self.resize(620, 580)
        self.setMinimumSize(490, 440)
        self._build_ui()
        self.refresh_theme()
        self.refresh_labels()
        self.refresh_data()

    def _state(self) -> dict:
        st = self.get_state() if callable(self.get_state) else {}
        return st if isinstance(st, dict) else {}

    def _username(self) -> str:
        return str(self._state().get("user", {}).get("username") or "").strip()

    def _lang(self) -> str:
        return str(self._state().get("settings", {}).get("lang", "ru"))

    def _is_dark(self) -> bool:
        return bool(self._state().get("settings", {}).get("dark_theme", False))

    def _text(self, ru: str, kz: str, en: str) -> str:
        return {"ru": ru, "kz": kz, "en": en}.get(self._lang(), ru)

    def _palette(self) -> dict:
        return _theme_palette(self._is_dark())

    def _kind_label(self, kind: str) -> str:
        return {
            "task": self._text("Задача", "Тапсырма", "Task"),
            "event": self._text("Событие", "Оқиға", "Event"),
            "subject": self._text("Предмет", "Пән", "Subject"),
            "plan": self._text("План дня", "Күн жоспары", "Daily Plan"),
        }.get(kind, kind)

    def _status_label(self, status: str) -> str:
        return {
            "pending": self._text("Ожидает", "Күтуде", "Pending"),
            "accepted": self._text("Принято", "Қабылданды", "Accepted"),
            "declined": self._text("Отклонено", "Қабылданбады", "Declined"),
        }.get(status, status)

    def _clear_layout(self, layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()
            elif item.layout() is not None:
                self._clear_layout(item.layout())

    def _make_scroll_box(self) -> tuple[QScrollArea, QVBoxLayout]:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(6)
        lay.addStretch()
        sc.setWidget(inner)
        return sc, lay

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        header = QHBoxLayout()
        self.title_lbl = QLabel()
        self.title_lbl.setStyleSheet("font-size: 16px; font-weight: 800;")
        self.refresh_btn = _plain_btn()
        self.refresh_btn.clicked.connect(self.refresh_data)
        header.addWidget(self.title_lbl)
        header.addStretch()
        header.addWidget(self.refresh_btn)
        root.addLayout(header)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_friends_tab(), "")
        self.tabs.addTab(self._build_inbox_tab(), "")
        root.addWidget(self.tabs, 1)

    def _build_friends_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self.search_input = QLineEdit()
        self.search_input.setMinimumHeight(38)
        self.search_input.textChanged.connect(lambda _: self._populate_suggestions())
        self.search_input.returnPressed.connect(self._on_send_by_input)
        self.send_req_btn = _plain_btn()
        self.send_req_btn.setMinimumHeight(38)
        self.send_req_btn.clicked.connect(self._on_send_by_input)
        top_row.addWidget(self.search_input, 1)
        top_row.addWidget(self.send_req_btn)
        lay.addLayout(top_row)

        # Suggestions dropdown shown ONLY when search_input has text
        self.suggestions_box = QFrame()
        self.suggestions_box.setObjectName("suggestionsBox")
        s_lay = QVBoxLayout(self.suggestions_box)
        s_lay.setContentsMargins(6, 6, 6, 6)
        s_lay.setSpacing(4)
        self.suggestions_list_lay = s_lay
        self.suggestions_box.setVisible(False)
        lay.addWidget(self.suggestions_box)

        # Incoming requests section (hidden when empty)
        self.req_section = QFrame()
        self.req_section.setStyleSheet("background: transparent; border: none;")
        rs_lay = QVBoxLayout(self.req_section)
        rs_lay.setContentsMargins(0, 0, 0, 0)
        rs_lay.setSpacing(6)
        self.req_title = QLabel()
        self.req_title.setStyleSheet("font-size: 12px; font-weight: 700;")
        rs_lay.addWidget(self.req_title)
        self.req_list_lay = QVBoxLayout()
        self.req_list_lay.setSpacing(5)
        rs_lay.addLayout(self.req_list_lay)
        self.req_section.setVisible(False)
        lay.addWidget(self.req_section)

        self.friends_title = QLabel()
        self.friends_title.setStyleSheet("font-size: 12px; font-weight: 700;")
        lay.addWidget(self.friends_title)
        fr_sc, self.friends_list_lay = self._make_scroll_box()
        lay.addWidget(fr_sc, 1)
        return w

    def _build_inbox_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)
        self.inbox_title = QLabel()
        self.inbox_title.setStyleSheet("font-size: 12px; font-weight: 700;")
        lay.addWidget(self.inbox_title)
        in_sc, self.inbox_list_lay = self._make_scroll_box()
        lay.addWidget(in_sc, 3)

        self.outbox_title = QLabel()
        self.outbox_title.setStyleSheet("font-size: 12px; font-weight: 700;")
        lay.addWidget(self.outbox_title)
        out_sc, self.outbox_list_lay = self._make_scroll_box()
        lay.addWidget(out_sc, 1)
        return w

    def _row_frame_css(self) -> str:
        p = self._palette()
        return f"""
            QFrame#friendRow {{
                background-color: {p['surface']};
                border: 1px solid {p['border']};
                border-radius: 11px;
            }}
        """

    def refresh_theme(self) -> None:
        p = self._palette()
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {p['bg']};
                color: {p['text']};
            }}
            QLabel {{
                background: transparent;
                color: {p['text']};
            }}
            QLineEdit {{
                background-color: {p['surface']};
                color: {p['text']};
                border: 1.5px solid {p['border']};
                border-radius: 9px;
                padding: 7px 11px;
                font-size: 13px;
            }}
            QLineEdit:focus {{
                border-color: {p['accent']};
            }}
            QFrame#suggestionsBox {{
                background-color: {p['surface']};
                border: 1.5px solid {p['accent']};
                border-radius: 11px;
            }}
            QTabWidget::pane {{
                background-color: {p['surface_alt']};
                border: 1px solid {p['border']};
                border-radius: 12px;
            }}
            QTabBar::tab {{
                background-color: {p['surface']};
                color: {p['text_muted']};
                border: 1px solid {p['border']};
                border-bottom: none;
                border-top-left-radius: 8px;
                border-top-right-radius: 8px;
                padding: 7px 14px;
                margin-right: 4px;
                font-weight: 600;
            }}
            QTabBar::tab:selected {{
                background-color: {p['surface_alt']};
                color: {p['accent_soft_text']};
            }}
        """)
        self.refresh_btn.setStyleSheet(_soft_css(p))
        self.send_req_btn.setStyleSheet(_primary_css(p))
        self.refresh_data()
        for dlg in self._chat_dialogs.values():
            dlg.refresh_theme()

    def refresh_labels(self) -> None:
        self.setWindowTitle(self._text("Друзья и обмен планами", "Достар және жоспар алмасу", "Friends & Plan Sharing"))
        self.title_lbl.setText(self._text("👥 Друзья", "👥 Достар", "👥 Friends"))
        self.refresh_btn.setText(self._text("Обновить", "Жаңарту", "Refresh"))

        self.search_input.setPlaceholderText(self._text(
            "Начните вводить логин или имя друга…",
            "Достың логинін немесе есімін теріңіз…",
            "Type a username or name to search…",
        ))
        self.send_req_btn.setText(self._text("+ Запрос", "+ Сұраныс", "+ Add"))
        self.req_title.setText(self._text("Входящие запросы в друзья", "Кіріс достық сұраныстары", "Incoming Friend Requests"))
        self.friends_title.setText(self._text(
            "Мои друзья (нажмите, чтобы открыть действия)",
            "Менің достарым (әрекеттер үшін басыңыз)",
            "My Friends (click to expand actions)",
        ))
        self.inbox_title.setText(self._text("Полученные планы", "Алынған жоспарлар", "Shared with Me"))
        self.outbox_title.setText(self._text("Отправленные планы", "Жіберілген жоспарлар", "Sent Shares"))
        self._update_tab_titles()
        for dlg in self._chat_dialogs.values():
            dlg.refresh_labels()

    def _update_tab_titles(self) -> None:
        me = self._username()
        in_reqs = len(self.friends_manager.list_incoming_requests(me)) if me else 0
        unread = sum(f.get("unread_messages", 0) for f in self.friends_manager.list_friends(me)) if me else 0
        in_shares = sum(1 for s in self.friends_manager.list_incoming_shares(me) if s["status"] == "pending") if me else 0
        c0 = in_reqs + unread
        t0 = self._text("Друзья", "Достар", "Friends") + (f" ({c0})" if c0 else "")
        t1 = self._text("Входящие планы", "Кіріс жоспарлар", "Inbox") + (f" ({in_shares})" if in_shares else "")
        self.tabs.setTabText(0, t0)
        self.tabs.setTabText(1, t1)

    def _notify_changed(self) -> None:
        if callable(self.on_changed):
            self.on_changed()

    def refresh_data(self) -> None:
        self._populate_suggestions()
        self._populate_requests()
        self._populate_friends()
        self._populate_inbox()
        self._populate_outbox()
        self._update_tab_titles()

    def _make_empty_lbl(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setStyleSheet(f"color: {self._palette()['text_muted']}; font-size: 12px; padding: 8px;")
        return lbl

    def _populate_suggestions(self) -> None:
        self._clear_layout(self.suggestions_list_lay)
        query = self.search_input.text().strip()
        me = self._username()
        if not query or not me:
            self.suggestions_box.setVisible(False)
            return

        users = self.friends_manager.search_users(me, query, prefix_only=True)
        self.suggestions_box.setVisible(True)
        p = self._palette()
        if not users:
            self.suggestions_list_lay.addWidget(self._make_empty_lbl(
                self._text("Совпадений не найдено.", "Сәйкестіктер табылмады.", "No matching users.")
            ))
            return

        for u in users:
            row = QFrame()
            row.setStyleSheet("background: transparent; border: none;")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(6, 4, 6, 4)
            rl.setSpacing(8)
            av = QLabel()
            apply_avatar_to_label(av, u.get("avatar", "initials"), _initials(u["full_name"]), 28)
            lbl = QLabel(f"<b>{escape(u['full_name'])}</b>  <span style='color:{p['text_muted']};'>@{escape(u['username'])}</span>")
            rl.addWidget(av)
            rl.addWidget(lbl, 1)
            rel = u["relation"]
            if rel == "none":
                btn = _plain_btn(self._text("+ Запрос", "+ Сұраныс", "+ Add"))
                btn.setStyleSheet(_primary_css(p))
                btn.clicked.connect(lambda _, uname=u["username"]: self._send_request_to(uname))
                rl.addWidget(btn)
            else:
                tag_txt = {
                    "friend": self._text("Друг", "Дос", "Friend"),
                    "outgoing": self._text("Отправлено", "Жіберілді", "Sent"),
                    "incoming": self._text("Входящий", "Кіріс", "Incoming"),
                }.get(rel, rel)
                tag = QLabel(tag_txt)
                tag.setStyleSheet(f"color: {p['accent_soft_text']}; font-size: 11px; font-weight: 700;")
                rl.addWidget(tag)
            self.suggestions_list_lay.addWidget(row)

    def _populate_requests(self) -> None:
        self._clear_layout(self.req_list_lay)
        me = self._username()
        reqs = self.friends_manager.list_incoming_requests(me) if me else []
        if not reqs:
            self.req_section.setVisible(False)
            return

        self.req_section.setVisible(True)
        p = self._palette()
        for r in reqs:
            row = QFrame()
            row.setObjectName("friendRow")
            row.setStyleSheet(self._row_frame_css())
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 7, 10, 7)
            rl.setSpacing(8)
            av = QLabel()
            apply_avatar_to_label(av, r.get("avatar", "initials"), _initials(r["full_name"]), 30)
            lbl = QLabel(f"<b>{escape(r['full_name'])}</b>  @{escape(r['username'])}")
            rl.addWidget(av)
            rl.addWidget(lbl, 1)
            ok_btn = _plain_btn(self._text("✓ Принять", "✓ Қабылдау", "✓ Accept"))
            ok_btn.setStyleSheet(_primary_css(p))
            ok_btn.clicked.connect(lambda _, rid=r["id"]: self._respond_request(rid, True))
            no_btn = _plain_btn("✕")
            no_btn.setStyleSheet(_danger_css(p))
            no_btn.clicked.connect(lambda _, rid=r["id"]: self._respond_request(rid, False))
            rl.addWidget(ok_btn)
            rl.addWidget(no_btn)
            self.req_list_lay.addWidget(row)

    def _toggle_expand(self, username: str) -> None:
        uname_low = username.lower()
        if self._expanded_friend and self._expanded_friend.lower() == uname_low:
            self._expanded_friend = None
        else:
            self._expanded_friend = username
        self._populate_friends()

    def _populate_friends(self) -> None:
        self._clear_layout(self.friends_list_lay)
        self.friends_list_lay.addStretch()
        me = self._username()
        friends = self.friends_manager.list_friends(me) if me else []
        if not friends:
            self.friends_list_lay.insertWidget(0, self._make_empty_lbl(
                self._text(
                    "Список друзей пока пуст. Найдите друга через поиск выше!",
                    "Достар тізімі бос. Жоғарыдағы іздеу арқылы дос табыңыз!",
                    "No friends yet. Find a friend using the search bar above!",
                )
            ))
            return

        p = self._palette()
        for f in friends:
            expanded = bool(self._expanded_friend and self._expanded_friend.lower() == f["username"].lower())
            card = QFrame()
            card.setObjectName("friendRow")
            card.setStyleSheet(self._row_frame_css())
            cl = QVBoxLayout(card)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(0)

            hdr = _ClickableFriendHeader()
            hdr.setStyleSheet("background: transparent; border: none;")
            hl = QHBoxLayout(hdr)
            hl.setContentsMargins(10, 8, 10, 8)
            hl.setSpacing(10)

            av = QLabel()
            apply_avatar_to_label(av, f.get("avatar", "initials"), _initials(f["full_name"]), 34)
            pin_prefix = "📌 " if f.get("pinned") else ""
            name_lbl = QLabel(
                f"{pin_prefix}<b>{escape(f['full_name'])}</b>  "
                f"<span style='color:{p['text_muted']};font-size:11px;'>@{escape(f['username'])}</span>"
            )
            hl.addWidget(av)
            hl.addWidget(name_lbl, 1)

            unread = f.get("unread_messages", 0)
            if unread > 0:
                badge = QLabel(f"💬 {unread}")
                badge.setStyleSheet(
                    f"background-color:{p['accent']};color:#FFFFFF;border-radius:9px;"
                    "padding:2px 8px;font-size:11px;font-weight:700;"
                )
                hl.addWidget(badge)

            chev = QLabel("▴" if expanded else "▾")
            chev.setStyleSheet(f"color:{p['text_muted']};font-size:13px;font-weight:700;")
            hl.addWidget(chev)
            hdr.clicked.connect(lambda uname=f["username"]: self._toggle_expand(uname))
            cl.addWidget(hdr)

            if expanded:
                actions_bar = QFrame()
                actions_bar.setObjectName("friendActionsBar")
                actions_bar.setStyleSheet(f"""
                    QFrame#friendActionsBar {{
                        background-color: {p['surface_alt']};
                        border-top: 1px solid {p['border']};
                        border-bottom-left-radius: 10px;
                        border-bottom-right-radius: 10px;
                    }}
                """)
                al = QHBoxLayout(actions_bar)
                al.setContentsMargins(10, 7, 10, 7)
                al.setSpacing(6)

                chat_btn = _plain_btn(self._text("💬 Чат", "💬 Чат", "💬 Chat"))
                chat_btn.setStyleSheet(_primary_css(p))
                chat_btn.clicked.connect(lambda _, fd=dict(f): self._open_chat(fd))

                share_btn = _plain_btn(self._text("📤 Поделиться", "📤 Бөлісу", "📤 Share"))
                share_btn.setStyleSheet(_soft_css(p))
                share_btn.clicked.connect(lambda _, fd=dict(f): self._open_quick_share(fd))

                pin_label = (
                    self._text("📌 Открепить", "📌 Босату", "📌 Unpin")
                    if f.get("pinned")
                    else self._text("📌 Закрепить", "📌 Бекіту", "📌 Pin")
                )
                pin_btn = _plain_btn(pin_label)
                pin_btn.setStyleSheet(_soft_css(p))
                pin_btn.clicked.connect(lambda _, uname=f["username"]: self._toggle_pin(uname))

                del_btn = _plain_btn(self._text("🗑 Удалить", "🗑 Жою", "🗑 Remove"))
                del_btn.setStyleSheet(_danger_css(p))
                del_btn.clicked.connect(lambda _, uname=f["username"]: self._remove_friend(uname))

                al.addWidget(chat_btn)
                al.addWidget(share_btn)
                al.addWidget(pin_btn)
                al.addWidget(del_btn)
                al.addStretch()
                cl.addWidget(actions_bar)

            self.friends_list_lay.insertWidget(self.friends_list_lay.count() - 1, card)

    def _populate_outbox(self) -> None:
        self._clear_layout(self.outbox_list_lay)
        self.outbox_list_lay.addStretch()
        me = self._username()
        shares = self.friends_manager.list_outgoing_shares(me) if me else []
        if not shares:
            self.outbox_list_lay.insertWidget(0, self._make_empty_lbl(
                self._text("Вы ещё ничего не отправляли.", "Әзірге ештеңе жіберген жоқсыз.", "No sent shares yet.")
            ))
            return
        p = self._palette()
        for s in shares:
            row = QFrame()
            row.setObjectName("friendRow")
            row.setStyleSheet(self._row_frame_css())
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 7, 10, 7)
            info = QLabel(f"<b>{self._kind_label(s['kind'])}:</b> {escape(s['title'])}  →  @{escape(s['to_username'])}")
            info.setWordWrap(True)
            st_lbl = QLabel(self._status_label(s["status"]))
            st_lbl.setStyleSheet(f"color: {p['text_muted']}; font-size: 11px; font-weight: 700;")
            rl.addWidget(info, 1)
            rl.addWidget(st_lbl)
            self.outbox_list_lay.insertWidget(self.outbox_list_lay.count() - 1, row)

    def _populate_inbox(self) -> None:
        self._clear_layout(self.inbox_list_lay)
        self.inbox_list_lay.addStretch()
        me = self._username()
        shares = self.friends_manager.list_incoming_shares(me) if me else []
        if not shares:
            self.inbox_list_lay.insertWidget(0, self._make_empty_lbl(
                self._text("Входящих планов пока нет.", "Кіріс жоспарлар әзірге жоқ.", "No shared plans yet.")
            ))
            return
        p = self._palette()
        for s in shares:
            card = QFrame()
            card.setObjectName("friendRow")
            card.setStyleSheet(self._row_frame_css())
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 9, 12, 9)
            cl.setSpacing(4)

            top = QHBoxLayout()
            sender = s["peer_full_name"] or s["from_username"]
            hdr = QLabel(
                f"<b>{self._kind_label(s['kind'])}:</b> {escape(s['title'])}  ·  "
                f"{escape(sender)} (@{escape(s['from_username'])})"
            )
            hdr.setWordWrap(True)
            top.addWidget(hdr, 1)
            if s["status"] != "pending":
                st_lbl = QLabel(self._status_label(s["status"]))
                st_lbl.setStyleSheet(f"color: {p['text_muted']}; font-size: 11px; font-weight: 700;")
                top.addWidget(st_lbl)
            cl.addLayout(top)

            details = self._share_details(s)
            if details:
                d_lbl = QLabel(details)
                d_lbl.setWordWrap(True)
                d_lbl.setStyleSheet(f"color: {p['text_muted']}; font-size: 12px;")
                cl.addWidget(d_lbl)
            if s["message"]:
                m_lbl = QLabel(f"“{escape(s['message'])}”")
                m_lbl.setWordWrap(True)
                m_lbl.setStyleSheet(f"color: {p['accent_soft_text']}; font-size: 12px; font-style: italic;")
                cl.addWidget(m_lbl)

            if s["status"] == "pending":
                btns = QHBoxLayout()
                btns.addStretch()
                acc_btn = _plain_btn(self._text("✓ Добавить себе", "✓ Өзіме қосу", "✓ Accept & Add"))
                acc_btn.setStyleSheet(_primary_css(p))
                acc_btn.clicked.connect(lambda _, sid=s["id"]: self._respond_share(sid, True))
                dec_btn = _plain_btn(self._text("Отклонить", "Қабылдамау", "Decline"))
                dec_btn.setStyleSheet(_danger_css(p))
                dec_btn.clicked.connect(lambda _, sid=s["id"]: self._respond_share(sid, False))
                btns.addWidget(acc_btn)
                btns.addWidget(dec_btn)
                cl.addLayout(btns)

            self.inbox_list_lay.insertWidget(self.inbox_list_lay.count() - 1, card)

    def _share_details(self, share: dict) -> str:
        kind = share["kind"]
        pl = share["payload"]
        if kind == "task":
            return f"{pl.get('deadline', '')} {pl.get('time', '')} · {pl.get('priority', '')}".strip(" ·")
        if kind == "event":
            when = pl.get("date") or pl.get("day", "")
            end = f"–{pl['end_time']}" if pl.get("end_time") else ""
            room = f" · {pl['room']}" if pl.get("room") else ""
            return f"{when} {pl.get('time', '')}{end}{room}".strip()
        if kind == "subject":
            return str(pl.get("teacher") or "")
        if kind == "plan":
            return self._text(
                f"Задач: {len(pl.get('tasks', []))}, событий: {len(pl.get('events', []))}",
                f"Тапсырма: {len(pl.get('tasks', []))}, оқиға: {len(pl.get('events', []))}",
                f"Tasks: {len(pl.get('tasks', []))}, events: {len(pl.get('events', []))}",
            )
        return ""

    def _open_chat(self, friend: dict) -> None:
        key = friend["username"].lower()
        dlg = self._chat_dialogs.get(key)
        if dlg is None:
            dlg = FriendChatDialog(
                self,
                friends_manager=self.friends_manager,
                get_state=self.get_state,
                friend=friend,
                on_share=self._open_quick_share,
                on_changed=lambda: (self._update_tab_titles(), self._notify_changed()),
            )
            self._chat_dialogs[key] = dlg
        else:
            dlg.friend = dict(friend)
            dlg.refresh_theme()
            dlg.refresh_labels()
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        self._populate_friends()
        self._update_tab_titles()
        self._notify_changed()

    def _open_quick_share(self, friend: dict) -> None:
        dlg = QuickShareDialog(
            self,
            friends_manager=self.friends_manager,
            get_state=self.get_state,
            friend_username=friend["username"],
            friend_full_name=friend["full_name"],
        )
        if dlg.exec() == QDialog.Accepted:
            QMessageBox.information(
                self, "StudyDesk",
                self._text(
                    f"Отправлено другу {friend['full_name']}.",
                    f"{friend['full_name']} досыңызға жіберілді.",
                    f"Sent to {friend['full_name']}.",
                ),
            )
            self.refresh_data()
            self._notify_changed()

    def _toggle_pin(self, friend_username: str) -> None:
        ok, _ = self.friends_manager.toggle_pin_friend(self._username(), friend_username)
        if ok:
            self._populate_friends()

    def _on_send_by_input(self) -> None:
        target = self.search_input.text().strip()
        if not target:
            return
        self._send_request_to(target)

    def _send_request_to(self, target_username: str) -> None:
        ok, msg = self.friends_manager.send_request(self._username(), target_username)
        if ok:
            self.search_input.clear()
            QMessageBox.information(self, "StudyDesk", msg)
            self.refresh_data()
            self._notify_changed()
        else:
            QMessageBox.warning(self, "StudyDesk", msg)

    def _respond_request(self, request_id: int, accept: bool) -> None:
        ok, msg = self.friends_manager.respond_request(request_id, self._username(), accept)
        if not ok:
            QMessageBox.warning(self, "StudyDesk", msg)
        self.refresh_data()
        self._notify_changed()

    def _remove_friend(self, friend_username: str) -> None:
        ans = QMessageBox.question(
            self,
            "StudyDesk",
            self._text(
                f"Удалить {friend_username} из друзей?",
                f"{friend_username} қолданушысын достардан өшіру керек пе?",
                f"Remove {friend_username} from friends?",
            ),
            QMessageBox.Yes | QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return
        ok, msg = self.friends_manager.remove_friend(self._username(), friend_username)
        if not ok:
            QMessageBox.warning(self, "StudyDesk", msg)
        if self._expanded_friend and self._expanded_friend.lower() == friend_username.lower():
            self._expanded_friend = None
        chat_dlg = self._chat_dialogs.pop(friend_username.lower(), None)
        if chat_dlg is not None:
            chat_dlg.close()
        self.refresh_data()
        self._notify_changed()

    def _respond_share(self, share_id: int, accept: bool) -> None:
        ok, msg, share = self.friends_manager.respond_share(share_id, self._username(), accept)
        if not ok:
            QMessageBox.warning(self, "StudyDesk", msg)
            self.refresh_data()
            return
        if accept and share and callable(self.on_accept_share):
            added = self.on_accept_share(share)
            QMessageBox.information(
                self, "StudyDesk",
                self._text(
                    f"Добавлено элементов: {added}.",
                    f"Қосылған элементтер: {added}.",
                    f"Imported items: {added}.",
                ),
            )
        self.refresh_data()
        self._notify_changed()

    def closeEvent(self, event) -> None:
        for dlg in list(self._chat_dialogs.values()):
            dlg.close()
        self._chat_dialogs.clear()
        super().closeEvent(event)
