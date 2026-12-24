"""Calendar regression suite. Uses real Qt dialogs and isolated account files."""
import os
import sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import calendar
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import QDate, QTime, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
from app.db import storage
from app.db.auth_manager import AuthManager
from app.models.calendar_events import events_on, conflict, calendar_ics
from app.ui.main_window import MainWindow
from app.ui.schedule_dialog import ScheduleDialog


def run():
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        storage.DATA_FILE = str(root / "state.json")
        storage.USERS_DATA_FILE = str(root / "users.json")
        auth = AuthManager(str(root / "auth.db"))
        assert auth.register("calendar", "Calendar Tester", "password1", "password1")[0]
        with patch("app.ui.login_dialog.AuthManager", return_value=auth):
            window = MainWindow()
        window.login_page._apply_user_to_state({"username": "calendar", "full_name": "Calendar Tester"}, is_new=True)
        window._on_auth_success()
        window.switch_page(1)
        view = window.schedule_view
        # Year -> January -> January 5 -> actual Add button -> actual validated dialog.
        view.set_date(date(2026, 12, 1))
        view._set_mode("year")
        view.navigate(1)
        assert view._year == 2027
        view._on_year_cell_clicked(0, 0)
        assert view._view_mode == "month" and view._month == 1
        slot = next(key for key, day in view._month_dates.items() if day == date(2027, 1, 5))
        view._on_month_cell_clicked(*slot)
        assert view.selected_date == date(2027, 1, 5)

        def fill():
            dialog = app.activeModalWidget()
            assert isinstance(dialog, ScheduleDialog)
            assert dialog.date_edit.date() == QDate(2027, 1, 5)
            dialog.title_edit.setText("January exam")
            dialog.time_edit.setTime(QTime(10, 30))
            dialog.end_edit.setTime(QTime(12, 0))
            dialog.notes_edit.setPlainText("Bring student ID")
            dialog.room_ed.setText("Room 305")
            dialog._validate_and_accept()
        QTimer.singleShot(0, fill)
        view.day_add_btn.click()
        assert len(window.state["schedule"]) == 1
        event = window.state["schedule"][0]
        assert event["date"] == "2027-01-05" and event["recurrence"] == "none"
        assert "January exam" in view.month_table.item(*slot).text()
        assert len(view._day_events) == 1
        assert len(events_on(window.state["schedule"], date(2027, 1, 5))) == 1
        assert not events_on(window.state["schedule"], date(2027, 1, 12))
        assert not events_on(window.state["schedule"], date(2028, 1, 5))
        view._set_mode("week")
        assert any(event in group for group in view._week_slot_map.values())
        view.navigate(1)
        assert not any(event in group for group in view._week_slot_map.values())
        view.set_date(date(2027, 1, 1))
        view._set_mode("list")
        assert len(view._agenda_events) == 1 and view._agenda_events[0][0] == date(2027, 1, 5)
        view._set_mode("year")
        assert "1" in view.year_table.item(0, 0).text()
        assert "0" in view.year_table.item(0, 1).text()
        # Date/end date for weekly recurrence, including Sunday and legacy data.
        weekly = {"id": "weekly", "date": "2027-01-03", "day": "Вс", "time": "09:00", "end_time": "10:00", "title": "Sunday lesson", "recurrence": "weekly", "until": "2027-01-17"}
        assert not events_on([weekly], date(2026, 12, 27))
        assert events_on([weekly], date(2027, 1, 3))
        assert events_on([weekly], date(2027, 1, 17))
        assert not events_on([weekly], date(2027, 1, 24))
        legacy = {"id": "old", "day": "Вс", "time": "14:00", "subject_id": "general"}
        assert events_on([legacy], date(2027, 1, 3))
        # Overlapping events remain individually visible in the day and agenda lists.
        same_time = {**event, "id": "overlap", "title": "Second exam"}
        assert conflict(same_time, [event]) is not None
        assert conflict(event, [event]) is None
        adjacent = {**event, "id": "adjacent", "time": "12:00", "end_time": "13:00"}
        assert conflict(adjacent, [event]) is None
        expired = {**weekly, "until": "2027-01-03"}
        late = {**weekly, "id": "late", "date": "2027-01-10"}
        assert conflict(late, [expired]) is None
        window.state["schedule"].extend([weekly, legacy, same_time])
        view.set_date(date(2027, 1, 5))
        view._set_mode("month")
        assert len(view._day_events) == 2
        assert "Second exam" in view.month_table.item(*slot).text()
        view._set_mode("week")
        assert any(len(group) == 2 for group in view._week_slot_map.values())
        # Search and all calendar modes preserve dates.
        view.refresh("Second exam")
        assert len(view._day_events) == 1
        view.refresh("")
        # Edit the original event through its actual dialog and move it to February.
        def move_event():
            dialog = app.activeModalWidget()
            dialog.date_edit.setDate(QDate(2027, 2, 5))
            dialog._validate_and_accept()
        QTimer.singleShot(0, move_event)
        window.edit_class_dialog(event)
        assert event["date"] == "2027-02-05"
        assert not any(item["id"] == event["id"] for item in events_on(window.state["schedule"], date(2027, 1, 5)))
        # Export uses all current filtered entries and recurrence rules.
        export_path = root / "calendar.ics"
        with patch("app.ui.schedule_view.QFileDialog.getSaveFileName", return_value=(str(export_path), "")), patch.object(QMessageBox, "information"):
            view.export_calendar()
        data = export_path.read_text(encoding="utf-8")
        assert "DTSTART:20270205T103000" in data and "RRULE:FREQ=WEEKLY" in data
        assert "Bring student ID" in data and "Room 305" in data
        assert all(len(line.encode("utf-8")) <= 75 for line in data.splitlines())
        # Persist and sign in again, without a migration to repeated weekday-only data.
        window._save_safe()
        window._do_logout()
        window.login_page._apply_user_to_state({"username": "calendar", "full_name": "Calendar Tester"})
        window._on_auth_success()
        assert len(events_on(window.state["schedule"], date(2027, 2, 5))) == 1
        # Delete a dated event through the editor, with explicit delete confirmation.
        current = next(item for item in window.state["schedule"] if item["id"] == event["id"])
        QTimer.singleShot(0, lambda: app.activeModalWidget()._on_delete())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            window.edit_class_dialog(current)
        assert not any(item["id"] == event["id"] for item in window.state["schedule"])
        # Regression: end-of-month and leap-year navigation.
        view.set_date(date(2028, 1, 31)); view._set_mode("month"); view.navigate(1)
        assert view.selected_date == date(2028, 2, 29)
        view.set_date(date(2027, 12, 31)); view.navigate(1)
        assert view.selected_date == date(2028, 1, 31)
        for lang in ("ru", "kz", "en"):
            window.change_lang(lang)
            for dark in (False, True):
                window.toggle_dark_theme(dark)
                for mode in ("week", "month", "year", "list"):
                    view._set_mode(mode)
        window.reminder_timer.stop()
        window._tray.hide()
    print("PASS: year -> Jan 5 2027 -> add/edit/delete; month/week/list; weekly limits; Sundays; overlaps; search; ICS; restart; leap years; 3 languages / 2 themes")


if __name__ == "__main__":
    run()
