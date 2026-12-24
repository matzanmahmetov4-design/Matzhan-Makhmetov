"""Regression checks using isolated temporary data, without changing real accounts."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
from PySide6.QtCore import QTimer
from app.db import storage
from app.db.auth_manager import AuthManager
from app.ui.main_window import MainWindow
from app.ui.subject_form import SubjectForm
from app.ui.subject_dialog import SubjectDialog
from app.ui.task_dialog import TaskDialog
from app.ui.schedule_dialog import ScheduleDialog


def run():
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        storage.DATA_FILE = str(Path(tmp) / "data.json")
        storage.USERS_DATA_FILE = str(Path(tmp) / "users.json")
        auth = AuthManager(str(Path(tmp) / "auth.db"))
        assert auth.register("testone", "Test One", "password1", "password1")[0]
        assert auth.login("TESTONE", "password1")[0]
        assert not auth.login("testone", "wrong")[0]
        with patch("app.ui.login_dialog.AuthManager", return_value=auth):
            window = MainWindow()
        assert window.pages.count() == 5
        window.login_page._apply_user_to_state({"username": "testone", "full_name": "Test One"}, is_new=True)
        window._on_auth_success()
        assert window.state["subjects"] == []
        # Drive the actual Add Subject action and modal form.
        def fill_subject():
            dialog = app.activeModalWidget()
            assert isinstance(dialog, SubjectForm)
            dialog.name_edit.setText("Programming")
            dialog.teacher_edit.setText("Teacher")
            dialog.accept()
        QTimer.singleShot(0, fill_subject)
        window.add_subject_dialog()
        assert len(window.state["subjects"]) == 1
        subject = window.state["subjects"][0]
        def fill_card():
            dialog = app.activeModalWidget()
            assert isinstance(dialog, SubjectDialog)
            dialog.g_title.setText("Lab 1")
            dialog._add_grade()
            dialog.m_title.setText("Python")
            dialog.m_url.setText("https://docs.python.org/3/")
            dialog._add_material()
            dialog.notes_edit.setPlainText("Saved note")
            dialog.accept()
        QTimer.singleShot(0, fill_card)
        window.open_subject(subject)
        assert subject["notes"] == "Saved note" and len(subject["grades"]) == 1
        def fill_task():
            dialog = app.activeModalWidget()
            assert isinstance(dialog, TaskDialog)
            dialog.title_edit.setText("Complete lab")
            dialog._validate_and_accept()
        QTimer.singleShot(0, fill_task)
        window.open_new_task()
        task = window.state["tasks"][0]
        window.set_task_status(task["id"], "inprogress")
        assert task["status"] == "inprogress"
        # Validation leaves bad input unaccepted.
        dialog = TaskDialog(window, [], "ru")
        dialog.title_edit.setText("Bad date")
        dialog.deadline_edit.setText("2026-99-99")
        with patch.object(QMessageBox, "warning") as warning:
            dialog._validate_and_accept()
            assert warning.called and dialog.result() != QDialog.Accepted
        from PySide6.QtCore import QTime
        event = ScheduleDialog(window, [subject], "ru")
        event.title_edit.setText("Lesson")
        event.time_edit.setTime(QTime(15, 0))
        event.end_edit.setTime(QTime(14, 0))
        with patch.object(QMessageBox, "warning") as warning:
            event._validate_and_accept()
            assert warning.called and event.result() != QDialog.Accepted
        event.time_edit.setTime(QTime(8, 30))
        event._validate_and_accept()
        assert event.result() == QDialog.Accepted
        window.state["settings"]["dark_theme"] = True
        window.state["settings"]["lang"] = "kz"
        window._save_safe()
        saved = storage.load_user_state("testone")
        assert saved["subjects"][0]["notes"] == "Saved note"
        assert saved["tasks"][0]["status"] == "inprogress"
        assert saved["settings"]["lang"] == "kz"
        assert storage.load_user_state("testtwo", is_new=True)["tasks"] == []
        window._do_logout()
        window.login_page._apply_user_to_state({"username": "testone", "full_name": "Test One"})
        window._on_auth_success()
        assert window.lang() == "kz" and window.is_dark()
        for lang in ("ru", "kz", "en"):
            window.change_lang(lang)
            for index in range(5):
                window.switch_page(index)
                window.refresh_all()
        QTimer.singleShot(0, lambda: app.activeModalWidget()._mark_delete())
        window.edit_task_dialog(window.state["tasks"][0])
        assert window.state["tasks"] == []
        # Corrupt stores are preserved instead of overwritten on next save.
        Path(storage.USERS_DATA_FILE).write_text("broken", encoding="utf-8")
        try:
            storage.save_user_state(window.state)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Corrupt data must not be overwritten")
        assert Path(storage.USERS_DATA_FILE).read_text() == "broken"
        window.reminder_timer.stop()
        window._tray.hide()
    print("PASS: registration, login, subjects, grades, materials, notes, tasks, validation, isolated saving, preferences, 5 screens / 3 languages, corruption protection")


if __name__ == "__main__":
    run()
