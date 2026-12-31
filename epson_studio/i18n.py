# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure-Python runtime i18n (Korean / English) with OS locale detection and lazy Qt notification."""
from __future__ import annotations

import ctypes
import locale
import os
import sys
from typing import Any, Optional

from .locales import en as _en_mod
from .locales import ko as _ko_mod

SUPPORTED_LANGUAGES: tuple[str, ...] = ("ko", "en")
DEFAULT_LANGUAGE: str = "ko"
LANGUAGE_SETTINGS_KEY: str = "ui/language"

_CATALOGS: dict[str, dict[str, str]] = {
    "ko": _ko_mod.STRINGS,
    "en": _en_mod.STRINGS,
}

_current_lang: str = DEFAULT_LANGUAGE
_notifier: Any = None


def normalize_language(code: Optional[str]) -> Optional[str]:
    """Normalize a locale/language string into 'ko', 'en', or None if unrecognized."""
    if not code:
        return None
    norm = str(code).strip().lower().replace("-", "_")
    if not norm:
        return None
    if norm in ("ko", "kr", "korean") or norm.startswith("ko_"):
        return "ko"
    if norm in ("en", "english") or norm.startswith("en_"):
        return "en"
    return None


def detect_system_language() -> str:
    """Detect initial UI language from EPSON_STUDIO_LANG env, Qt locale, Windows UI lang, or Python locale."""
    env_override = normalize_language(os.environ.get("EPSON_STUDIO_LANG"))
    if env_override is not None:
        return env_override

    try:
        from PyQt5.QtCore import QLocale

        qt_name = str(QLocale.system().name() or "").strip().lower()
        if qt_name:
            return "ko" if qt_name.startswith("ko") else "en"
    except Exception:
        pass

    if sys.platform == "win32":
        try:
            lang_id = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            return "ko" if (lang_id & 0x3FF) == 0x12 else "en"
        except Exception:
            pass

    for candidate in (
        locale.getlocale()[0] if callable(getattr(locale, "getlocale", None)) else None,
        os.environ.get("LC_ALL"),
        os.environ.get("LC_MESSAGES"),
        os.environ.get("LANG"),
    ):
        norm = str(candidate or "").strip().lower()
        if norm and norm not in ("c", "posix"):
            return "ko" if norm.startswith("ko") else "en"

    return "en"


def get_language() -> str:
    """Return the active language code ('ko' or 'en')."""
    return _current_lang


def is_korean() -> bool:
    """Return True when the active language is Korean."""
    return _current_lang == "ko"


def get_catalog(lang: str) -> dict[str, str]:
    """Return the translation dictionary for the given language code."""
    norm = normalize_language(lang) or DEFAULT_LANGUAGE
    return _CATALOGS.get(norm, _CATALOGS[DEFAULT_LANGUAGE])


class LocalizedStr(str):
    """A str subclass storing its i18n key and arguments so live language switches can re-render it."""

    _tr_key: str
    _tr_kwargs: dict[str, Any]

    def __new__(cls, text: str, key: str, kwargs: dict[str, Any]) -> "LocalizedStr":
        obj = super().__new__(cls, text)
        obj._tr_key = key
        obj._tr_kwargs = kwargs
        return obj

    def retranslate(self) -> "LocalizedStr":
        resolved = {k: retranslate_value(v) for k, v in self._tr_kwargs.items()}
        return tr(self._tr_key, **resolved)


def retranslate_value(value: Any) -> Any:
    if isinstance(value, LocalizedStr):
        return value.retranslate()
    return value


def tr(key: str, **kwargs: Any) -> LocalizedStr:
    """Translate a key using the active catalog, falling back to DEFAULT_LANGUAGE then key."""
    cat = _CATALOGS.get(_current_lang, _CATALOGS[DEFAULT_LANGUAGE])
    template = cat.get(key)
    if template is None:
        template = _CATALOGS[DEFAULT_LANGUAGE].get(key, key)
    if kwargs:
        try:
            rendered = template.format(**kwargs)
        except Exception:
            rendered = template
    else:
        rendered = template
    return LocalizedStr(rendered, key, dict(kwargs))


def get_language_notifier() -> Any:
    """Lazily construct and return the singleton QObject notifier emitting languageChanged(str)."""
    global _notifier
    if _notifier is None:
        from PyQt5.QtCore import QObject, pyqtSignal

        class _LanguageNotifier(QObject):
            languageChanged = pyqtSignal(str)

        _notifier = _LanguageNotifier()
    return _notifier


def set_language(lang: str, *, settings: Optional[Any] = None, notify: bool = True) -> str:
    """Switch active language, optionally persist to QSettings, and emit languageChanged if changed."""
    global _current_lang
    norm = normalize_language(lang) or DEFAULT_LANGUAGE
    changed = norm != _current_lang
    _current_lang = norm
    if settings is not None:
        settings.setValue(LANGUAGE_SETTINGS_KEY, norm)
    if notify and changed and _notifier is not None:
        _notifier.languageChanged.emit(norm)
    return norm


def init_language(settings: Optional[Any] = None) -> str:
    """Initialize active language from saved QSettings, or OS auto-detection without overwriting QSettings."""
    saved: Optional[str] = None
    if settings is not None:
        raw = settings.value(LANGUAGE_SETTINGS_KEY, "")
        saved = normalize_language(str(raw) if raw is not None else "")
    target = saved if saved is not None else detect_system_language()
    return set_language(target, settings=None, notify=False)
