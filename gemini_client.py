"""Google Gemini REST client (Vertex AI Express Mode + AI Studio) and StudyDesk context builder."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
from typing import Optional
import urllib.error
import urllib.request

from app.models.calendar_events import DAYS, events_on

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"

_ACTION_BLOCK_RE = re.compile(
    r"```studydesk-action\s*(.*?)\s*```",
    re.DOTALL | re.IGNORECASE,
)


class GeminiError(RuntimeError):
    """User-friendly error raised when calling the Gemini API fails."""


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                val = val[1:-1]
            values[key] = val
    except OSError:
        return values
    return values


def load_api_key(override: str = "") -> str:
    if override and override.strip():
        return override.strip()
    env_val = os.getenv("GEMINI_API_KEY", "").strip()
    if env_val:
        return env_val
    return _parse_env_file(ENV_FILE).get("GEMINI_API_KEY", "").strip()


def save_api_key(api_key: str) -> None:
    clean_key = (api_key or "").strip()
    lines: list[str] = []
    found = False
    if ENV_FILE.exists():
        try:
            for raw_line in ENV_FILE.read_text(encoding="utf-8").splitlines():
                if raw_line.strip().startswith("GEMINI_API_KEY="):
                    lines.append(f"GEMINI_API_KEY={clean_key}")
                    found = True
                else:
                    lines.append(raw_line)
        except OSError:
            lines = []
    if not found:
        lines.append(f"GEMINI_API_KEY={clean_key}")
    ENV_FILE.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def _subject_name(subject: dict, lang: str) -> str:
    raw = subject.get("name", "")
    if isinstance(raw, dict):
        return str(raw.get(lang) or raw.get("ru") or raw.get("en") or "")
    return str(raw or "")


def _truncate(text: str, limit: int) -> str:
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1] + "…"


def build_study_context(state: dict, lang: str = "ru", friends_manager=None) -> str:
    now = datetime.now()
    today = now.date()
    weekday_label = DAYS[today.weekday()]
    user = state.get("user", {}) if isinstance(state.get("user"), dict) else {}
    subjects = state.get("subjects", []) if isinstance(state.get("subjects"), list) else []
    tasks = state.get("tasks", []) if isinstance(state.get("tasks"), list) else []
    schedule = state.get("schedule", []) if isinstance(state.get("schedule"), list) else []

    sub_by_id = {str(s.get("id")): _subject_name(s, lang) for s in subjects if isinstance(s, dict)}

    lines = [
        f"Current datetime: {now:%Y-%m-%d %H:%M} ({weekday_label})",
        f"Student: {user.get('name') or '—'} | Group: {user.get('group') or '—'}",
        "",
        "=== SUBJECTS ===",
    ]
    if not subjects:
        lines.append("(none)")
    else:
        for s in subjects[:25]:
            if not isinstance(s, dict):
                continue
            sid = s.get("id", "")
            sname = _subject_name(s, lang)
            teacher = s.get("teacher") or "—"
            grades = s.get("grades") or []
            if grades:
                scores = [g.get("score", 0) for g in grades if isinstance(g, dict)]
                avg = round(sum(scores) / len(scores), 1) if scores else 0
                grade_items = ", ".join(
                    f"{g.get('title', '')}: {g.get('score', 0)}"
                    for g in grades if isinstance(g, dict)
                )
                grade_str = f"avg={avg} ({grade_items})"
            else:
                grade_str = "no grades"
            notes = _truncate(s.get("notes", ""), 200)
            lines.append(f"- [id={sid}] {sname} | Teacher: {teacher} | Grades: {grade_str}")
            if notes:
                lines.append(f"  Notes: {notes}")

    lines.extend(["", "=== TASKS ==="])
    if not tasks:
        lines.append("(none)")
    else:
        sorted_tasks = sorted(
            (t for t in tasks if isinstance(t, dict)),
            key=lambda t: (
                1 if t.get("status") == "done" else 0,
                t.get("deadline") or "9999-12-31",
                t.get("time") or "23:59",
            ),
        )
        for t in sorted_tasks[:40]:
            status = t.get("status", "todo")
            dl = t.get("deadline", "")
            tm = t.get("time", "23:59")
            overdue = ""
            if status != "done" and dl:
                try:
                    dl_dt = datetime.strptime(f"{dl} {tm}", "%Y-%m-%d %H:%M")
                    if dl_dt < now:
                        overdue = " [OVERDUE]"
                except ValueError:
                    pass
            sid = str(t.get("subject_id", "general"))
            sname = sub_by_id.get(sid, "No subject")
            prio = t.get("priority", "Средний")
            desc = _truncate(t.get("description", ""), 160)
            lines.append(
                f"- [id={t.get('id', '')}] {t.get('title', '')} | Subject: {sname} | "
                f"Due: {dl} {tm}{overdue} | Priority: {prio} | Status: {status}"
            )
            if desc:
                lines.append(f"  Desc: {desc}")

    lines.extend(["", "=== SCHEDULE (TODAY + NEXT 7 DAYS) ==="])
    any_event = False
    for offset in range(8):
        day = today + timedelta(days=offset)
        day_events = events_on(schedule, day)
        if not day_events:
            continue
        any_event = True
        tag = " (TODAY)" if offset == 0 else (" (TOMORROW)" if offset == 1 else "")
        lines.append(f"{day.isoformat()} {DAYS[day.weekday()]}{tag}:")
        for ev in day_events:
            title = str(ev.get("title") or "").strip() or sub_by_id.get(str(ev.get("subject_id")), "Event")
            end_tm = f"-{ev['end_time']}" if ev.get("end_time") else ""
            room = f" | {ev['room']}" if ev.get("room") else ""
            rep = " [weekly]" if (ev.get("recurrence") == "weekly" or not ev.get("date")) else ""
            lines.append(f"  * {ev.get('time', '')}{end_tm} {title}{room}{rep}")
    if not any_event:
        lines.append("(no scheduled events in the next 7 days)")

    username = str(user.get("username") or "").strip()
    if friends_manager is not None and username:
        lines.extend(["", "=== FRIENDS & SHARED PLANS ==="])
        try:
            friends = friends_manager.list_friends(username)
            if friends:
                lines.append("Friends:")
                for f in friends:
                    pin = " [pinned]" if f.get("pinned") else ""
                    unread = f" [unread={f['unread_messages']}]" if f.get("unread_messages") else ""
                    lines.append(f"  - {f['full_name']} (@{f['username']}){pin}{unread}")
            else:
                lines.append("Friends: (none)")

            inc_reqs = friends_manager.list_incoming_requests(username)
            if inc_reqs:
                lines.append("Incoming friend requests:")
                for r in inc_reqs:
                    lines.append(f"  - {r['full_name']} (@{r['username']})")

            inc_shares = [s for s in friends_manager.list_incoming_shares(username) if s.get("status") == "pending"]
            if inc_shares:
                lines.append("Pending incoming shared plans:")
                for s in inc_shares:
                    msg_part = f" | Note: {s['message']}" if s.get("message") else ""
                    lines.append(
                        f"  - [{s['kind']}] {s['title']} from {s['peer_full_name']} (@{s['from_username']}){msg_part}"
                    )
        except Exception:
            lines.append("(unavailable)")

    return "\n".join(lines)


def build_system_prompt(state: dict, lang: str = "ru", friends_manager=None) -> str:
    lang_names = {"ru": "Russian", "kz": "Kazakh", "en": "English"}
    active_lang = lang_names.get(lang, "Russian")
    context = build_study_context(state, lang=lang, friends_manager=friends_manager)
    return (
        "You are StudyDesk AI — a concise, practical academic study assistant embedded inside the "
        "StudyDesk desktop planner.\n"
        f"Default response language: {active_lang} (switch only if the user explicitly writes in another language).\n"
        "Use the student's live data below accurately; never invent grades, deadlines, classes, or friends that are not listed.\n"
        "Format responses cleanly with short paragraphs or bullet points.\n\n"
        "StudyDesk UI tabs (so you always tell the user the exact place where items appear):\n"
        "- Main page (Главная): shows ONLY today's schedule events (marked TODAY) and the task list.\n"
        "- Schedule (Расписание): shows events on ANY date (including tomorrow and future dates).\n"
        "- Tasks (Задачи): Kanban board with all tasks.\n"
        "- Friends (Друзья): friends list, direct chat, and incoming shared plans.\n\n"
        "IMPORTANT ACTION RULES:\n"
        "- StudyDesk AUTOMATICALLY executes any `studydesk-action` JSON block you return and navigates the user to that tab/date.\n"
        "- NEVER tell the user to click a hidden confirmation button, and NEVER say you cannot add items.\n"
        "- ALWAYS check STUDENT DATA SNAPSHOT first: if an identical or equivalent task/event already exists on that date/time, "
        "DO NOT emit a duplicate `studydesk-action`; instead tell the user the exact tab, date, and time where it already exists.\n"
        "- When adding a new event or task, clearly state in your text which tab and date/time it is being added to.\n\n"
        "ONLY when the user explicitly asks you to create/add a NEW task or schedule event (not already present), "
        "append ONE fenced code block tagged `studydesk-action` containing valid JSON (either a single object "
        "or an array of objects) matching one of these schemas:\n"
        '1. {"action": "add_task", "title": "...", "subject_id": "<existing subject id or general>", '
        '"deadline": "YYYY-MM-DD", "time": "HH:MM", "priority": "Высокий"|"Средний"|"Низкий", "description": "..."}\n'
        '2. {"action": "add_event", "title": "...", "subject_id": "<existing subject id or general>", '
        '"date": "YYYY-MM-DD", "time": "HH:MM", "end_time": "HH:MM", "room": "...", '
        '"recurrence": "none"|"weekly", "notes": "..."}\n'
        "Do NOT include `studydesk-action` for informational questions, planning advice, or explanations.\n\n"
        f"STUDENT DATA SNAPSHOT:\n{context}"
    )


def extract_actions(reply_text: str) -> tuple[str, list[dict]]:
    actions: list[dict] = []

    def _collect(match: re.Match) -> str:
        raw = match.group(1).strip()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return ""
        items = parsed if isinstance(parsed, list) else [parsed]
        for item in items:
            if isinstance(item, dict) and item.get("action") in ("add_task", "add_event"):
                actions.append(item)
        return ""

    clean = _ACTION_BLOCK_RE.sub(_collect, reply_text or "").strip()
    return clean, actions


class GeminiClient:
    DEFAULT_MODELS = (
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash",
        "gemini-flash-latest",
        "gemini-flash-lite-latest",
    )

    @staticmethod
    def endpoint_for(api_key: str, model: str, vertex: bool = False) -> str:
        if vertex:
            return f"https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent"
        return f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def chat(
        self,
        history: list[dict],
        system_prompt: str,
        api_key: Optional[str] = None,
        timeout: int = 35,
    ) -> str:
        key = load_api_key(api_key or "")
        if not key:
            raise GeminiError(
                "ИИ-ассистент временно недоступен. Обратитесь к администратору."
            )

        contents = []
        for msg in history[-16:]:
            text = str(msg.get("text") or "").strip()
            if not text:
                continue
            role = "model" if msg.get("role") == "model" else "user"
            contents.append({"role": role, "parts": [{"text": text}]})

        if not contents:
            raise GeminiError("Пустое сообщение.")

        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.4},
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        endpoints = [False, True] if key.startswith("AQ.") else [False]
        last_error: Optional[str] = None
        for use_vertex in endpoints:
            auth_failed = False
            for model in self.DEFAULT_MODELS:
                url = self.endpoint_for(key, model, vertex=use_vertex)
                req = urllib.request.Request(url, data=body, method="POST")
                req.add_header("Content-Type", "application/json")
                req.add_header("x-goog-api-key", key)
                try:
                    with urllib.request.urlopen(req, timeout=timeout) as resp:
                        raw_resp = resp.read().decode("utf-8", errors="replace")
                except urllib.error.HTTPError as exc:
                    err_body = exc.read().decode("utf-8", errors="replace")
                    if exc.code in (404, 429):
                        last_error = f"HTTP {exc.code} ({model}): {err_body[:300]}"
                        continue
                    if exc.code in (401, 403):
                        last_error = "ИИ-ассистент временно недоступен (ошибка доступа). Обратитесь к администратору."
                        auth_failed = True
                        break
                    raise GeminiError(f"Ошибка Gemini (HTTP {exc.code}): {err_body[:300]}") from exc
                except urllib.error.URLError as exc:
                    raise GeminiError(f"Нет соединения с Gemini API: {exc.reason}") from exc
                except TimeoutError as exc:
                    raise GeminiError("Превышено время ожидания ответа от Gemini API.") from exc

                try:
                    data = json.loads(raw_resp)
                except json.JSONDecodeError as exc:
                    raise GeminiError("Некорректный JSON-ответ от Gemini API.") from exc

                candidates = data.get("candidates") or []
                if not candidates:
                    last_error = f"Пустой ответ от модели {model}."
                    continue
                parts = candidates[0].get("content", {}).get("parts") or []
                text_out = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict)).strip()
                if text_out:
                    return text_out
                last_error = f"Модель {model} вернула пустой текст."

            if not auth_failed:
                break

        raise GeminiError(last_error or "Не удалось получить ответ от Gemini API.")
