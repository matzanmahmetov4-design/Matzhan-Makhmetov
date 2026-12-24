import json
import os
from datetime import datetime
from uuid import uuid4
from html import escape
from PySide6.QtCore import Qt, QTimer, QMimeData, QSize
from PySide6.QtGui import QColor, QFont, QIcon, QKeySequence, QPixmap, QShortcut, QDrag
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QSystemTrayIcon,
    QStyle,
)
from app.db import default_state, load_data, save_data
from app.db.auth_manager import AuthManager
from app.db.friends_manager import FriendsManager
from app.db.storage import load_user_state, save_user_state, empty_state, resolve_task_photo
from app.models import tr
from app.models.calendar_events import DAYS, as_date, conflict, events_on
from app.ui.ai_assistant_dialog import AIAssistantDialog
from app.ui.avatars import AvatarPickerDialog, apply_avatar_to_label
from app.ui.friends_dialog import FriendsDialog
from app.ui.dashboard_view import DashboardView
from app.ui.login_dialog import LoginDialog
from app.ui.schedule_dialog import ScheduleDialog
from app.ui.schedule_view import ScheduleView
from app.ui.subject_dialog import SubjectDialog
from app.ui.subject_form import SubjectForm
from app.ui.task_dialog import PhotoViewerDialog, TaskDialog
from styles import load_stylesheet


_TASK_MIME = "application/x-studydesk-task-id"


class _DraggableTaskCard(QFrame):
    def __init__(self, task_id: str, parent=None):
        super().__init__(parent)
        self.task_id = task_id
        self._drag_start = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            self._drag_start is not None
            and (event.buttons() & Qt.MouseButton.LeftButton)
            and (event.position().toPoint() - self._drag_start).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            drag = QDrag(self)
            mime = QMimeData()
            mime.setData(_TASK_MIME, self.task_id.encode("utf-8"))
            drag.setMimeData(mime)
            drag.setPixmap(self.grab())
            self._drag_start = None
            drag.exec(Qt.DropAction.MoveAction)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_start = None
        super().mouseReleaseEvent(event)


class _KanbanColumnFrame(QFrame):
    def __init__(self, status: str, on_drop_task, parent=None):
        super().__init__(parent)
        self.status = status
        self.on_drop_task = on_drop_task
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(_TASK_MIME):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(_TASK_MIME):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        if event.mimeData().hasFormat(_TASK_MIME):
            task_id = bytes(event.mimeData().data(_TASK_MIME)).decode("utf-8")
            if task_id and callable(self.on_drop_task):
                self.on_drop_task(task_id, self.status)
            event.acceptProposedAction()
        else:
            event.ignore()


