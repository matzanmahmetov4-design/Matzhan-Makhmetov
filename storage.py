import json
import os
import shutil
import tempfile
from datetime import datetime, timedelta
from typing import Optional
from uuid import uuid4

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_FILE = os.path.join(BASE_DIR, "studydesk_data.json")
USERS_DATA_FILE = os.path.join(BASE_DIR, "studydesk_users_data.json")
ATTACHMENTS_DIR = os.path.join(BASE_DIR, "task_photos")
ALLOWED_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp")
MAX_PHOTO_BYTES = 15 * 1024 * 1024


def _is_valid_image_header(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return False
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    if head.startswith(b"\xff\xd8\xff"):
        return True
    if head.startswith((b"GIF87a", b"GIF89a")):
        return True
    if head.startswith(b"BM"):
        return True
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return True
    return False


def import_task_photo(src_path: str) -> str:
    """Copy an image file into task_photos and return a stored path."""
    if not src_path or not os.path.isfile(src_path):
        raise ValueError("Файл изображения не найден.")
    ext = os.path.splitext(src_path)[1].lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise ValueError("Поддерживаются только изображения (PNG, JPG, BMP, GIF, WEBP).")
    if os.path.getsize(src_path) > MAX_PHOTO_BYTES:
        raise ValueError("Размер изображения не должен превышать 15 МБ.")
    if not _is_valid_image_header(src_path):
        raise ValueError("Файл повреждён или не является корректным изображением.")
    os.makedirs(ATTACHMENTS_DIR, exist_ok=True)
    dest = os.path.join(ATTACHMENTS_DIR, f"{uuid4().hex}{ext}")
    shutil.copy2(src_path, dest)
    try:
        rel = os.path.relpath(dest, BASE_DIR)
        if not rel.startswith(".."):
            return rel
    except ValueError:
        pass
    return dest


def resolve_task_photo(stored_path: str) -> str:
    if not stored_path:
        return ""
    if os.path.isabs(stored_path):
        return stored_path
    return os.path.join(BASE_DIR, stored_path)


def rel_date(days_offset: int) -> str:
    return (datetime.now() + timedelta(days=days_offset)).strftime("%Y-%m-%d")


def default_settings() -> dict:
    return {
        "lang": "ru",
        "dark_theme": False,
        "remind_24h": True,
        "remind_day": True,
        "remind_1h": True,
        "auto_focus": False,
    }


def empty_state(user_info: Optional[dict] = None, settings: Optional[dict] = None) -> dict:
    u = user_info if isinstance(user_info, dict) else {}
    s = settings if isinstance(settings, dict) else {}
    return {
        "is_authenticated": False,
        "user": {
            "name": str(u.get("name") or u.get("full_name") or "").strip(),
            "group": str(u.get("group") or "").strip(),
            "email": str(u.get("email") or "").strip(),
            "username": str(u.get("username") or "").strip(),
            "avatar": str(u.get("avatar") or "initials").strip() or "initials",
        },
        "settings": {**default_settings(), **s},
        "week_index": 0,
        "subjects": [],
        "schedule": [],
        "tasks": [],
    }


def default_state() -> dict:
    return {
        "is_authenticated": False,
        "user": {
            "name": "Махметов Матжан",
            "group": "ИС 24Б, Группа: 2",
            "email": "matzhan@studydesk.kz",
            "username": "",
            "avatar": "initials",
        },
        "settings": default_settings(),
        "week_index": 0,
        "subjects": [
            {
                "id": "sub-prog",
                "name": {"ru": "Программирование", "kz": "Бағдарламалау", "en": "Programming"},
                "short": {"ru": "Прогр.", "kz": "Бағд.", "en": "Prog."},
                "teacher": "Касымов А.К.",
                "color": "#2F5BEA",
                "grades": [
                    {"title": "Лабораторная работа №6", "score": 90},
                    {"title": "Лабораторная работа №7", "score": 86},
                ],
                "materials": [
                    {"title": "Конспект лекций: ООП и архитектура", "url": "https://docs.studydesk.kz/oop"},
                    {"title": "Методичка к лабораторной работе №8", "url": "https://docs.studydesk.kz/lab8"},
                ],
                "notes": "Подготовить отчёт по лабораторной работе №8 и приложить скриншоты интерфейса.",
            },
            {
                "id": "sub-db",
                "name": {"ru": "Базы данных", "kz": "Деректер қоры", "en": "Databases"},
                "short": {"ru": "БД", "kz": "ДҚ", "en": "DB"},
                "teacher": "Куспанова Е.Б.",
                "color": "#16A34A",
                "grades": [
                    {"title": "Проектирование ER-диаграммы", "score": 82},
                    {"title": "SQL-запросы и нормализация", "score": 76},
                ],
                "materials": [
                    {"title": "Справочник по PostgreSQL", "url": "https://postgresql.org/docs"},
                ],
                "notes": "Повторить 3-ю нормальную форму перед СРСП по методам проектирования БД.",
            },
            {
                "id": "sub-eng",
                "name": {"ru": "Английский язык", "kz": "Ағылшын тілі", "en": "English Language"},
                "short": {"ru": "Англ.", "kz": "Ағылш.", "en": "Eng."},
                "teacher": "Есимханова А.С. (Academic English)",
                "color": "#7C3AED",
                "grades": [
                    {"title": "Academic Essay", "score": 94},
                    {"title": "Speaking Presentation", "score": 90},
                ],
                "materials": [
                    {"title": "Vocabulary List: IT & Design", "url": "https://docs.studydesk.kz/eng-vocab"},
                ],
                "notes": "Подготовить презентацию на 5 минут по теме UI/UX дизайна.",
            },
            {
                "id": "sub-phys",
                "name": {"ru": "Физика", "kz": "Физика", "en": "Physics"},
                "short": {"ru": "Физика", "kz": "Физика", "en": "Physics"},
                "teacher": "Ахметова Е.С.",
                "color": "#F59E0B",
                "grades": [
                    {"title": "Лабораторная работа №4", "score": 74},
                ],
                "materials": [
                    {"title": "Сборник формул по механике", "url": "https://docs.studydesk.kz/physics"},
                ],
                "notes": "Оформить расчёты погрешностей для лабораторной работы №5.",
            },
        ],
        "schedule": [
            {"id": "c1", "day": "Пн", "time": "09:00", "subject_id": "sub-prog", "room": "Ауд. 305", "type": "Лекция"},
            {"id": "c2", "day": "Пн", "time": "13:00", "subject_id": "sub-db", "room": "Комп. класс 201", "type": "Лабораторная работа"},
            {"id": "c3", "day": "Вт", "time": "09:00", "subject_id": "sub-db", "room": "Ауд. 410", "type": "Лекция"},
            {"id": "c4", "day": "Вт", "time": "11:00", "subject_id": "sub-eng", "room": "Ауд. 112", "type": "Практика"},
            {"id": "c5", "day": "Вт", "time": "15:00", "subject_id": "sub-phys", "room": "Лаб. 104", "type": "Лабораторная работа"},
            {"id": "c6", "day": "Ср", "time": "11:00", "subject_id": "sub-eng", "room": "Ауд. 112", "type": "Практика"},
            {"id": "c7", "day": "Ср", "time": "15:00", "subject_id": "sub-prog", "room": "Комп. класс 302", "type": "Лабораторная работа"},
            {"id": "c8", "day": "Чт", "time": "09:00", "subject_id": "sub-prog", "room": "Комп. класс 302", "type": "Практика"},
            {"id": "c9", "day": "Чт", "time": "13:00", "subject_id": "sub-phys", "room": "Ауд. 215", "type": "Лекция"},
            {"id": "c10", "day": "Пт", "time": "09:00", "subject_id": "sub-db", "room": "Комп. класс 201", "type": "Практика"},
            {"id": "c11", "day": "Пт", "time": "13:00", "subject_id": "sub-phys", "room": "Ауд. 215", "type": "Практика"},
        ],
        "tasks": [
            {
                "id": "t1",
                "title": "Лабораторная работа №8",
                "subject_id": "sub-prog",
                "description": "Разработать интерфейс StudyDesk и проверить сценарии.",
                "deadline": rel_date(1),
                "time": "23:59",
                "priority": "Высокий",
                "status": "todo",
            },
            {
                "id": "t2",
                "title": "СРСП по методам",
                "subject_id": "sub-db",
                "description": "Составить реляционную схему базы данных учебного процесса.",
                "deadline": rel_date(2),
                "time": "18:00",
                "priority": "Высокий",
                "status": "todo",
            },
            {
                "id": "t3",
                "title": "Презентация по проекту",
                "subject_id": "sub-eng",
                "description": "Подготовить слайды на английском языке о концепции StudyDesk.",
                "deadline": rel_date(5),
                "time": "12:00",
                "priority": "Средний",
                "status": "todo",
            },
            {
                "id": "t4",
                "title": "Отчёт по Figma",
                "subject_id": "sub-prog",
                "description": "Оформить Style Guide и описание экранов.",
                "deadline": rel_date(3),
                "time": "23:59",
                "priority": "Высокий",
                "status": "inprogress",
            },
            {
                "id": "t5",
                "title": "Курсовой проект (этап 1)",
                "subject_id": "sub-db",
                "description": "Проанализировать аналоги и сформировать требования.",
                "deadline": rel_date(9),
                "time": "23:59",
                "priority": "Средний",
                "status": "inprogress",
            },
            {
                "id": "t6",
                "title": "Лабораторная работа №7",
                "subject_id": "sub-prog",
                "description": "Сдана и проверена преподавателем.",
                "deadline": rel_date(-3),
                "time": "23:59",
                "priority": "Средний",
                "status": "done",
            },
            {
                "id": "t7",
                "title": "Эссе по английскому",
                "subject_id": "sub-eng",
                "description": "Эссе на тему Digital Tools for Students.",
                "deadline": rel_date(-2),
                "time": "20:00",
                "priority": "Низкий",
                "status": "done",
            },
        ],
    }


def _atomic_write(path: str, data: dict) -> None:
    directory = os.path.dirname(path)
    fd, temporary = tempfile.mkstemp(prefix="studydesk-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _load_users_store() -> dict:
    if os.path.exists(USERS_DATA_FILE):
        try:
            with open(USERS_DATA_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                return raw
        except (OSError, ValueError) as exc:
            raise RuntimeError("Не удалось прочитать данные пользователей. Исходный файл сохранён.") from exc
    return {}


def _save_users_store(store: dict) -> None:
    _atomic_write(USERS_DATA_FILE, store)


def load_user_state(username: str, is_new: bool = False, user_info: Optional[dict] = None) -> dict:
    clean_user = (username or "").strip().lower()
    store = _load_users_store()

    if is_new or not clean_user:
        st = empty_state(user_info=user_info)
        st["is_authenticated"] = True
        if clean_user:
            store[clean_user] = {
                k: v for k, v in st.items() if k != "is_authenticated"
            }
            _save_users_store(store)
        return st

    if clean_user in store and isinstance(store[clean_user], dict):
        saved = store[clean_user]
        st = empty_state(user_info=user_info or saved.get("user"))
        st.update(saved)
        st["settings"] = {**default_settings(), **saved.get("settings", {})}
        st["user"] = {**st["user"], **saved.get("user", {})}
        st["user"]["username"] = username.strip()
        st["is_authenticated"] = True
        return st

    # Пользователь уже зарегистрирован в AuthManager, но отдельного файла данных ещё нет — стартуем пустым
    st = empty_state(user_info=user_info or {"username": username.strip()})
    st["is_authenticated"] = True
    store[clean_user] = {k: v for k, v in st.items() if k != "is_authenticated"}
    _save_users_store(store)
    return st


def save_user_state(data: dict) -> None:
    if not isinstance(data, dict):
        return
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    username = str(user.get("username") or "").strip().lower()
    if not username:
        save_data(data)
        return

    store = _load_users_store()
    payload = {k: v for k, v in data.items() if k not in ("is_authenticated", "is_new_registration", "just_registered")}
    store[username] = payload
    _save_users_store(store)


def load_data() -> dict:
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            base = default_state()
            base.update(data)
            base["settings"] = {**base["settings"], **data.get("settings", {})}
            base["user"] = {**base["user"], **data.get("user", {})}
            return base
        except Exception:
            pass
    return default_state()


def save_data(data: dict) -> None:
    _atomic_write(DATA_FILE, data)