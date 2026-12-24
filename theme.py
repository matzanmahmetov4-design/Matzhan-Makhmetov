import os

STYLES_DIR = os.path.dirname(os.path.abspath(__file__))
_CACHE: dict[bool, str] = {}


def load_stylesheet(dark: bool) -> str:
    if dark in _CACHE:
        return _CACHE[dark]
    filename = "dark.qss" if dark else "light.qss"
    filepath = os.path.join(STYLES_DIR, filename)
    if os.path.exists(filepath):
        with open(filepath, "r", encoding="utf-8") as f:
            _CACHE[dark] = f.read()
            return _CACHE[dark]
    return ""