def _safe_font(family: str = "Segoe UI", size: int = 12, bold: bool = False) -> QFont:
    f = QFont(family)
    f.setPointSize(max(9, int(size)))
    f.setBold(bold)
    return f


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.state = load_data()
        if not isinstance(self.state, dict):
            self.state = default_state()

        self.state["is_authenticated"] = False
        self.state.setdefault("user", {"name": "", "group": "", "email": "", "username": ""})
        self.state.setdefault(
            "settings",
            {
                "lang": "ru",
                "dark_theme": False,
                "remind_24h": True,
                "remind_day": True,
                "remind_1h": True,
                "auto_focus": False,
            },
        )
        self.state.setdefault("subjects", [])
        self.state.setdefault("tasks", [])
        self.state.setdefault("schedule", [])
        self.state.setdefault("week_index", 0)

        self._normalize_user_from_state()

        self.resize(1320, 840)
        self.lang_buttons = {}
        self._ai_dialog = None
        self._friends_dialog = None
        self._thumb_cache: dict[tuple[str, float], QPixmap] = {}
        self._undo_stack: list[tuple[str, object]] = []
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)
        self._search_timer.timeout.connect(self._on_search_timeout)
        self._build_ui()
        self.friends_manager = FriendsManager(db_path=self.login_page.auth.db_path)
        self._setup_shortcuts()
        self._sync_profile_fields_from_state()
        self.apply_theme()
        self.refresh_all()
        self._reminded = set()
        self._tray = QSystemTrayIcon(self.style().standardIcon(QStyle.SP_ComputerIcon), self)
        self._tray.setToolTip("StudyDesk")
        self._tray_menu = QMenu(self)
        self._tray_open_act = self._tray_menu.addAction("Открыть StudyDesk", self._restore_from_tray)
        self._tray_new_task_act = self._tray_menu.addAction("+ Новая задача", self._tray_new_task)
        self._tray_ai_act = self._tray_menu.addAction("✦ ИИ-ассистент", self._tray_open_ai)
        self._tray_menu.addSeparator()
        self._tray_exit_act = self._tray_menu.addAction("Выход", self.close)
        self._tray.setContextMenu(self._tray_menu)
        self._tray.activated.connect(self._on_tray_activated)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self._tray.show()
        self.reminder_timer = QTimer(self)
        self.reminder_timer.timeout.connect(self.check_reminders)
        self.reminder_timer.start(30000)

        if self.state.get("is_authenticated"):
            self.root_stack.setCurrentWidget(self.app_page)
        else:
            self.root_stack.setCurrentWidget(self.login_page)

    def is_dark(self) -> bool:
        return bool(self.state.get("settings", {}).get("dark_theme", False))

    def _palette(self) -> dict:
        if self.is_dark():
            return {
                "surface": "#111827",
                "surface_alt": "#1E293B",
                "card_bg": "rgba(17, 24, 39, 0.94)",
                "card_hover": "#162033",
                "border": "#334155",
                "border_soft": "#263244",
                "border_hover": "#60A5FA",
                "text": "#F8FAFC",
                "text_muted": "#94A3B8",
                "accent": "#3B82F6",
                "accent_hover": "#2563EB",
                "accent_soft_bg": "#1E3A8A",
                "accent_soft_hover": "#1D4ED8",
                "accent_soft_text": "#EFF6FF",
                "accent_soft_border": "#60A5FA",
                "danger_bg": "#450A0A",
                "danger_hover": "#7F1D1D",
                "danger_text": "#FECACA",
                "danger_border": "#EF4444",
                "btn_bg": "#243247",
                "btn_hover": "#334155",
                "btn_border": "#64748B",
                "bar_bg": "rgba(148, 163, 184, 0.22)",
            }
        return {
            "surface": "#FFFFFF",
            "surface_alt": "#F8FAFC",
            "card_bg": "rgba(255, 255, 255, 0.92)",
            "card_hover": "#FFFFFF",
            "border": "#CBD5E1",
            "border_soft": "#E2E8F0",
            "border_hover": "#93C5FD",
            "text": "#0F172A",
            "text_muted": "#475569",
            "accent": "#2563EB",
            "accent_hover": "#1D4ED8",
            "accent_soft_bg": "#EFF6FF",
            "accent_soft_hover": "#DBEAFE",
            "accent_soft_text": "#1D4ED8",
            "accent_soft_border": "#BFDBFE",
            "danger_bg": "#FFFFFF",
            "danger_hover": "#FEF2F2",
            "danger_text": "#DC2626",
            "danger_border": "#FECACA",
            "btn_bg": "#FFFFFF",
            "btn_hover": "#F1F5F9",
            "btn_border": "#CBD5E1",
            "bar_bg": "rgba(148, 163, 184, 0.25)",
        }

    def _normalize_user_from_state(self):
        user = self.state.get("user")
        if not isinstance(user, dict):
            user = {}

        reg_sources = []
        for key in ("registration", "registered_user", "auth_user", "account", "profile"):
            src = self.state.get(key)
            if isinstance(src, dict):
                reg_sources.append(src)
        reg_sources.append(user)

        def pick(*keys: str) -> str:
            for src in reg_sources:
                for k in keys:
                    val = src.get(k)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
            for k in keys:
                val = self.state.get(k)
                if isinstance(val, str) and val.strip():
                    return val.strip()
            return ""

        name = pick("name", "full_name", "fio", "username", "student_name")
        group = pick("group", "student_group", "group_name", "grp")
        email = pick("email", "mail", "login", "e_mail")
        username = pick("username", "login")

        user["name"] = name
        user["group"] = group
        user["email"] = email
        user["username"] = username
        user["avatar"] = str(user.get("avatar") or "initials").strip() or "initials"
        self.state["user"] = user

    def _sync_profile_fields_from_state(self):
        self._normalize_user_from_state()
        u = self.state.get("user", {})
        if hasattr(self, "p_name"):
            self.p_name.blockSignals(True)
            self.p_name.setText(u.get("name", ""))
            self.p_name.blockSignals(False)
        if hasattr(self, "p_group"):
            self.p_group.blockSignals(True)
            self.p_group.setText(u.get("group", ""))
            self.p_group.blockSignals(False)
        if hasattr(self, "p_email"):
            self.p_email.blockSignals(True)
            self.p_email.setText(u.get("email", ""))
            self.p_email.blockSignals(False)
        self._sync_profile_preview()
        for attr, key in [("dark_chk", "dark_theme"), ("rem24_chk", "remind_24h"),
                          ("remday_chk", "remind_day"), ("rem1h_chk", "remind_1h"),
                          ("autofocus_chk", "auto_focus")]:
            if hasattr(self, attr):
                checkbox = getattr(self, attr)
                checkbox.blockSignals(True)
                checkbox.setChecked(bool(self.state["settings"].get(key)))
                checkbox.blockSignals(False)
        if hasattr(self, "lang_combo"):
            self.lang_combo.blockSignals(True)
            self.lang_combo.setCurrentIndex(max(0, self.lang_combo.findData(self.lang())))
            self.lang_combo.blockSignals(False)

    def _save_safe(self):
        try:
            user = self.state.get("user") if isinstance(self.state.get("user"), dict) else {}
            if self.state.get("is_authenticated") and str(user.get("username") or "").strip():
                save_user_state(self.state)
            else:
                save_data(empty_state(settings=self.state.get("settings")))
        except Exception as exc:
            msg = {
                "kz": f"Деректерді сақтау мүмкін болмады:\n{exc}",
                "en": f"Failed to save data:\n{exc}",
            }.get(self.lang(), f"Не удалось сохранить данные:\n{exc}")
            QMessageBox.warning(self, "StudyDesk", msg)

    def lang(self) -> str:
        return self.state.get("settings", {}).get("lang", "ru")

    def sub_name(self, sub: dict) -> str:
        val = sub.get("name", "")
        if isinstance(val, dict):
            return val.get(self.lang(), val.get("ru", ""))
        return str(val)

    def sub_short(self, sub: dict) -> str:
        val = sub.get("short", sub.get("name", ""))
        if isinstance(val, dict):
            return val.get(self.lang(), val.get("ru", ""))
        return str(val)

    def find_subject(self, sub_id: str) -> dict:
        for s in self.state.get("subjects", []):
            if s.get("id") == sub_id:
                return s
        return {
            "id": "unknown",
            "name": "—",
            "short": "—",
            "teacher": "—",
            "color": "#2563EB",
            "grades": [],
            "materials": [],
            "notes": "",
        }

    def _add_card_shadow(self, widget: QWidget, blur: int = 24, y_offset: int = 6, alpha: int = 18):
        eff = QGraphicsDropShadowEffect(widget)
        eff.setBlurRadius(blur)
        eff.setOffset(0, y_offset)
        eff.setColor(QColor(0, 0, 0, 55 if self.is_dark() else alpha))
        widget.setGraphicsEffect(eff)

    def _apply_dynamic_styles(self):
        p = self._palette()

        if hasattr(self, "search_edit"):
            self.search_edit.setStyleSheet(f"""
                QLineEdit {{
                    background-color: {p['surface']};
                    color: {p['text']};
                    border: 1.5px solid {p['border']};
                    border-radius: 12px;
                    padding: 7px 14px;
                    font-size: 13px;
                }}
                QLineEdit:focus {{
                    border: 1.5px solid {p['accent']};
                }}
            """)

        soft_sb_css = f"""
            QPushButton {{
                background-color: {p['accent_soft_bg']};
                color: {p['accent_soft_text']};
                border: 1px solid {p['accent_soft_border']};
                border-radius: 10px;
                font-size: 12px;
                font-weight: 700;
                padding: 6px 12px;
            }}
            QPushButton:hover {{
                background-color: {p['accent_soft_hover']};
            }}
        """
        for attr in ("sb_quick_task_btn", "sb_ai_btn", "sb_friends_btn"):
            if hasattr(self, attr):
                getattr(self, attr).setStyleSheet(soft_sb_css)

        if hasattr(self, "f_sub"):
            self.f_sub.setStyleSheet(f"""
                QComboBox {{
                    background-color: {p['surface']};
                    color: {p['text']};
                    border: 1px solid {p['border']};
                    border-radius: 10px;
                    padding: 8px 12px;
                    font-size: 13px;
                    font-weight: 600;
                }}
                QComboBox:hover {{
                    border-color: {p['border_hover']};
                }}
                QComboBox::drop-down {{
                    border: none;
                    width: 24px;
                }}
                QComboBox QAbstractItemView {{
                    background-color: {p['surface']};
                    color: {p['text']};
                    border: 1px solid {p['border']};
                    border-radius: 10px;
                    padding: 4px;
                    selection-background-color: {p['accent_soft_hover']};
                    selection-color: {p['text']};
                    outline: none;
                }}
            """)

        for btn_attr in ("tasks_new_btn", "add_sub_btn"):
            if hasattr(self, btn_attr):
                getattr(self, btn_attr).setStyleSheet(f"""
                    QPushButton {{
                        background-color: {p['accent']};
                        color: #FFFFFF;
                        border: none;
                        border-radius: 10px;
                        padding: 9px 18px;
                        font-size: 13px;
                        font-weight: 700;
                    }}
                    QPushButton:hover {{
                        background-color: {p['accent_hover']};
                    }}
                """)

        if hasattr(self, "subjects_summary_lbl"):
            self.subjects_summary_lbl.setStyleSheet(
                f"color: {p['text']}; font-size: 13px; font-weight: 700; background: transparent; border: none;"
            )

        for obj_name in ("tasksTopCard", "subjectsTopCard", "settingsProfileCard", "settingsAppCard"):
            card = self.findChild(QFrame, obj_name)
            if card is not None:
                card.setStyleSheet(f"""
                    QFrame#{obj_name} {{
                        background-color: {p['card_bg']};
                        border: 1.5px solid {p['border']};
                        border-radius: 18px;
                    }}
                """)

        for status in ("todo", "inprogress", "done"):
            col = self.findChild(QFrame, f"kanbanCol_{status}")
            if col is not None:
                col.setStyleSheet(f"""
                    QFrame#kanbanCol_{status} {{
                        background-color: {p['card_bg']};
                        border: 1.5px solid {p['border']};
                        border-radius: 18px;
                    }}
                """)
            if hasattr(self, "col_headers") and status in self.col_headers:
                self.col_headers[status].setStyleSheet(
                    f"color: {p['text']}; background: transparent; border: none;"
                )

        if hasattr(self, "prof_title"):
            self.prof_title.setStyleSheet(f"color: {p['text']}; background: transparent; border: none;")
        if hasattr(self, "app_title"):
            self.app_title.setStyleSheet(f"color: {p['text']}; background: transparent; border: none;")

        lbl_css = f"color: {p['text_muted']}; font-size: 12px; font-weight: 700; background: transparent; border: none;"
        sec_lbl_css = f"color: {p['text']}; font-size: 12px; font-weight: 800; background: transparent; border: none;"
        field_css = f"""
            QLineEdit {{
                background-color: {p['surface_alt']};
                color: {p['text']};
                border: 1px solid {p['border']};
                border-radius: 10px;
                padding: 9px 12px;
                font-size: 13px;
            }}
            QLineEdit:focus {{
                border: 1.5px solid {p['accent']};
                background-color: {p['surface']};
            }}
        """

        for attr in ("p_name_lbl", "p_group_lbl", "p_email_lbl", "lang_lbl"):
            if hasattr(self, attr):
                getattr(self, attr).setStyleSheet(lbl_css)

        for attr in ("p_name", "p_group", "p_email"):
            if hasattr(self, attr):
                getattr(self, attr).setStyleSheet(field_css)

        for attr in ("settings_preview_box", "settings_account_box", "settings_data_box"):
            if hasattr(self, attr):
                getattr(self, attr).setStyleSheet(f"""
                    QFrame {{
                        background-color: {p['surface_alt']};
                        border: 1px solid {p['border_soft']};
                        border-radius: 12px;
                    }}
                """)

        for attr in ("settings_acc_title", "settings_data_title"):
            if hasattr(self, attr):
                getattr(self, attr).setStyleSheet(sec_lbl_css)

        if hasattr(self, "settings_stats_lbl"):
            self.settings_stats_lbl.setStyleSheet(
                f"color: {p['text_muted']}; font-size: 12px; background: transparent; border: none;"
            )

        if hasattr(self, "settings_logout_btn"):
            self.settings_logout_btn.setStyleSheet(f"""
                QPushButton {{
                    background-color: {p['danger_bg']};
                    color: {p['danger_text']};
                    border: 1px solid {p['danger_border']};
                    border-radius: 8px;
                    padding: 7px 12px;
                    font-size: 12px;
                    font-weight: 700;
                }}
                QPushButton:hover {{
                    background-color: {p['danger_hover']};
                }}
            """)

        if hasattr(self, "save_prof_btn"):
            self.save_prof_btn.setStyleSheet(f"""
                QPushButton {{
                    background-color: {p['accent']};
                    color: #FFFFFF;
                    border: none;
                    border-radius: 10px;
                    padding: 10px 18px;
                    font-size: 13px;
                    font-weight: 700;
                }}
                QPushButton:hover {{
                    background-color: {p['accent_hover']};
                }}
            """)

        if hasattr(self, "lang_combo"):
            self.lang_combo.setStyleSheet(f"""
                QComboBox {{
                    background-color: {p['surface_alt']};
                    color: {p['text']};
                    border: 1px solid {p['border']};
                    border-radius: 10px;
                    padding: 8px 12px;
                    font-size: 13px;
                    font-weight: 600;
                }}
                QComboBox:hover {{
                    border-color: {p['border_hover']};
                }}
                QComboBox::drop-down {{
                    border: none;
                    width: 24px;
                }}
                QComboBox QAbstractItemView {{
                    background-color: {p['surface']};
                    color: {p['text']};
                    border: 1px solid {p['border']};
                    border-radius: 10px;
                    padding: 4px;
                    selection-background-color: {p['accent_soft_hover']};
                    selection-color: {p['text']};
                    outline: none;
                }}
            """)

        chk_css = f"""
            QCheckBox {{
                color: {p['text']};
                font-size: 13px;
                font-weight: 600;
                spacing: 8px;
                padding: 5px 4px;
                background: transparent;
            }}
            QCheckBox::indicator {{
                width: 18px;
                height: 18px;
                border-radius: 5px;
                border: 1.5px solid {p['border']};
                background-color: {p['surface_alt']};
            }}
            QCheckBox::indicator:checked {{
                background-color: {p['accent']};
                border-color: {p['accent']};
            }}
        """
        for attr in ("dark_chk", "rem24_chk", "remday_chk", "rem1h_chk", "autofocus_chk"):
            if hasattr(self, attr):
                getattr(self, attr).setStyleSheet(chk_css)

        neutral_btn_css = f"""
            QPushButton {{
                background-color: {p['btn_bg']};
                color: {p['text']};
                border: 1px solid {p['btn_border']};
                border-radius: 10px;
                padding: 8px 14px;
                font-size: 12px;
                font-weight: 700;
            }}
            QPushButton:hover {{
                background-color: {p['btn_hover']};
                border-color: {p['accent_soft_border']};
            }}
        """
        for attr in ("clear_done_btn", "change_pass_btn", "export_backup_btn", "import_backup_btn", "choose_avatar_btn", "theme_toggle_btn"):
            if hasattr(self, attr):
                getattr(self, attr).setStyleSheet(neutral_btn_css)

        if hasattr(self, "reset_btn"):
            self.reset_btn.setStyleSheet(f"""
                QPushButton {{
                    background-color: {p['accent_soft_bg']};
                    color: {p['accent_soft_text']};
                    border: 1px solid {p['accent_soft_border']};
                    border-radius: 10px;
                    padding: 9px 14px;
                    font-size: 12px;
                    font-weight: 700;
                }}
                QPushButton:hover {{
                    background-color: {p['accent_soft_hover']};
                }}
            """)

    def apply_theme(self):
        dark = self.is_dark()
        self.setStyleSheet(load_stylesheet(dark))
        self._apply_dynamic_styles()
        if hasattr(self, "dashboard_view"):
            self.dashboard_view.refresh_theme()
        if getattr(self, "_ai_dialog", None) is not None:
            self._ai_dialog.refresh_theme()
        if getattr(self, "_friends_dialog", None) is not None:
            self._friends_dialog.refresh_theme()
        self.refresh_nav_styles()

    def refresh_nav_styles(self):
        cur_idx = self.pages.currentIndex() if hasattr(self, "pages") else 0
        for _, (idx, btn) in self.nav_buttons.items():
            btn.setProperty("class", "nav-btn-active" if idx == cur_idx else "nav-btn")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        lang = self.lang()
        for code, btn in self.lang_buttons.items():
            btn.setProperty("class", "lang-btn-active" if code == lang else "lang-btn")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def switch_page(self, idx: int):
        self.pages.setCurrentIndex(idx)
        self.refresh_nav_styles()
        if idx == 0:
            self.refresh_dashboard()
        elif idx == 1:
            self.refresh_schedule()
        elif idx == 2:
            self.refresh_tasks()
        elif idx == 3:
            self.refresh_subjects()
        elif idx == 4:
            self._sync_profile_fields_from_state()
            self._refresh_settings_stats()

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
            elif item.layout():
                self._clear_layout(item.layout())

    def _make_initials(self, name: str) -> str:
        parts = [p for p in (name or "").strip().split() if p]
        if not parts:
            return "SD"
        if len(parts) == 1:
            return parts[0][:2].upper()
        return (parts[0][0] + parts[1][0]).upper()

    def _search_query(self) -> str:
        if hasattr(self, "search_edit") and self.search_edit is not None:
            return self.search_edit.text().strip().lower()
        return ""

    def _clear_search(self):
        if hasattr(self, "search_edit") and self.search_edit is not None:
            self.search_edit.clear()

    def _build_ui(self):
        self.root_stack = QStackedWidget()
        self.setCentralWidget(self.root_stack)

        self.login_page = LoginDialog(
            on_auth_success=self._on_auth_success,
            on_change_lang=self.change_lang,
            state=self.state,
        )
        self.app_page = self._build_app_page()

        self.root_stack.addWidget(self.login_page)
        self.root_stack.addWidget(self.app_page)

    def start_fresh_workspace(self):
        self.state["subjects"] = []
        self.state["tasks"] = []
        self.state["schedule"] = []
        self.state["week_index"] = 0
        self._save_safe()
        self.refresh_all()

    def _on_auth_success(self):
        lp_state = (
            self.login_page.state
            if hasattr(self.login_page, "state") and isinstance(self.login_page.state, dict)
            else {}
        )
        lp_user = lp_state.get("user") if isinstance(lp_state.get("user"), dict) else {}
        username = str(lp_user.get("username") or "").strip()
        is_new = bool(lp_state.get("is_new_registration") or lp_user.get("is_new"))

        cur_settings = dict(self.state.get("settings") or {})
        fresh_state = load_user_state(username=username, is_new=is_new, user_info=lp_user)
        if is_new:
            fresh_state["settings"] = {**fresh_state.get("settings", {}), **cur_settings}

        self.state.clear()
        self.state.update(fresh_state)
        self.state["is_authenticated"] = True
        if username and hasattr(self.login_page, "auth"):
            cur_av = str(self.state.get("user", {}).get("avatar") or "initials").strip() or "initials"
            db_av = self.login_page.auth.get_avatar(username)
            if cur_av == "initials" and db_av != "initials":
                self.state["user"]["avatar"] = db_av
            elif cur_av != "initials" and db_av != cur_av:
                self.login_page.auth.set_avatar(username, cur_av)
        self._undo_stack.clear()
        self.search_edit.clear()
        self._search_timer.stop()
        if hasattr(self, "schedule_view"):
            self.schedule_view.set_date(datetime.now().date())
            self.schedule_view._view_mode = "week"
            self.schedule_view.subject_filter.setCurrentIndex(0)

        if hasattr(self, "dashboard_view"):
            self.dashboard_view.state = self.state
        if hasattr(self, "schedule_view"):
            self.schedule_view.state = self.state

        self._sync_profile_fields_from_state()
        self.apply_theme()
        self.refresh_all()
        self.switch_page(2 if self.state["settings"].get("auto_focus") else 0)
        self.root_stack.setCurrentWidget(self.app_page)

    def _do_logout(self):
        self._save_safe()
        if getattr(self, "_ai_dialog", None) is not None:
            self._ai_dialog.reset_session()
            self._ai_dialog.close()
            self._ai_dialog = None
        if getattr(self, "_friends_dialog", None) is not None:
            self._friends_dialog.close()
            self._friends_dialog = None
        self._undo_stack.clear()
        self._search_timer.stop()
        self.state["is_authenticated"] = False
        self.state["user"] = {"name": "", "group": "", "email": "", "username": ""}
        if hasattr(self, "p_name"):
            self.p_name.clear()
        if hasattr(self, "p_group"):
            self.p_group.clear()
        if hasattr(self, "p_email"):
            self.p_email.clear()
        self._sync_profile_preview()
        if hasattr(self.login_page, "reset_fields"):
            self.login_page.reset_fields()
        if hasattr(self.login_page, "refresh_labels"):
            self.login_page.refresh_labels()
        self.refresh_labels()
        self.root_stack.setCurrentWidget(self.login_page)

    def _build_app_page(self) -> QWidget:
        page = QWidget()
        main_layout = QHBoxLayout(page)
        main_layout.setContentsMargins(14, 14, 14, 14)
        main_layout.setSpacing(14)

        sidebar = QFrame()
        sidebar.setProperty("class", "card")
        sidebar.setFixedWidth(240)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(14, 16, 14, 16)
        sb_lay.setSpacing(8)

        brand_row = QHBoxLayout()
        brand_dot = QFrame()
        brand_dot.setFixedSize(10, 10)
        brand_dot.setStyleSheet("background-color: #2563EB; border-radius: 5px;")
        brand = QLabel("StudyDesk")
        brand.setFont(_safe_font("Segoe UI", 18, bold=True))
        brand_row.addWidget(brand_dot)
        brand_row.addWidget(brand)
        brand_row.addStretch()
        sb_lay.addLayout(brand_row)
        sb_lay.addSpacing(4)

        self.nav_buttons = {}
        nav_keys = [
            ("dashboard", "nav_dashboard"),
            ("schedule", "nav_schedule"),
            ("tasks", "nav_tasks"),
            ("subjects", "nav_subjects"),
            ("settings", "nav_settings"),
        ]
        for idx, (key, _) in enumerate(nav_keys):
            btn = QPushButton()
            btn.setProperty("class", "nav-btn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, i=idx: self.switch_page(i))
            sb_lay.addWidget(btn)
            self.nav_buttons[key] = (idx, btn)

        sb_lay.addSpacing(4)

        self.sb_quick_task_btn = QPushButton("+ Новая задача")
        self.sb_quick_task_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sb_quick_task_btn.setMinimumHeight(36)
        self.sb_quick_task_btn.clicked.connect(self.open_new_task)
        sb_lay.addWidget(self.sb_quick_task_btn)

        self.sb_ai_btn = QPushButton("✦ ИИ-ассистент")
        self.sb_ai_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sb_ai_btn.setMinimumHeight(36)
        self.sb_ai_btn.clicked.connect(self.open_ai_assistant)
        sb_lay.addWidget(self.sb_ai_btn)

        self.sb_friends_btn = QPushButton("👥 Друзья")
        self.sb_friends_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sb_friends_btn.setMinimumHeight(36)
        self.sb_friends_btn.clicked.connect(self.open_friends_dialog)
        sb_lay.addWidget(self.sb_friends_btn)

        sb_lay.addSpacing(8)

        focus_box = QFrame()
        focus_box.setProperty("class", "subcard")
        f_lay = QVBoxLayout(focus_box)
        f_lay.setContentsMargins(12, 10, 12, 10)
        f_lay.setSpacing(6)

        f_top = QHBoxLayout()
        self.sb_focus_title = QLabel("Фокус дня")
        self.sb_focus_title.setStyleSheet("font-size: 11px; font-weight: 700;")
        self.sb_focus_count = QLabel("0/0")
        self.sb_focus_count.setStyleSheet("font-size: 11px; font-weight: 800; color: #3B82F6;")
        f_top.addWidget(self.sb_focus_title)
        f_top.addStretch()
        f_top.addWidget(self.sb_focus_count)
        f_lay.addLayout(f_top)

        self.sb_progress = QProgressBar()
        self.sb_progress.setRange(0, 100)
        self.sb_progress.setValue(0)
        self.sb_progress.setTextVisible(False)
        self.sb_progress.setFixedHeight(7)
        self.sb_progress.setStyleSheet("""
            QProgressBar {
                background-color: rgba(148, 163, 184, 0.25);
                border: none;
                border-radius: 3px;
            }
            QProgressBar::chunk {
                background-color: #2563EB;
                border-radius: 3px;
            }
        """)
        f_lay.addWidget(self.sb_progress)

        self.sb_focus_sub = QLabel("Все задачи под контролем")
        self.sb_focus_sub.setWordWrap(True)
        self.sb_focus_sub.setStyleSheet("font-size: 11px; opacity: 0.78;")
        f_lay.addWidget(self.sb_focus_sub)
        sb_lay.addWidget(focus_box)

        sb_lay.addStretch()

        user_box = QFrame()
        user_box.setProperty("class", "subcard")
        u_lay = QHBoxLayout(user_box)
        u_lay.setContentsMargins(10, 8, 10, 8)
        u_lay.setSpacing(10)

        self.sb_avatar_lbl = QLabel("SD")
        self.sb_avatar_lbl.setFixedSize(34, 34)
        self.sb_avatar_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sb_avatar_lbl.setStyleSheet("""
            background-color: #2563EB;
            color: #FFFFFF;
            border-radius: 17px;
            font-size: 12px;
            font-weight: 800;
        """)

        self.sb_user_lbl = QLabel()
        self.sb_user_lbl.setWordWrap(True)

        u_lay.addWidget(self.sb_avatar_lbl)
        u_lay.addWidget(self.sb_user_lbl, 1)
        sb_lay.addWidget(user_box)

        self.logout_btn = QPushButton()
        self.logout_btn.setProperty("class", "nav-btn")
        self.logout_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.logout_btn.clicked.connect(self._do_logout)
        sb_lay.addWidget(self.logout_btn)

        main_layout.addWidget(sidebar)

        right_lay = QVBoxLayout()
        right_lay.setSpacing(12)

        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)
        self.search_edit = QLineEdit()
        self.search_edit.setMinimumHeight(38)
        self.search_edit.textChanged.connect(lambda _: self._search_timer.start())
        top_bar.addWidget(self.search_edit)

        for code in ["ru", "kz", "en"]:
            b = QPushButton(code.upper())
            b.setFixedSize(44, 38)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _, c=code: self.change_lang(c))
            top_bar.addWidget(b)
            self.lang_buttons[code] = b

        self.theme_toggle_btn = QPushButton("🌙")
        self.theme_toggle_btn.setFixedSize(44, 38)
        self.theme_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_toggle_btn.clicked.connect(lambda: self.toggle_dark_theme(not self.is_dark()))
        top_bar.addWidget(self.theme_toggle_btn)

        right_lay.addLayout(top_bar)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_dashboard_tab())
        self.pages.addWidget(self._build_schedule_tab())
        self.pages.addWidget(self._build_tasks_tab())
        self.pages.addWidget(self._build_subjects_tab())
        self.pages.addWidget(self._build_settings_tab())
        right_lay.addWidget(self.pages)

        main_layout.addLayout(right_lay)
        return page

    def _build_dashboard_tab(self) -> QWidget:
        self.dashboard_view = DashboardView(
            state=self.state,
            on_navigate=self.switch_page,
            on_quick_add_task=self._quick_add_task_from_dashboard,
            on_toggle_task_done=self._toggle_task_from_dashboard,
            on_open_new_task_dialog=self.open_new_task,
        )
        return self.dashboard_view

    def _quick_add_task_from_dashboard(self, title: str) -> None:
        today_iso = datetime.now().strftime("%Y-%m-%d")
        default_sub_id = (
            self.state["subjects"][0]["id"] if self.state.get("subjects") else "general"
        )
        self.state["tasks"].insert(
            0,
            {
                "id": f"t-{uuid4().hex}",
                "title": title,
                "subject_id": default_sub_id,
                "deadline": today_iso,
                "time": "23:59",
                "status": "todo",
            },
        )
        self._save_safe()
        self.refresh_all()

    def _toggle_task_from_dashboard(self, task_id: str, checked: bool) -> None:
        self.set_task_status(task_id, "done" if checked else "todo")

    def _build_schedule_tab(self) -> QWidget:
        self.schedule_view = ScheduleView(
            state=self.state,
            find_subject=self.find_subject,
            sub_short=self.sub_short,
            on_shift_week=self.shift_week,
            on_add_class=self.add_class_dialog,
            on_edit_class=self.edit_class_dialog,
        )
        return self.schedule_view

    def _confirm_calendar_conflict(self, candidate):
        overlap = conflict(candidate, self.state.get("schedule", []))
        if not overlap:
            return True
        event, day = overlap
        title = self.schedule_view.event_title(event)
        message = {"kz": f"{day:%d.%m.%Y}: «{title}» оқиғасымен уақыт қиылысады. Бәрібір сақтау керек пе?",
                   "en": f"Time overlaps with “{title}” on {day:%d.%m.%Y}. Save anyway?"}.get(
                       self.lang(), f"Время пересекается с «{title}» {day:%d.%m.%Y}. Всё равно сохранить?")
        return QMessageBox.question(self, "StudyDesk", message) == QMessageBox.Yes

    def edit_class_dialog(self, item: dict):
        occ_date = self.schedule_view.selected_date.isoformat() if hasattr(self, "schedule_view") else None
        dlg = ScheduleDialog(self, self.state["subjects"], self.lang(), item, occurrence_date=occ_date)
        while dlg.exec() == QDialog.Accepted:
            if dlg.delete_single_date:
                exdates = item.setdefault("exdates", [])
                if dlg.delete_single_date not in exdates:
                    exdates.append(dlg.delete_single_date)
                    self._push_undo("schedule_exdate", {"id": item.get("id"), "date": dlg.delete_single_date})
            elif dlg.deleted:
                self._push_undo("schedule_delete", dict(item))
                self.state["schedule"] = [x for x in self.state["schedule"] if x.get("id") != item.get("id")]
            else:
                candidate = {**item, **dlg.get_values()}
                if not self._confirm_calendar_conflict(candidate):
                    continue
                item.update(candidate)
                self.schedule_view.set_date(dlg.date_edit.date().toPython())
            self._save_safe()
            self.refresh_all()
            break

    def _build_tasks_tab(self) -> QWidget:
        p = self._palette()
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)

        top_card = QFrame()
        top_card.setObjectName("tasksTopCard")
        top_card.setStyleSheet(f"""
            QFrame#tasksTopCard {{
                background-color: {p['card_bg']};
                border: 1.5px solid {p['border']};
                border-radius: 18px;
            }}
        """)
        self._add_card_shadow(top_card)

        top = QHBoxLayout(top_card)
        top.setContentsMargins(16, 12, 16, 12)
        top.setSpacing(10)

        self.f_sub = QComboBox()
        self.f_sub.setMinimumWidth(220)
        self.f_sub.currentIndexChanged.connect(lambda _: self.refresh_tasks())
        top.addWidget(self.f_sub)
        top.addStretch()

        self.tasks_new_btn = QPushButton()
        self.tasks_new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tasks_new_btn.clicked.connect(self.open_new_task)
        top.addWidget(self.tasks_new_btn)

        lay.addWidget(top_card)

        cols_lay = QHBoxLayout()
        cols_lay.setSpacing(12)
        self.col_lists = {}
        self.col_headers = {}

        for status in ("todo", "inprogress", "done"):
            col = _KanbanColumnFrame(status, self.set_task_status)
            col.setObjectName(f"kanbanCol_{status}")
            col.setStyleSheet(f"""
                QFrame#kanbanCol_{status} {{
                    background-color: {p['card_bg']};
                    border: 1.5px solid {p['border']};
                    border-radius: 18px;
                }}
            """)
            self._add_card_shadow(col, blur=20, y_offset=4, alpha=14)
            c_lay = QVBoxLayout(col)
            c_lay.setContentsMargins(14, 14, 14, 14)
            c_lay.setSpacing(10)

            hdr = QLabel()
            hdr.setFont(_safe_font("Segoe UI", 14, bold=True))
            hdr.setStyleSheet(f"color: {p['text']}; background: transparent; border: none;")
            c_lay.addWidget(hdr)
            self.col_headers[status] = hdr

            sc = QScrollArea()
            sc.setWidgetResizable(True)
            sc.setStyleSheet("QScrollArea { background: transparent; border: none; }")
            inner = QWidget()
            inner.setStyleSheet("background: transparent;")
            v = QVBoxLayout(inner)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(10)
            v.addStretch()
            sc.setWidget(inner)
            c_lay.addWidget(sc)

            self.col_lists[status] = v
            cols_lay.addWidget(col)

        lay.addLayout(cols_lay)
        return w

    def _build_subjects_tab(self) -> QWidget:
        p = self._palette()
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)

        top_card = QFrame()
        top_card.setObjectName("subjectsTopCard")
        top_card.setStyleSheet(f"""
            QFrame#subjectsTopCard {{
                background-color: {p['card_bg']};
                border: 1.5px solid {p['border']};
                border-radius: 18px;
            }}
        """)
        self._add_card_shadow(top_card)

        top = QHBoxLayout(top_card)
        top.setContentsMargins(16, 12, 16, 12)
        top.setSpacing(12)

        self.subjects_summary_lbl = QLabel()
        self.subjects_summary_lbl.setStyleSheet(
            f"color: {p['text']}; font-size: 13px; font-weight: 700; background: transparent; border: none;"
        )
        top.addWidget(self.subjects_summary_lbl)
        top.addStretch()

        self.add_sub_btn = QPushButton()
        self.add_sub_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_sub_btn.clicked.connect(self.add_subject_dialog)
        top.addWidget(self.add_sub_btn)
        lay.addWidget(top_card)

        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        inner = QWidget()
        inner.setObjectName("subjectsContent")
        inner.setStyleSheet("QWidget#subjectsContent { background: transparent; }")
        self.subjects_grid = QGridLayout(inner)
        self.subjects_grid.setContentsMargins(2, 2, 2, 2)
        self.subjects_grid.setSpacing(14)
        sc.setWidget(inner)
        lay.addWidget(sc)
        return w

    def _sync_profile_preview(self):
        if not hasattr(self, "settings_preview_avatar"):
            return
        name = self.p_name.text().strip() if hasattr(self, "p_name") else ""
        group = self.p_group.text().strip() if hasattr(self, "p_group") else ""
        email = self.p_email.text().strip() if hasattr(self, "p_email") else ""
        avatar_id = str(self.state.get("user", {}).get("avatar") or "initials")

        p = self._palette()
        apply_avatar_to_label(self.settings_preview_avatar, avatar_id, self._make_initials(name), 42)
        self.settings_preview_name.setText(name or "—")
        self.settings_preview_name.setStyleSheet(
            f"color: {p['text']}; font-size: 14px; font-weight: 800; background: transparent; border: none;"
        )
        details = " • ".join([x for x in (group, email) if x])
        self.settings_preview_meta.setText(details or "—")
        self.settings_preview_meta.setStyleSheet(
            f"color: {p['text_muted']}; font-size: 12px; background: transparent; border: none;"
        )

    def _refresh_settings_stats(self):
        if not hasattr(self, "settings_stats_lbl"):
            return
        tasks = self.state.get("tasks", [])
        done_cnt = sum(1 for t in tasks if t.get("status") == "done")
        subs_cnt = len(self.state.get("subjects", []))
        sched_cnt = len(self.state.get("schedule", []))
        stats_text = {
            "kz": f"Тапсырмалар: {len(tasks)} (орындалды: {done_cnt}) • Пәндер: {subs_cnt} • Сабақтар: {sched_cnt}",
            "en": f"Tasks: {len(tasks)} (completed: {done_cnt}) • Subjects: {subs_cnt} • Events: {sched_cnt}",
        }.get(
            self.lang(),
            f"Задач: {len(tasks)} (выполнено: {done_cnt}) • Предметов: {subs_cnt} • Занятий: {sched_cnt}",
        )
        self.settings_stats_lbl.setText(stats_text)

    def _build_settings_tab(self) -> QWidget:
        p = self._palette()
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        root = QWidget()
        root.setStyleSheet("background: transparent;")
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)

        prof_card = QFrame()
        prof_card.setObjectName("settingsProfileCard")
        prof_card.setStyleSheet(f"""
            QFrame#settingsProfileCard {{
                background-color: {p['card_bg']};
                border: 1.5px solid {p['border']};
                border-radius: 18px;
            }}
        """)
        self._add_card_shadow(prof_card)
        pl = QVBoxLayout(prof_card)
        pl.setContentsMargins(20, 20, 20, 20)
        pl.setSpacing(12)

        self.prof_title = QLabel()
        self.prof_title.setFont(_safe_font("Segoe UI", 16, bold=True))
        self.prof_title.setStyleSheet(f"color: {p['text']}; background: transparent; border: none;")
        pl.addWidget(self.prof_title)

        self.settings_preview_box = QFrame()
        self.settings_preview_box.setStyleSheet(f"""
            QFrame {{
                background-color: {p['surface_alt']};
                border: 1px solid {p['border_soft']};
                border-radius: 12px;
            }}
        """)
        prev_lay = QHBoxLayout(self.settings_preview_box)
        prev_lay.setContentsMargins(12, 10, 12, 10)
        prev_lay.setSpacing(12)

        self.settings_preview_avatar = QLabel("SD")
        self.settings_preview_avatar.setFixedSize(42, 42)
        self.settings_preview_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.settings_preview_avatar.setStyleSheet("""
            background-color: #2563EB;
            color: #FFFFFF;
            border-radius: 21px;
            font-size: 14px;
            font-weight: 800;
        """)

        prev_txt = QVBoxLayout()
        prev_txt.setSpacing(2)
        self.settings_preview_name = QLabel("—")
        self.settings_preview_meta = QLabel("—")
        prev_txt.addWidget(self.settings_preview_name)
        prev_txt.addWidget(self.settings_preview_meta)

        prev_lay.addWidget(self.settings_preview_avatar)
        prev_lay.addLayout(prev_txt, 1)
        self.choose_avatar_btn = QPushButton("Аватарка")
        self.choose_avatar_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.choose_avatar_btn.clicked.connect(self._choose_avatar_dialog)
        prev_lay.addWidget(self.choose_avatar_btn)
        pl.addWidget(self.settings_preview_box)

        lbl_css = f"color: {p['text_muted']}; font-size: 12px; font-weight: 700; background: transparent; border: none;"
        field_css = f"""
            QLineEdit {{
                background-color: {p['surface_alt']};
                color: {p['text']};
                border: 1px solid {p['border']};
                border-radius: 10px;
                padding: 9px 12px;
                font-size: 13px;
            }}
            QLineEdit:focus {{
                border: 1.5px solid {p['accent']};
                background-color: {p['surface']};
            }}
        """

        self.p_name_lbl = QLabel()
        self.p_name_lbl.setStyleSheet(lbl_css)
        self.p_name = QLineEdit()
        self.p_name.setStyleSheet(field_css)
        self.p_name.textChanged.connect(lambda _: self._sync_profile_preview())

        self.p_group_lbl = QLabel()
        self.p_group_lbl.setStyleSheet(lbl_css)
        self.p_group = QLineEdit()
        self.p_group.setStyleSheet(field_css)
        self.p_group.textChanged.connect(lambda _: self._sync_profile_preview())

        self.p_email_lbl = QLabel()
        self.p_email_lbl.setStyleSheet(lbl_css)
        self.p_email = QLineEdit()
        self.p_email.setStyleSheet(field_css)
        self.p_email.textChanged.connect(lambda _: self._sync_profile_preview())

        pl.addWidget(self.p_name_lbl)
        pl.addWidget(self.p_name)
        pl.addWidget(self.p_group_lbl)
        pl.addWidget(self.p_group)
        pl.addWidget(self.p_email_lbl)
        pl.addWidget(self.p_email)

        self.settings_account_box = QFrame()
        self.settings_account_box.setStyleSheet(f"""
            QFrame {{
                background-color: {p['surface_alt']};
                border: 1px solid {p['border_soft']};
                border-radius: 12px;
            }}
        """)
        acc_lay = QVBoxLayout(self.settings_account_box)
        acc_lay.setContentsMargins(12, 10, 12, 10)
        acc_lay.setSpacing(8)

        self.settings_acc_title = QLabel("Аккаунт")
        self.settings_acc_title.setStyleSheet(
            f"color: {p['text']}; font-size: 12px; font-weight: 800; background: transparent; border: none;"
        )
        acc_lay.addWidget(self.settings_acc_title)

        acc_btns = QHBoxLayout()
        acc_btns.setSpacing(8)
        self.settings_logout_btn = QPushButton("Выйти из аккаунта")
        self.settings_logout_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_logout_btn.clicked.connect(self._do_logout)
        self.change_pass_btn = QPushButton("Сменить пароль")
        self.change_pass_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.change_pass_btn.clicked.connect(self._change_password_dialog)
        acc_btns.addWidget(self.settings_logout_btn)
        acc_btns.addWidget(self.change_pass_btn)
        acc_btns.addStretch()
        acc_lay.addLayout(acc_btns)
        pl.addWidget(self.settings_account_box)

        self.save_prof_btn = QPushButton()
        self.save_prof_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_prof_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {p['accent']};
                color: #FFFFFF;
                border: none;
                border-radius: 10px;
                padding: 10px 18px;
                font-size: 13px;
                font-weight: 700;
            }}
            QPushButton:hover {{
                background-color: {p['accent_hover']};
            }}
        """)
        self.save_prof_btn.clicked.connect(self.save_profile)
        pl.addWidget(self.save_prof_btn)
        pl.addStretch()

        app_card = QFrame()
        app_card.setObjectName("settingsAppCard")
        app_card.setStyleSheet(f"""
            QFrame#settingsAppCard {{
                background-color: {p['card_bg']};
                border: 1.5px solid {p['border']};
                border-radius: 18px;
            }}
        """)
        self._add_card_shadow(app_card)
        al = QVBoxLayout(app_card)
        al.setContentsMargins(20, 20, 20, 20)
        al.setSpacing(10)

        self.app_title = QLabel()
        self.app_title.setFont(_safe_font("Segoe UI", 16, bold=True))
        self.app_title.setStyleSheet(f"color: {p['text']}; background: transparent; border: none;")
        al.addWidget(self.app_title)

        self.lang_lbl = QLabel()
        self.lang_lbl.setStyleSheet(lbl_css)
        al.addWidget(self.lang_lbl)

        self.lang_combo = QComboBox()
        self.lang_combo.addItem("Русский (RU)", "ru")
        self.lang_combo.addItem("Қазақша (KZ)", "kz")
        self.lang_combo.addItem("English (EN)", "en")
        idx = self.lang_combo.findData(self.lang())
        if idx >= 0:
            self.lang_combo.setCurrentIndex(idx)
        self.lang_combo.currentIndexChanged.connect(self._on_lang_combo_changed)
        al.addWidget(self.lang_combo)

        chk_css = f"""
            QCheckBox {{
                color: {p['text']};
                font-size: 13px;
                font-weight: 600;
                spacing: 8px;
                padding: 5px 4px;
                background: transparent;
            }}
            QCheckBox::indicator {{
                width: 18px;
                height: 18px;
                border-radius: 5px;
                border: 1.5px solid {p['border']};
                background-color: {p['surface_alt']};
            }}
            QCheckBox::indicator:checked {{
                background-color: {p['accent']};
                border-color: {p['accent']};
            }}
        """

        self.dark_chk = QCheckBox()
        self.dark_chk.setChecked(self.is_dark())
        self.dark_chk.setStyleSheet(chk_css)
        self.dark_chk.toggled.connect(self.toggle_dark_theme)
        al.addWidget(self.dark_chk)

        self.rem24_chk = QCheckBox()
        self.rem24_chk.setChecked(self.state["settings"].get("remind_24h", True))
        self.rem24_chk.setStyleSheet(chk_css)
        self.rem24_chk.toggled.connect(lambda v: self._set_setting("remind_24h", v))
        al.addWidget(self.rem24_chk)

        self.remday_chk = QCheckBox()
        self.remday_chk.setChecked(self.state["settings"].get("remind_day", True))
        self.remday_chk.setStyleSheet(chk_css)
        self.remday_chk.toggled.connect(lambda v: self._set_setting("remind_day", v))
        al.addWidget(self.remday_chk)

        self.rem1h_chk = QCheckBox()
        self.rem1h_chk.setChecked(self.state["settings"].get("remind_1h", True))
        self.rem1h_chk.setStyleSheet(chk_css)
        self.rem1h_chk.toggled.connect(lambda v: self._set_setting("remind_1h", v))
        al.addWidget(self.rem1h_chk)

        self.autofocus_chk = QCheckBox()
        self.autofocus_chk.setChecked(self.state["settings"].get("auto_focus", False))
        self.autofocus_chk.setStyleSheet(chk_css)
        self.autofocus_chk.toggled.connect(lambda v: self._set_setting("auto_focus", v))
        al.addWidget(self.autofocus_chk)

        self.settings_data_box = QFrame()
        self.settings_data_box.setStyleSheet(f"""
            QFrame {{
                background-color: {p['surface_alt']};
                border: 1px solid {p['border_soft']};
                border-radius: 12px;
            }}
        """)
        data_lay = QVBoxLayout(self.settings_data_box)
        data_lay.setContentsMargins(12, 10, 12, 10)
        data_lay.setSpacing(8)

        self.settings_data_title = QLabel("Данные и очистка")
        self.settings_data_title.setStyleSheet(
            f"color: {p['text']}; font-size: 12px; font-weight: 800; background: transparent; border: none;"
        )
        data_lay.addWidget(self.settings_data_title)

        self.settings_stats_lbl = QLabel()
        self.settings_stats_lbl.setWordWrap(True)
        self.settings_stats_lbl.setStyleSheet(
            f"color: {p['text_muted']}; font-size: 12px; background: transparent; border: none;"
        )
        data_lay.addWidget(self.settings_stats_lbl)

        data_btns = QHBoxLayout()
        data_btns.setSpacing(8)

        self.clear_done_btn = QPushButton("Очистить выполненные")
        self.clear_done_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_done_btn.clicked.connect(self._clear_done_tasks)
        data_btns.addWidget(self.clear_done_btn)

        self.reset_btn = QPushButton()
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.clicked.connect(self.reset_demo_data)
        data_btns.addWidget(self.reset_btn)
        data_lay.addLayout(data_btns)

        backup_btns = QHBoxLayout()
        backup_btns.setSpacing(8)
        self.export_backup_btn = QPushButton("Экспорт JSON")
        self.export_backup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_backup_btn.clicked.connect(self._export_backup)
        self.import_backup_btn = QPushButton("Импорт JSON")
        self.import_backup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_backup_btn.clicked.connect(self._import_backup)
        backup_btns.addWidget(self.export_backup_btn)
        backup_btns.addWidget(self.import_backup_btn)
        data_lay.addLayout(backup_btns)

        al.addWidget(self.settings_data_box)
        al.addStretch()

        lay.addWidget(prof_card)
        lay.addWidget(app_card)
        sc.setWidget(root)
        self._refresh_settings_stats()
        return sc

    def _clear_done_tasks(self):
        removed_tasks = [dict(t) for t in self.state.get("tasks", []) if t.get("status") == "done"]
        if removed_tasks:
            self._push_undo("tasks_batch_delete", removed_tasks)
        self.state["tasks"] = [t for t in self.state.get("tasks", []) if t.get("status") != "done"]
        removed = len(removed_tasks)
        self._save_safe()
        self.refresh_all()
        msg = {
            "kz": f"Орындалған тапсырмалар жойылды: {removed}",
            "en": f"Removed completed tasks: {removed}",
        }.get(self.lang(), f"Удалено выполненных задач: {removed}")
        QMessageBox.information(self, "StudyDesk", msg)

    def _on_lang_combo_changed(self, idx: int):
        code = self.lang_combo.itemData(idx)
        if code:
            self.change_lang(code)

    def _set_setting(self, key: str, val):
        self.state["settings"][key] = val
        self._save_safe()

    def toggle_dark_theme(self, checked: bool):
        dark = bool(checked)
        self.state["settings"]["dark_theme"] = dark
        if hasattr(self, "dark_chk") and self.dark_chk.isChecked() != dark:
            self.dark_chk.blockSignals(True)
            self.dark_chk.setChecked(dark)
            self.dark_chk.blockSignals(False)
        self._sync_theme_toggle_btn()
        self.apply_theme()
        self.refresh_all()
        self._save_safe()

    def _sync_theme_toggle_btn(self):
        if not hasattr(self, "theme_toggle_btn"):
            return
        dark = self.is_dark()
        self.theme_toggle_btn.setText("☀️" if dark else "🌙")
        tip = (
            {"kz": "Жарық тақырып", "en": "Switch to Light Theme"}.get(self.lang(), "Светлая тема")
            if dark
            else {"kz": "Қараңғы тақырып", "en": "Switch to Dark Theme"}.get(self.lang(), "Тёмная тема")
        )
        self.theme_toggle_btn.setToolTip(tip)

    def change_lang(self, code: str):
        self.state["settings"]["lang"] = code
        if hasattr(self, "lang_combo"):
            idx = self.lang_combo.findData(code)
            if idx >= 0 and self.lang_combo.currentIndex() != idx:
                self.lang_combo.blockSignals(True)
                self.lang_combo.setCurrentIndex(idx)
                self.lang_combo.blockSignals(False)
        self.refresh_labels()
        self.refresh_all()
        if hasattr(self, "login_page") and hasattr(self.login_page, "refresh_labels"):
            self.login_page.refresh_labels()
        self._save_safe()

    def save_profile(self):
        u = self.state.setdefault("user", {})
        u["name"] = self.p_name.text().strip()
        u["group"] = self.p_group.text().strip()
        u["email"] = self.p_email.text().strip()
        self._save_safe()
        self._sync_profile_preview()
        self.refresh_all()
        QMessageBox.information(self, "Planner", tr(self.lang(), "profile_saved"))

    def reset_demo_data(self):
        ans = QMessageBox.question(
            self,
            "Planner",
            tr(self.lang(), "reset_confirm"),
            QMessageBox.Yes | QMessageBox.No,
        )
        if ans == QMessageBox.Yes:
            cur_user = dict(self.state.get("user") or {})
            fresh = default_state()
            fresh["is_authenticated"] = True
            fresh["user"] = cur_user
            fresh["settings"] = dict(self.state.get("settings") or fresh["settings"])
            self.state.clear()
            self.state.update(fresh)
            if hasattr(self, "dashboard_view"):
                self.dashboard_view.state = self.state
            if hasattr(self, "schedule_view"):
                self.schedule_view.state = self.state
            self._save_safe()
            self._sync_profile_fields_from_state()
            self.apply_theme()
            self.refresh_all()

    def refresh_labels(self):
        lang = self.lang()
        self.setWindowTitle(tr(lang, "app_title"))
        self.search_edit.setPlaceholderText(tr(lang, "search_placeholder"))

        mapping = {
            "dashboard": "nav_dashboard",
            "schedule": "nav_schedule",
            "tasks": "nav_tasks",
            "subjects": "nav_subjects",
            "settings": "nav_settings",
        }
        for key, tr_key in mapping.items():
            if key in self.nav_buttons:
                _, btn = self.nav_buttons[key]
                btn.setText(tr(lang, tr_key))

        if hasattr(self, "sb_quick_task_btn"):
            self.sb_quick_task_btn.setText(
                {"kz": "+ Жаңа тапсырма", "en": "+ New Task"}.get(lang, "+ Новая задача")
            )
        if hasattr(self, "sb_ai_btn"):
            self.sb_ai_btn.setText(
                {"kz": "✦ ЖИ-көмекші", "en": "✦ AI Assistant"}.get(lang, "✦ ИИ-ассистент")
            )
        self._refresh_friends_badge()
        if hasattr(self, "sb_focus_title"):
            self.sb_focus_title.setText(
                {"kz": "Күн фокусы", "en": "Daily Focus"}.get(lang, "Фокус дня")
            )

        self.logout_btn.setText(tr(lang, "logout"))
        self.tasks_new_btn.setText(tr(lang, "new_task"))
        self.add_sub_btn.setText(tr(lang, "add_subject"))

        self.col_headers["todo"].setText(tr(lang, "col_todo"))
        self.col_headers["inprogress"].setText(tr(lang, "col_inprogress"))
        self.col_headers["done"].setText(tr(lang, "col_done"))

        self.prof_title.setText(tr(lang, "profile_title"))
        self.p_name_lbl.setText(tr(lang, "lbl_name"))
        self.p_group_lbl.setText(tr(lang, "lbl_group"))
        self.p_email_lbl.setText(tr(lang, "lbl_email"))
        self.save_prof_btn.setText(tr(lang, "save_profile"))

        if hasattr(self, "settings_acc_title"):
            self.settings_acc_title.setText(
                {"kz": "Аккаунт", "en": "Account"}.get(lang, "Аккаунт")
            )
        if hasattr(self, "settings_logout_btn"):
            self.settings_logout_btn.setText(tr(lang, "logout"))
        if hasattr(self, "settings_data_title"):
            self.settings_data_title.setText(
                {"kz": "Деректер және тазалау", "en": "Data & Cleanup"}.get(lang, "Данные и очистка")
            )
        if hasattr(self, "clear_done_btn"):
            self.clear_done_btn.setText(
                {"kz": "Орындалғандарды өшіру", "en": "Clear Completed"}.get(lang, "Очистить выполненные")
            )
        if hasattr(self, "change_pass_btn"):
            self.change_pass_btn.setText(
                {"kz": "Құпиясөзді өзгерту", "en": "Change Password"}.get(lang, "Сменить пароль")
            )
        if hasattr(self, "export_backup_btn"):
            self.export_backup_btn.setText(
                {"kz": "JSON экспорт", "en": "Export JSON"}.get(lang, "Экспорт JSON")
            )
        if hasattr(self, "import_backup_btn"):
            self.import_backup_btn.setText(
                {"kz": "JSON импорт", "en": "Import JSON"}.get(lang, "Импорт JSON")
            )
        if hasattr(self, "choose_avatar_btn"):
            self.choose_avatar_btn.setText(
                {"kz": "Аватар таңдау", "en": "Choose Avatar"}.get(lang, "Выбрать аватарку")
            )
        if hasattr(self, "_tray_open_act"):
            self._tray_open_act.setText(
                {"kz": "StudyDesk ашу", "en": "Open StudyDesk"}.get(lang, "Открыть StudyDesk")
            )
            self._tray_new_task_act.setText(tr(lang, "new_task"))
            if hasattr(self, "_tray_ai_act"):
                self._tray_ai_act.setText(
                    {"kz": "✦ ЖИ-көмекші", "en": "✦ AI Assistant"}.get(lang, "✦ ИИ-ассистент")
                )
            self._tray_exit_act.setText(
                {"kz": "Шығу", "en": "Exit"}.get(lang, "Выход")
            )
        if getattr(self, "_ai_dialog", None) is not None:
            self._ai_dialog.refresh_labels()
        if getattr(self, "_friends_dialog", None) is not None:
            self._friends_dialog.refresh_labels()

        self.app_title.setText(tr(lang, "app_settings_title"))
        self.lang_lbl.setText(tr(lang, "lbl_language"))
        self.dark_chk.setText(tr(lang, "dark_theme"))
        self.rem24_chk.setText(tr(lang, "remind_24h"))
        self.remday_chk.setText(tr(lang, "remind_day"))
        self.rem1h_chk.setText(tr(lang, "remind_1h"))
        self.autofocus_chk.setText(tr(lang, "auto_focus"))
        self.reset_btn.setText(tr(lang, "reset_demo"))
        self._sync_theme_toggle_btn()
        self.refresh_nav_styles()

    def refresh_all(self):
        self._normalize_user_from_state()
        self.refresh_labels()
        self.refresh_sidebar_user()
        self.refresh_dashboard()
        self.refresh_schedule()
        self.refresh_tasks()
        self.refresh_subjects()
        self._refresh_settings_stats()

    def refresh_sidebar_user(self):
        u = self.state.get("user", {})
        name = (u.get("name") or u.get("username") or "—").strip()
        group = (u.get("group") or "").strip()
        avatar_id = str(u.get("avatar") or "initials")
        if hasattr(self, "sb_avatar_lbl"):
            apply_avatar_to_label(self.sb_avatar_lbl, avatar_id, self._make_initials(name), 34)
        self.sb_user_lbl.setText(f"<b>{escape(name)}</b><br><span style='font-size:11px;opacity:0.75;'>{escape(group)}</span>")
        self._refresh_friends_badge()

        tasks = self.state.get("tasks", [])
        total = len(tasks)
        done = sum(1 for t in tasks if t.get("status") == "done")
        pct = int((done / total) * 100) if total else 0
        if hasattr(self, "sb_focus_count"):
            self.sb_focus_count.setText(f"{done}/{total}")
        if hasattr(self, "sb_progress"):
            self.sb_progress.setValue(pct)
        if hasattr(self, "sb_focus_sub"):
            lang = self.lang()
            if total == 0:
                self.sb_focus_sub.setText(
                    {"kz": "Әзірге тапсырма жоқ", "en": "No tasks yet"}.get(lang, "Задач пока нет")
                )
            elif done == total:
                self.sb_focus_sub.setText(
                    {"kz": "Барлық тапсырма орындалды!", "en": "All tasks completed!"}.get(
                        lang, "Все задачи выполнены!"
                    )
                )
            else:
                self.sb_focus_sub.setText(
                    {"kz": f"Орындалғаны: {pct}%", "en": f"Completed: {pct}%"}.get(
                        lang, f"Выполнено: {pct}%"
                    )
                )

    def refresh_dashboard(self):
        if hasattr(self, "dashboard_view"):
            self.dashboard_view.state = self.state
            q = self._search_query()
            try:
                self.dashboard_view.refresh(q)
            except TypeError:
                self.dashboard_view.refresh()

    def shift_week(self, delta: int):
        self.state["week_index"] = int(self.state.get("week_index", 0)) + delta
        self._save_safe()
        self.refresh_schedule()

    def add_class_dialog(self, selected_date=None, at_time=None):
        seed = {"date": selected_date or self.schedule_view.selected_date.isoformat(), "time": at_time or "14:00"}
        dlg = ScheduleDialog(self, self.state["subjects"], self.lang(), seed)
        while dlg.exec() == QDialog.Accepted:
            vals = dlg.get_values()
            if not self._confirm_calendar_conflict(vals):
                continue
            vals["id"] = f"c-{uuid4().hex}"
            self.state["schedule"].append(vals)
            self.schedule_view.set_date(dlg.date_edit.date().toPython())
            self._save_safe()
            self.refresh_all()
            break

    def refresh_schedule(self):
        if hasattr(self, "schedule_view"):
            self.schedule_view.state = self.state
            q = self._search_query()
            try:
                self.schedule_view.refresh(q)
            except TypeError:
                self.schedule_view.refresh()

    def _get_task_thumbnail(self, full_path: str) -> QPixmap:
        try:
            mtime = os.path.getmtime(full_path)
        except OSError:
            return QPixmap()
        key = (full_path, mtime)
        cached = self._thumb_cache.get(key)
        if cached is not None:
            return cached
        pm = QPixmap(full_path)
        if pm.isNull():
            return pm
        scaled = pm.scaled(220, 105, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        if len(self._thumb_cache) >= 100:
            self._thumb_cache.clear()
        self._thumb_cache[key] = scaled
        return scaled

    def _filtered_tasks(self) -> list[dict]:
        q = self._search_query()
        sub_filter = self.f_sub.currentData() if hasattr(self, "f_sub") else "all"
        out = []
        for t in self.state.get("tasks", []):
            if sub_filter and sub_filter != "all" and t.get("subject_id") != sub_filter:
                continue
            if q:
                sub = self.find_subject(t.get("subject_id", ""))
                hay = f"{t.get('title', '')} {t.get('description', '')} {self.sub_name(sub)}".lower()
                if q not in hay:
                    continue
            out.append(t)
        return out

    def refresh_tasks(self):
        if not hasattr(self, "f_sub"):
            return
        lang = self.lang()
        cur_sub = self.f_sub.currentData()
        self.f_sub.blockSignals(True)
        self.f_sub.clear()
        self.f_sub.addItem(tr(lang, "all_subjects"), "all")
        self.f_sub.addItem({"kz": "Пәнсіз", "en": "No subject"}.get(lang, "Без предмета"), "general")
        for s in self.state.get("subjects", []):
            self.f_sub.addItem(self.sub_name(s), s.get("id"))
        if cur_sub:
            idx = self.f_sub.findData(cur_sub)
            if idx >= 0:
                self.f_sub.setCurrentIndex(idx)
        self.f_sub.blockSignals(False)

        for st in ("todo", "inprogress", "done"):
            self._clear_layout(self.col_lists[st])
            self.col_lists[st].addStretch()

        p = self._palette()
        prio_rank = {"Высокий": 0, "Средний": 1, "Низкий": 2}
        filtered = sorted(
            self._filtered_tasks(),
            key=lambda task: (
                task.get("deadline") or "9999-12-31",
                task.get("time") or "23:59",
                prio_rank.get(task.get("priority"), 1),
            ),
        )
        now = datetime.now()
        for status in ("todo", "inprogress", "done"):
            number = sum(1 for task in filtered if task.get("status", "todo") == status)
            self.col_headers[status].setText(tr(lang, {"todo": "col_todo", "inprogress": "col_inprogress", "done": "col_done"}[status]) + f" · {number}")
            if number == 0:
                empty = QLabel(tr(lang, "no_tasks_col"))
                empty.setWordWrap(True)
                empty.setStyleSheet(f"color: {p['text_muted']}; padding: 12px;")
                self.col_lists[status].insertWidget(0, empty)
        for t in filtered:
            st = t.get("status", "todo")
            if st not in self.col_lists:
                st = "todo"
            sub = self.find_subject(t.get("subject_id", ""))
            card = _DraggableTaskCard(t.get("id", ""))
            card.setObjectName("taskCard")
            card.setStyleSheet(f"""
                QFrame#taskCard {{
                    background-color: {p['surface']};
                    border: 1px solid {p['border']};
                    border-left: 4px solid {sub.get('color', '#2563EB')};
                    border-radius: 12px;
                }}
                QFrame#taskCard:hover {{
                    border-color: {p['border_hover']};
                    border-left: 4px solid {sub.get('color', '#2563EB')};
                    background-color: {p['card_hover']};
                }}
            """)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 10, 12, 10)
            cl.setSpacing(6)

            title_lbl = QLabel(f"<b>{escape(t.get('title', ''))}</b>")
            title_lbl.setWordWrap(True)
            title_lbl.setStyleSheet(f"color: {p['text']}; font-size: 13px; background: transparent; border: none;")
            cl.addWidget(title_lbl)

            prio_raw = t.get("priority", "")
            prio_label = {
                "Высокий": {"kz": "Жоғары", "en": "High"}.get(lang, "Высокий"),
                "Средний": {"kz": "Орташа", "en": "Medium"}.get(lang, "Средний"),
                "Низкий": {"kz": "Төмен", "en": "Low"}.get(lang, "Низкий"),
            }.get(prio_raw, prio_raw)
            is_overdue = False
            if st != "done" and t.get("deadline"):
                try:
                    dl_dt = datetime.strptime(f"{t['deadline']} {t.get('time', '23:59')}", "%Y-%m-%d %H:%M")
                    is_overdue = dl_dt < now
                except ValueError:
                    pass
            dl_display = f"⚠ {t.get('deadline', '')}" if is_overdue else t.get("deadline", "")
            meta_lbl = QLabel(
                f"{self.sub_short(sub)} • {dl_display} {t.get('time', '')} • {prio_label}"
            )
            meta_lbl.setStyleSheet(
                f"color: {p['text_muted']}; font-size: 11px; background: transparent; border: none;"
            )
            cl.addWidget(meta_lbl)

            valid_photos = [
                full for raw_p in (t.get("photos") or [])
                if (full := resolve_task_photo(raw_p)) and os.path.isfile(full)
            ]
            if valid_photos:
                scaled = self._get_task_thumbnail(valid_photos[0])
                if not scaled.isNull():
                    thumb_btn = QPushButton()
                    thumb_btn.setAutoDefault(False)
                    thumb_btn.setDefault(False)
                    thumb_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                    thumb_btn.setIcon(QIcon(scaled))
                    thumb_btn.setIconSize(scaled.size())
                    thumb_btn.setFixedHeight(min(112, scaled.height() + 8))
                    thumb_btn.setStyleSheet(f"""
                        QPushButton {{
                            background-color: {p['surface_alt']};
                            border: 1px solid {p['border']};
                            border-radius: 8px;
                            padding: 3px;
                        }}
                        QPushButton:hover {{ border-color: {p['accent']}; }}
                    """)
                    thumb_btn.setToolTip(
                        {"kz": f"Фото: {len(valid_photos)}", "en": f"Photos: {len(valid_photos)}"}.get(lang, f"Фото: {len(valid_photos)} (нажмите для просмотра)")
                    )
                    thumb_btn.clicked.connect(
                        lambda _, paths=list(valid_photos): PhotoViewerDialog(self, paths, 0, self.lang(), self.is_dark()).exec()
                    )
                    cl.addWidget(thumb_btn)
                    if len(valid_photos) > 1:
                        cnt_lbl = QLabel(f"📷 {len(valid_photos)}")
                        cnt_lbl.setStyleSheet(f"color: {p['text_muted']}; font-size: 11px; background: transparent; border: none;")
                        cl.addWidget(cnt_lbl)

            btns = QHBoxLayout()
            btns.setSpacing(6)
            if st != "todo":
                b_todo = QPushButton("↶")
                b_todo.setFixedWidth(30)
                b_todo.setCursor(Qt.CursorShape.PointingHandCursor)
                b_todo.setToolTip(tr(lang, "move_todo"))
                b_todo.setStyleSheet(f"""
                    QPushButton {{
                        background-color: {p['btn_bg']};
                        color: {p['text']};
                        border: 1px solid {p['btn_border']};
                        border-radius: 7px;
                        padding: 4px 6px;
                        font-size: 11px;
                        font-weight: 700;
                    }}
                    QPushButton:hover {{ background-color: {p['btn_hover']}; }}
                """)
                b_todo.clicked.connect(lambda _, tid=t["id"]: self.set_task_status(tid, "todo"))
                btns.addWidget(b_todo)
            if st != "inprogress":
                b_ip = QPushButton({"kz": "→ Орындалуда", "en": "→ In Progress"}.get(lang, "→ В работе"))
                b_ip.setCursor(Qt.CursorShape.PointingHandCursor)
                b_ip.setStyleSheet(f"""
                    QPushButton {{
                        background-color: {p['btn_bg']};
                        color: {p['text']};
                        border: 1px solid {p['btn_border']};
                        border-radius: 7px;
                        padding: 4px 8px;
                        font-size: 11px;
                        font-weight: 600;
                    }}
                    QPushButton:hover {{ background-color: {p['btn_hover']}; }}
                """)
                b_ip.clicked.connect(lambda _, tid=t["id"]: self.set_task_status(tid, "inprogress"))
                btns.addWidget(b_ip)
            if st != "done":
                b_dn = QPushButton({"kz": "✓ Дайын", "en": "✓ Done"}.get(lang, "✓ Готово"))
                b_dn.setCursor(Qt.CursorShape.PointingHandCursor)
                b_dn.setStyleSheet(f"""
                    QPushButton {{
                        background-color: {p['accent_soft_bg']};
                        color: {p['accent_soft_text']};
                        border: 1px solid {p['accent_soft_border']};
                        border-radius: 7px;
                        padding: 4px 8px;
                        font-size: 11px;
                        font-weight: 700;
                    }}
                    QPushButton:hover {{ background-color: {p['accent_soft_hover']}; }}
                """)
                b_dn.clicked.connect(lambda _, tid=t["id"]: self.set_task_status(tid, "done"))
                btns.addWidget(b_dn)

            b_ed = QPushButton("✎")
            b_ed.setFixedWidth(30)
            b_ed.setCursor(Qt.CursorShape.PointingHandCursor)
            b_ed.setStyleSheet(f"""
                QPushButton {{
                    background-color: {p['btn_bg']};
                    color: {p['text']};
                    border: 1px solid {p['btn_border']};
                    border-radius: 7px;
                    padding: 4px;
                    font-size: 12px;
                    font-weight: 700;
                }}
                QPushButton:hover {{ background-color: {p['btn_hover']}; }}
            """)
            b_ed.clicked.connect(lambda _, item=t: self.edit_task_dialog(item))
            btns.addWidget(b_ed)

            b_del = QPushButton("✕")
            b_del.setFixedWidth(30)
            b_del.setCursor(Qt.CursorShape.PointingHandCursor)
            b_del.setStyleSheet(f"""
                QPushButton {{
                    background-color: {p['danger_bg']};
                    color: {p['danger_text']};
                    border: 1px solid {p['danger_border']};
                    border-radius: 7px;
                    padding: 4px;
                    font-size: 12px;
                    font-weight: 700;
                }}
                QPushButton:hover {{ background-color: {p['danger_hover']}; }}
            """)
            b_del.clicked.connect(lambda _, tid=t["id"]: self.delete_task(tid))
            btns.addWidget(b_del)

            cl.addLayout(btns)
            self.col_lists[st].insertWidget(self.col_lists[st].count() - 1, card)

    def set_task_status(self, task_id: str, new_status: str):
        for t in self.state.get("tasks", []):
            if t.get("id") == task_id:
                t["status"] = new_status
                break
        self._save_safe()
        self.refresh_all()

    def delete_task(self, task_id: str):
        for t in self.state.get("tasks", []):
            if t.get("id") == task_id:
                self._push_undo("task_delete", dict(t))
                break
        self.state["tasks"] = [t for t in self.state.get("tasks", []) if t.get("id") != task_id]
        self._save_safe()
        self.refresh_all()

    def open_new_task(self):
        dlg = TaskDialog(self, self.state.get("subjects", []), self.lang())
        if dlg.exec() == QDialog.Accepted:
            vals = dlg.get_values()
            vals["id"] = f"t-{uuid4().hex}"
            self.state.setdefault("tasks", []).insert(0, vals)
            self._save_safe()
            self.refresh_all()

    def edit_task_dialog(self, task: dict):
        dlg = TaskDialog(self, self.state.get("subjects", []), self.lang(), task)
        if dlg.exec() == QDialog.Accepted:
            if dlg.deleted:
                self.delete_task(task["id"])
                return
            task.update(dlg.get_values())
            self._save_safe()
            self.refresh_all()

    def add_subject_dialog(self):
        dlg = SubjectForm(self, self.lang())
        if dlg.exec() == QDialog.Accepted:
            vals = dlg.get_values()
            vals["id"] = f"sub-{uuid4().hex}"
            self.state.setdefault("subjects", []).append(vals)
            self._save_safe()
            self.refresh_all()

    def refresh_subjects(self):
        if not hasattr(self, "subjects_grid"):
            return
        self._clear_layout(self.subjects_grid)
        q = self._search_query()
        subs = [
            s
            for s in self.state.get("subjects", [])
            if not q or q in f"{self.sub_name(s)} {s.get('teacher', '')} {s.get('notes', '')}".lower()
        ]
        if hasattr(self, "subjects_summary_lbl"):
            lang = self.lang()
            self.subjects_summary_lbl.setText(
                {"kz": f"Пәндер саны: {len(subs)}", "en": f"Subjects: {len(subs)}"}.get(
                    lang, f"Всего предметов: {len(subs)}"
                )
            )
        p = self._palette()
        cols = 2
        for idx, s in enumerate(subs):
            card = QFrame()
            card.setObjectName("subjectCard")
            card.setStyleSheet(f"""
                QFrame#subjectCard {{
                    background-color: {p['card_bg']};
                    border: 1.5px solid {p['border']};
                    border-top: 4px solid {s.get('color', '#2563EB')};
                    border-radius: 16px;
                }}
                QFrame#subjectCard:hover {{
                    border-color: {p['border_hover']};
                    border-top: 4px solid {s.get('color', '#2563EB')};
                    background-color: {p['card_hover']};
                }}
            """)
            self._add_card_shadow(card, blur=20, y_offset=4, alpha=14)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(16, 14, 16, 14)
            cl.setSpacing(6)

            title = QLabel(f"<b>{escape(self.sub_name(s))}</b>")
            title.setFont(_safe_font("Segoe UI", 14, bold=True))
            title.setStyleSheet(f"color: {p['text']}; background: transparent; border: none;")
            cl.addWidget(title)

            teacher = QLabel(s.get("teacher", "—"))
            teacher.setStyleSheet(f"color: {p['text_muted']}; font-size: 12px; background: transparent; border: none;")
            cl.addWidget(teacher)

            notes = QLabel(s.get("notes", ""))
            notes.setWordWrap(True)
            notes.setStyleSheet(f"color: {p['text']}; font-size: 12px; background: transparent; border: none;")
            cl.addWidget(notes)
            actions = QHBoxLayout()
            sub_soft_css = f"""
                QPushButton {{
                    background-color: {p['accent_soft_bg']};
                    color: {p['accent_soft_text']};
                    border: 1px solid {p['accent_soft_border']};
                    border-radius: 8px;
                    padding: 6px 10px;
                    font-size: 12px;
                    font-weight: 700;
                }}
                QPushButton:hover {{ background-color: {p['accent_soft_hover']}; }}
            """
            sub_btn_css = f"""
                QPushButton {{
                    background-color: {p['btn_bg']};
                    color: {p['text']};
                    border: 1px solid {p['btn_border']};
                    border-radius: 8px;
                    padding: 6px 10px;
                    font-size: 12px;
                    font-weight: 600;
                }}
                QPushButton:hover {{ background-color: {p['btn_hover']}; }}
            """
            sub_del_css = f"""
                QPushButton {{
                    background-color: {p['danger_bg']};
                    color: {p['danger_text']};
                    border: 1px solid {p['danger_border']};
                    border-radius: 8px;
                    padding: 6px 10px;
                    font-size: 12px;
                    font-weight: 700;
                }}
                QPushButton:hover {{ background-color: {p['danger_hover']}; }}
            """
            for text, callback, css in [
                (tr(self.lang(), "open_card"), lambda _, item=s: self.open_subject(item), sub_soft_css),
                ({"kz": "Өзгерту", "en": "Edit"}.get(self.lang(), "Изменить"), lambda _, item=s: self.edit_subject(item), sub_btn_css),
                (tr(self.lang(), "delete"), lambda _, item=s: self.delete_subject(item), sub_del_css),
            ]:
                button = QPushButton(text)
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.setStyleSheet(css)
                button.clicked.connect(callback)
                actions.addWidget(button)
            cl.addLayout(actions)

            self.subjects_grid.addWidget(card, idx // cols, idx % cols)

    def open_subject(self, subject):
        dialog = SubjectDialog(self, subject, self.lang())
        dialog.exec()
        self._save_safe()
        self.refresh_all()

    def edit_subject(self, subject):
        dialog = SubjectForm(self, self.lang(), subject)
        if dialog.exec() == QDialog.Accepted:
            subject.update(dialog.get_values())
            self._save_safe()
            self.refresh_all()

    def delete_subject(self, subject):
        message = {"kz": "Пән және оның сабақтары жойылады. Тапсырмалар сақталады. Жалғастыру керек пе?",
                   "en": "Delete this subject and its lessons? Tasks will be kept."}.get(
                       self.lang(), "Удалить предмет и его занятия? Задачи сохранятся без предмета.")
        if QMessageBox.question(self, "StudyDesk", message) != QMessageBox.Yes:
            return
        sid = subject["id"]
        self.state["subjects"] = [s for s in self.state["subjects"] if s["id"] != sid]
        self.state["schedule"] = [s for s in self.state["schedule"] if s.get("subject_id") != sid]
        for task in self.state["tasks"]:
            if task.get("subject_id") == sid:
                task["subject_id"] = "general"
        self._save_safe()
        self.refresh_all()

    def _setup_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+F"), self, self._focus_search)
        QShortcut(QKeySequence("Ctrl+K"), self, self._focus_search)
        QShortcut(QKeySequence("Escape"), self, self._escape_search)
        QShortcut(QKeySequence("Ctrl+N"), self, self._shortcut_new)
        QShortcut(QKeySequence("Ctrl+I"), self, self._shortcut_ai)
        QShortcut(QKeySequence("Ctrl+G"), self, self._shortcut_friends)
        QShortcut(QKeySequence("Ctrl+Z"), self, self._shortcut_undo)
        for i in range(5):
            QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self, lambda idx=i: self._shortcut_page(idx))

    def _focus_search(self):
        if self.state.get("is_authenticated") and hasattr(self, "search_edit"):
            self.search_edit.setFocus()
            self.search_edit.selectAll()

    def _escape_search(self):
        if self.state.get("is_authenticated") and hasattr(self, "search_edit") and self.search_edit.text():
            self.search_edit.clear()

    def _shortcut_new(self):
        if not self.state.get("is_authenticated"):
            return
        if self.pages.currentIndex() == 1:
            self.add_class_dialog()
        else:
            self.open_new_task()

    def _shortcut_ai(self):
        if self.state.get("is_authenticated"):
            self.open_ai_assistant()

    def _shortcut_friends(self):
        if self.state.get("is_authenticated"):
            self.open_friends_dialog()

    def _refresh_friends_badge(self):
        if not hasattr(self, "sb_friends_btn"):
            return
        lang = self.lang()
        base = {"kz": "👥 Достар", "en": "👥 Friends"}.get(lang, "👥 Друзья")
        count = 0
        if self.state.get("is_authenticated") and hasattr(self, "friends_manager"):
            uname = str(self.state.get("user", {}).get("username") or "").strip()
            if uname:
                try:
                    count = self.friends_manager.pending_badge_count(uname)
                except Exception:
                    count = 0
        self.sb_friends_btn.setText(f"{base} ({count})" if count > 0 else base)

    def open_friends_dialog(self):
        if self._friends_dialog is None:
            self._friends_dialog = FriendsDialog(
                self,
                friends_manager=self.friends_manager,
                get_state=lambda: self.state,
                on_accept_share=self._apply_shared_item,
                on_changed=self._refresh_friends_badge,
            )
        self._friends_dialog.refresh_theme()
        self._friends_dialog.refresh_labels()
        self._friends_dialog.refresh_data()
        self._friends_dialog.show()
        self._friends_dialog.raise_()
        self._friends_dialog.activateWindow()

    def _import_task_dict(self, raw: dict, valid_sub_ids: set[str]) -> bool:
        title = str(raw.get("title") or "").strip()
        if not title:
            return False
        sub_id = str(raw.get("subject_id") or "general").strip()
        if sub_id not in valid_sub_ids:
            sub_id = "general"
        today_str = datetime.now().strftime("%Y-%m-%d")
        deadline = str(raw.get("deadline") or today_str).strip()
        if as_date(deadline) is None:
            deadline = today_str
        tm = str(raw.get("time") or "23:59").strip()
        try:
            datetime.strptime(tm, "%H:%M")
        except ValueError:
            tm = "23:59"
        priority = str(raw.get("priority") or "Средний").strip()
        if priority not in ("Высокий", "Средний", "Низкий"):
            priority = "Средний"
        self.state.setdefault("tasks", []).insert(0, {
            "id": f"t-{uuid4().hex}",
            "title": title,
            "subject_id": sub_id,
            "deadline": deadline,
            "time": tm,
            "priority": priority,
            "description": str(raw.get("description") or "").strip(),
            "status": "todo",
        })
        return True

    def _import_event_dict(self, raw: dict, valid_sub_ids: set[str]) -> bool:
        sub_id = str(raw.get("subject_id") or "general").strip()
        if sub_id not in valid_sub_ids:
            sub_id = "general"
        title = str(raw.get("title") or "").strip()
        if not title and sub_id == "general":
            title = str(raw.get("type") or "Событие").strip() or "Событие"
        today_dt = datetime.now().date()
        ev_date = as_date(raw.get("date"))
        day_val = str(raw.get("day") or "")
        if ev_date is None:
            if day_val in DAYS:
                ev_date = today_dt
            else:
                ev_date = today_dt
                day_val = DAYS[ev_date.weekday()]
        else:
            day_val = DAYS[ev_date.weekday()]
        tm = str(raw.get("time") or "14:00").strip()
        end_tm = str(raw.get("end_time") or "").strip()
        room = str(raw.get("room") or raw.get("place") or "").strip()
        recurrence = "weekly" if raw.get("recurrence") == "weekly" else "none"
        self.state.setdefault("schedule", []).append({
            "id": f"c-{uuid4().hex}",
            "title": title,
            "subject_id": sub_id,
            "date": ev_date.isoformat() if raw.get("date") else "",
            "day": day_val,
            "time": tm,
            "end_time": end_tm,
            "recurrence": recurrence,
            "until": str(raw.get("until") or ""),
            "type": str(raw.get("type") or "Событие"),
            "category": str(raw.get("category") or raw.get("type") or "Событие"),
            "room": room,
            "place": room,
            "notes": str(raw.get("notes") or "").strip(),
        })
        return True

    def _apply_shared_item(self, share: dict) -> int:
        kind = share.get("kind")
        payload = share.get("payload") if isinstance(share.get("payload"), dict) else {}
        valid_sub_ids = {str(s.get("id")) for s in self.state.get("subjects", []) if isinstance(s, dict)}
        added = 0

        if kind == "task":
            if self._import_task_dict(payload, valid_sub_ids):
                added = 1
        elif kind == "event":
            if self._import_event_dict(payload, valid_sub_ids):
                added = 1
        elif kind == "subject":
            raw_name = payload.get("name")
            if isinstance(raw_name, dict):
                names = dict(raw_name)
            elif raw_name:
                names = {k: str(raw_name) for k in ("ru", "kz", "en")}
            else:
                names = {k: str(share.get("title") or "Предмет") for k in ("ru", "kz", "en")}
            raw_short = payload.get("short")
            shorts = dict(raw_short) if isinstance(raw_short, dict) else {k: str(v)[:12] for k, v in names.items()}
            self.state.setdefault("subjects", []).append({
                "id": f"sub-{uuid4().hex}",
                "name": names,
                "short": shorts,
                "teacher": str(payload.get("teacher") or ""),
                "color": str(payload.get("color") or "#2F5BEA"),
                "grades": [],
                "materials": [dict(m) for m in (payload.get("materials") or []) if isinstance(m, dict)],
                "notes": str(payload.get("notes") or ""),
            })
            added = 1
        elif kind == "plan":
            for t in payload.get("tasks") or []:
                if isinstance(t, dict) and self._import_task_dict(t, valid_sub_ids):
                    added += 1
            for ev in payload.get("events") or []:
                if isinstance(ev, dict) and self._import_event_dict(ev, valid_sub_ids):
                    added += 1

        if added:
            self._save_safe()
            self.refresh_all()
        else:
            self._refresh_friends_badge()
        return added

    def _tray_open_ai(self):
        self._restore_from_tray()
        if self.state.get("is_authenticated"):
            self.open_ai_assistant()

    def open_ai_assistant(self):
        if self._ai_dialog is None:
            self._ai_dialog = AIAssistantDialog(
                self,
                get_state=lambda: self.state,
                on_apply_actions=self._apply_ai_actions_detailed,
                friends_manager=self.friends_manager,
            )
        self._ai_dialog.refresh_theme()
        self._ai_dialog.refresh_labels()
        self._ai_dialog.show()
        self._ai_dialog.raise_()
        self._ai_dialog.activateWindow()

    def _apply_ai_actions(self, actions: list[dict]) -> int:
        added, _, _ = self._apply_ai_actions_detailed(actions)
        return added

    def _apply_ai_actions_detailed(self, actions: list[dict]) -> tuple[int, list[str], list[str]]:
        lang = self.lang()
        valid_sub_ids = {str(s.get("id")) for s in self.state.get("subjects", []) if isinstance(s, dict)}
        valid_priorities = ("Высокий", "Средний", "Низкий")
        today_str = datetime.now().strftime("%Y-%m-%d")
        added_task_ids: list[str] = []
        added_event_ids: list[str] = []
        added_lines: list[str] = []
        skipped_lines: list[str] = []
        first_event_date = None

        sched_tab = {"kz": "Кесте", "en": "Schedule"}.get(lang, "Расписание")
        tasks_tab = {"kz": "Тапсырмалар", "en": "Tasks"}.get(lang, "Задачи")
        due_lbl = {"kz": "дейін", "en": "due"}.get(lang, "до")

        for act in actions[:10]:
            if not isinstance(act, dict):
                continue
            kind = act.get("action")
            sub_id = str(act.get("subject_id") or "general").strip()
            if sub_id not in valid_sub_ids:
                sub_id = "general"

            if kind == "add_task":
                title = str(act.get("title") or "").strip()
                if not title:
                    continue
                deadline = str(act.get("deadline") or today_str).strip()
                parsed_dl = as_date(deadline)
                if parsed_dl is None:
                    deadline = today_str
                    parsed_dl = datetime.now().date()
                tm = str(act.get("time") or "23:59").strip()
                try:
                    datetime.strptime(tm, "%H:%M")
                except ValueError:
                    tm = "23:59"
                dup = any(
                    isinstance(t, dict)
                    and t.get("status") != "done"
                    and str(t.get("title") or "").strip().lower() == title.lower()
                    and str(t.get("deadline") or "") == deadline
                    for t in self.state.get("tasks", [])
                )
                if dup:
                    skipped_lines.append(f"{tasks_tab} · {due_lbl} {parsed_dl:%d.%m.%Y} · «{title}»")
                    continue
                priority = str(act.get("priority") or "Средний").strip()
                if priority not in valid_priorities:
                    priority = "Средний"
                tid = f"t-{uuid4().hex}"
                self.state.setdefault("tasks", []).insert(0, {
                    "id": tid,
                    "title": title,
                    "subject_id": sub_id,
                    "deadline": deadline,
                    "time": tm,
                    "priority": priority,
                    "description": str(act.get("description") or "").strip(),
                    "status": "todo",
                })
                added_task_ids.append(tid)
                added_lines.append(f"{tasks_tab} · {due_lbl} {parsed_dl:%d.%m.%Y} {tm} · «{title}»")

            elif kind == "add_event":
                title = str(act.get("title") or "").strip()
                if not title and sub_id == "general":
                    continue
                ev_date_str = str(act.get("date") or today_str).strip()
                parsed_date = as_date(ev_date_str) or datetime.now().date()
                tm = str(act.get("time") or "14:00").strip()
                try:
                    start_dt = datetime.strptime(tm, "%H:%M")
                except ValueError:
                    tm = "14:00"
                    start_dt = datetime.strptime(tm, "%H:%M")
                end_tm = str(act.get("end_time") or "").strip()
                try:
                    end_dt = datetime.strptime(end_tm, "%H:%M")
                    if end_dt <= start_dt:
                        raise ValueError
                except ValueError:
                    end_dt = min(
                        start_dt.replace(hour=23, minute=59),
                        start_dt.replace(hour=min(23, start_dt.hour + 1), minute=start_dt.minute),
                    )
                    if end_dt <= start_dt:
                        end_dt = start_dt.replace(hour=23, minute=59)
                    end_tm = end_dt.strftime("%H:%M")
                dup = any(
                    isinstance(ev, dict)
                    and str(ev.get("date") or "") == parsed_date.isoformat()
                    and str(ev.get("time") or "") == tm
                    and str(ev.get("title") or "").strip().lower() == title.lower()
                    for ev in self.state.get("schedule", [])
                )
                if dup:
                    skipped_lines.append(f"{sched_tab} · {parsed_date:%d.%m.%Y} {tm}–{end_tm} · «{title}»")
                    continue
                recurrence = "weekly" if act.get("recurrence") == "weekly" else "none"
                room = str(act.get("room") or "").strip()
                eid = f"c-{uuid4().hex}"
                self.state.setdefault("schedule", []).append({
                    "id": eid,
                    "title": title,
                    "subject_id": sub_id,
                    "date": parsed_date.isoformat(),
                    "day": DAYS[parsed_date.weekday()],
                    "time": tm,
                    "end_time": end_tm,
                    "recurrence": recurrence,
                    "until": "",
                    "type": "Событие",
                    "category": "Событие",
                    "room": room,
                    "place": room,
                    "notes": str(act.get("notes") or "").strip(),
                })
                added_event_ids.append(eid)
                if first_event_date is None:
                    first_event_date = parsed_date
                added_lines.append(f"{sched_tab} · {parsed_date:%d.%m.%Y} {tm}–{end_tm} · «{title}»")

        added = len(added_task_ids) + len(added_event_ids)
        if added:
            self._push_undo("ai_batch_add", {"task_ids": added_task_ids, "event_ids": added_event_ids})
            self._save_safe()
            self.refresh_all()
            if first_event_date is not None and hasattr(self, "schedule_view"):
                self.schedule_view.set_date(first_event_date)
                self.switch_page(1)
            elif added_task_ids and self.pages.currentIndex() not in (0, 2):
                self.switch_page(2)
        return added, added_lines, skipped_lines

    def _shortcut_page(self, idx: int):
        if self.state.get("is_authenticated"):
            self.switch_page(idx)

    def _shortcut_undo(self):
        if not self.state.get("is_authenticated"):
            return
        focused = QApplication.focusWidget()
        if isinstance(focused, (QLineEdit, QTextEdit)):
            return
        self._undo_last_action()

    def _on_search_timeout(self):
        if not self.state.get("is_authenticated"):
            return
        idx = self.pages.currentIndex()
        if idx == 0:
            self.refresh_dashboard()
        elif idx == 1:
            self.refresh_schedule()
        elif idx == 2:
            self.refresh_tasks()
        elif idx == 3:
            self.refresh_subjects()

    def _push_undo(self, kind: str, payload):
        self._undo_stack.append((kind, payload))
        if len(self._undo_stack) > 20:
            self._undo_stack.pop(0)
        hint = {
            "kz": "Болдырмау үшін Ctrl+Z басыңыз",
            "en": "Press Ctrl+Z to undo",
        }.get(self.lang(), "Нажмите Ctrl+Z для отмены")
        self.statusBar().showMessage(hint, 5000)

    def _undo_last_action(self):
        if not self._undo_stack:
            return
        kind, payload = self._undo_stack.pop()
        if kind == "task_delete":
            self.state.setdefault("tasks", []).insert(0, payload)
        elif kind == "tasks_batch_delete":
            existing_ids = {t.get("id") for t in self.state.get("tasks", [])}
            for task in reversed(payload):
                if task.get("id") not in existing_ids:
                    self.state.setdefault("tasks", []).insert(0, task)
        elif kind == "schedule_delete":
            self.state.setdefault("schedule", []).append(payload)
        elif kind == "schedule_exdate":
            for item in self.state.get("schedule", []):
                if item.get("id") == payload.get("id"):
                    exdates = item.get("exdates")
                    if exdates and payload.get("date") in exdates:
                        exdates.remove(payload["date"])
                    break
        elif kind == "ai_batch_add":
            t_ids = set(payload.get("task_ids") or ())
            e_ids = set(payload.get("event_ids") or ())
            if t_ids:
                self.state["tasks"] = [t for t in self.state.get("tasks", []) if t.get("id") not in t_ids]
            if e_ids:
                self.state["schedule"] = [ev for ev in self.state.get("schedule", []) if ev.get("id") not in e_ids]
        self._save_safe()
        self.refresh_all()
        msg = {
            "kz": "Әрекет болдырылмады",
            "en": "Action undone",
        }.get(self.lang(), "Действие отменено")
        self.statusBar().showMessage(msg, 3000)

    def _restore_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _tray_new_task(self):
        self._restore_from_tray()
        if self.state.get("is_authenticated"):
            self.open_new_task()

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self._restore_from_tray()

    def _choose_avatar_dialog(self):
        u = self.state.setdefault("user", {})
        name = (u.get("name") or u.get("username") or "SD").strip()
        current = str(u.get("avatar") or "initials")
        dlg = AvatarPickerDialog(
            self,
            current_avatar=current,
            initials=self._make_initials(name),
            lang=self.lang(),
            dark=self.is_dark(),
        )
        if dlg.exec() == QDialog.Accepted:
            chosen = dlg.selected_avatar()
            u["avatar"] = chosen
            username = str(u.get("username") or "").strip()
            if username and hasattr(self.login_page, "auth"):
                self.login_page.auth.set_avatar(username, chosen)
            self._save_safe()
            self._sync_profile_preview()
            self.refresh_sidebar_user()
            if getattr(self, "_friends_dialog", None) is not None:
                self._friends_dialog.refresh_data()

    def _change_password_dialog(self):
        username = str(self.state.get("user", {}).get("username") or "").strip()
        lang = self.lang()
        if not username:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle({"kz": "Құпиясөзді өзгерту", "en": "Change Password"}.get(lang, "Сменить пароль"))
        dlg.setMinimumWidth(380)
        form = QFormLayout(dlg)
        old_ed = QLineEdit()
        old_ed.setEchoMode(QLineEdit.EchoMode.Password)
        new_ed = QLineEdit()
        new_ed.setEchoMode(QLineEdit.EchoMode.Password)
        conf_ed = QLineEdit()
        conf_ed.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow({"kz": "Ағымдағы құпиясөз", "en": "Current password"}.get(lang, "Текущий пароль"), old_ed)
        form.addRow({"kz": "Жаңа құпиясөз", "en": "New password"}.get(lang, "Новый пароль"), new_ed)
        form.addRow({"kz": "Қайталаңыз", "en": "Confirm"}.get(lang, "Подтверждение"), conf_ed)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText(tr(lang, "save"))
        buttons.button(QDialogButtonBox.Cancel).setText(tr(lang, "cancel"))
        buttons.rejected.connect(dlg.reject)

        def submit():
            auth = getattr(self.login_page, "auth", None) or AuthManager()
            ok, msg = auth.change_password(username, old_ed.text(), new_ed.text(), conf_ed.text())
            if ok:
                QMessageBox.information(dlg, "StudyDesk", msg)
                dlg.accept()
            else:
                QMessageBox.warning(dlg, "StudyDesk", msg)

        buttons.accepted.connect(submit)
        form.addRow(buttons)
        dlg.exec()

    def _export_backup(self):
        lang = self.lang()
        default_name = f"StudyDesk_backup_{datetime.now():%Y%m%d}.json"
        path, _ = QFileDialog.getSaveFileName(
            self,
            {"kz": "Резервтік көшірме", "en": "Export backup"}.get(lang, "Экспорт резервной копии"),
            default_name,
            "JSON (*.json)",
        )
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        payload = {
            "version": 1,
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "user": {k: self.state.get("user", {}).get(k, "") for k in ("name", "group", "email")},
            "settings": dict(self.state.get("settings", {})),
            "subjects": self.state.get("subjects", []),
            "schedule": self.state.get("schedule", []),
            "tasks": self.state.get("tasks", []),
        }
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            QMessageBox.information(
                self, "StudyDesk",
                {"kz": "Резервтік көшірме сақталды.", "en": "Backup saved."}.get(lang, "Резервная копия сохранена."),
            )
        except OSError as exc:
            QMessageBox.warning(self, "StudyDesk", str(exc))

    def _import_backup(self):
        lang = self.lang()
        path, _ = QFileDialog.getOpenFileName(
            self,
            {"kz": "Көшірмені қалпына келтіру", "en": "Import backup"}.get(lang, "Импорт резервной копии"),
            "",
            "JSON (*.json)",
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or not all(isinstance(data.get(k), list) for k in ("subjects", "schedule", "tasks")):
                raise ValueError("Invalid backup structure")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "StudyDesk", str(exc))
            return
        confirm = {
            "kz": "Ағымдағы пәндер, кесте және тапсырмалар көшірмеден ауыстырылады. Жалғастыру керек пе?",
            "en": "Current subjects, schedule, and tasks will be replaced with the backup. Continue?",
        }.get(lang, "Текущие предметы, расписание и задачи будут заменены данными из копии. Продолжить?")
        if QMessageBox.question(self, "StudyDesk", confirm, QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self.state["subjects"] = data["subjects"]
        self.state["schedule"] = data["schedule"]
        self.state["tasks"] = data["tasks"]
        if isinstance(data.get("settings"), dict):
            self.state["settings"] = {**self.state.get("settings", {}), **data["settings"]}
        self._save_safe()
        self._sync_profile_fields_from_state()
        self.apply_theme()
        self.refresh_all()
        QMessageBox.information(
            self, "StudyDesk",
            {"kz": "Деректер қалпына келтірілді.", "en": "Backup restored."}.get(lang, "Данные восстановлены."),
        )

    def closeEvent(self, event):
        self._save_safe()
        if getattr(self, "_ai_dialog", None) is not None:
            self._ai_dialog.reset_session()
            self._ai_dialog.close()
        if getattr(self, "_friends_dialog", None) is not None:
            self._friends_dialog.close()
        for timer in (
            getattr(self, "reminder_timer", None),
            getattr(self, "_search_timer", None),
            getattr(getattr(self, "dashboard_view", None), "_timer", None),
            getattr(getattr(self, "login_page", None), "_anim_timer", None),
        ):
            if timer is not None:
                timer.stop()
        if hasattr(self, "_tray"):
            self._tray.hide()
        super().closeEvent(event)


    def check_reminders(self):
        if not self.state.get("is_authenticated"):
            return
        now = datetime.now()
        settings = self.state.get("settings", {})
        for task in self.state.get("tasks", []):
            if task.get("status") == "done":
                continue
            try:
                deadline = datetime.strptime(f"{task['deadline']} {task.get('time', '23:59')}", "%Y-%m-%d %H:%M")
            except (KeyError, ValueError):
                continue
            seconds = (deadline - now).total_seconds()
            if seconds < 0:
                continue
            kind = None
            if settings.get("remind_1h") and seconds <= 3600:
                kind = "1h"
            elif settings.get("remind_day") and deadline.date() == now.date():
                kind = "day"
            elif settings.get("remind_24h") and seconds <= 86400:
                kind = "24h"
            identity = (self.state["user"].get("username"), task.get("id"), deadline.isoformat(), kind)
            if kind and identity not in self._reminded:
                self._reminded.add(identity)
                text = f"{task.get('title', '')} — {deadline:%d.%m %H:%M}"
                self.statusBar().showMessage(text, 30000)
                if self._tray.isVisible():
                    self._tray.showMessage("StudyDesk", text, QSystemTrayIcon.Information, 10000)

        for ev in events_on(self.state.get("schedule", []), now.date()):
            tm = ev.get("time")
            if not tm:
                continue
            try:
                ev_dt = datetime.strptime(f"{now.date().isoformat()} {tm}", "%Y-%m-%d %H:%M")
            except ValueError:
                continue
            seconds = (ev_dt - now).total_seconds()
            if 0 <= seconds <= 900:
                identity = (self.state["user"].get("username"), "sched", ev.get("id"), ev_dt.isoformat())
                if identity not in self._reminded:
                    self._reminded.add(identity)
                    title = self.schedule_view.event_title(ev) if hasattr(self, "schedule_view") else (ev.get("title") or "")
                    room = f" ({ev['room']})" if ev.get("room") else ""
                    text = f"{tm} · {title}{room}"
                    self.statusBar().showMessage(text, 30000)
                    if self._tray.isVisible():
                        self._tray.showMessage("StudyDesk", text, QSystemTrayIcon.Information, 10000)
