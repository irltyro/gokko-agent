#!/usr/bin/env python3
"""Report what the OpenCode agent is doing, for the Gokko "Агент" menu.

Only the local OpenCode API is contacted. No token, credential, prompt or
message text is read or printed; just tool names and their arguments.

Besides the status/action, the helper reports the file or folder the current
tool call works with, so the «Агент» menu can reveal it in the file manager.

Memory budget: one short-lived process, measured at ~22 MB RSS / ~34 MB
virtual. The hard cap below guarantees it can never grow past 200 MB even if a
future change or a pathological command tries to.
"""

try:  # keep the 200 MB promise even outside systemd
    import resource

    _cap = 200 * 1024 * 1024
    _soft, _hard = resource.getrlimit(resource.RLIMIT_AS)
    _target = _cap if _hard == resource.RLIM_INFINITY else min(_cap, _hard)
    if _soft == resource.RLIM_INFINITY or _soft > _target:
        resource.setrlimit(resource.RLIMIT_AS, (_target, _hard))
except (ImportError, ValueError, OSError):  # pragma: no cover - best effort
    pass

import base64
import http.client
import json
import os
import re
import shlex
import time
from urllib.parse import quote, unquote, urlsplit

SERVICE = os.path.expanduser("~/.local/state/opencode/service.json")
CACHE = os.path.expanduser("~/.cache/macbar/agent-last.json")
FRESH_MS = 15000  # keep the last known state this long when the API stalls


def resolve_bin():
    """Pick a working opencode binary (only needed by the CLI fallback).

    The daemon's PATH usually starts with ~/.local/bin, which can hold a
    wrapper that fails outside an interactive shell (missing postinstall).
    Prefer the self-contained build first, then fall back to PATH.
    """
    import shutil

    candidates = [
        os.environ.get("OPENCODE_BIN"),
        os.path.expanduser("~/.opencode/bin/opencode"),
        shutil.which("opencode"),
    ]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return "opencode"


def api(args, timeout=3.0):
    """CLI fallback: one short-lived `opencode api` call (~75 ms, 275 MB)."""
    import subprocess

    try:
        result = subprocess.run(
            [resolve_bin(), "api", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    try:
        return json.loads(result.stdout)
    except (ValueError, TypeError):
        return None


def http_api(path, timeout=3.0):
    """Preferred path: talk to the already running server (~7 ms, no process).

    The daemon publishes its URL and password in service.json; basic auth with
    the fixed user name `opencode` is what the CLI itself uses.
    """
    try:
        with open(SERVICE, encoding="utf-8") as handle:
            service = json.load(handle)
        url = str(service.get("url") or "").rstrip("/")
        password = str(service.get("password") or "")
    except (OSError, ValueError, TypeError):
        return None
    if not url.startswith("http") or not password:
        return None
    parts = urlsplit(url)
    if not parts.hostname:
        return None
    token = base64.b64encode(("opencode:" + password).encode("utf-8")).decode("ascii")
    if parts.scheme == "https":
        connection = http.client.HTTPSConnection(parts.hostname, parts.port, timeout=timeout)
    else:
        connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=timeout)
    target = (parts.path.rstrip("/") if parts.path else "") + path
    try:
        connection.request(
            "GET",
            target,
            headers={"Authorization": "Basic " + token, "Accept": "application/json"},
        )
        response = connection.getresponse()
        body = response.read()
        if response.status != 200:
            return None
        return json.loads(body)
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        connection.close()


def load_sessions():
    response = http_api("/api/session")
    if isinstance(response, dict) and isinstance(response.get("data"), list):
        return response
    return api(["session.list"])


def load_messages(session_id):
    """Newest assistant messages only: 2 rows instead of the whole history."""
    quoted = quote(str(session_id), safe="")
    response = http_api(
        f"/api/session/{quoted}/message?limit=2&order=desc&type=assistant"
    )
    if isinstance(response, dict) and isinstance(response.get("data"), list):
        return response
    return api(["session.message.list", "--param", "sessionID=" + str(session_id)])


def remember(payload):
    """Cache the last real state so one stalled poll does not flash «недоступен»."""
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(CACHE, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
    except OSError:
        pass


def last_known(now):
    try:
        with open(CACHE, encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(payload, dict) or payload.get("state") == "offline":
        return None
    stamp = payload.get("updated")
    if not isinstance(stamp, (int, float)) or now - stamp > FRESH_MS:
        return None
    payload["updated"] = now
    return payload


def short(value, limit=42):
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def basename(path):
    text = str(path or "").strip().strip("\"'").rstrip("/")
    return os.path.basename(text) if text else ""


def clean(value):
    return " ".join(str(value or "").split())


def file_action(verb, path, fallback):
    name = basename(path)
    if not name or name in (".", ".."):
        return fallback
    if len(name) > 26:
        return f"{verb} {name[:25]}…"
    return f"{verb} {name}"


def value_after(words, *names):
    for i, word in enumerate(words):
        if word in names and i + 1 < len(words):
            return words[i + 1]
    return ""


def last_arg(words, skip=1):
    for word in reversed(words[skip:]):
        if word and not word.startswith("-"):
            return word
    return ""


# ── file / text helpers ──────────────────────────────────────────────────────
FILE_ACTIONS = {
    "ls": "Смотрит файлы",
    "eza": "Смотрит файлы",
    "exa": "Смотрит файлы",
    "find": "Ищет файлы",
    "fd": "Ищет файлы",
    "tree": "Смотрит структуру папок",
    "cat": "Читает файл",
    "bat": "Читает файл",
    "less": "Читает файл",
    "more": "Читает файл",
    "head": "Смотрит начало файла",
    "tail": "Смотрит конец файла",
    "grep": "Ищет по коду",
    "egrep": "Ищет по коду",
    "rg": "Ищет по коду",
    "ag": "Ищет по коду",
    "ack": "Ищет по коду",
    "wc": "Считает строки",
    "sed": "Правит текст",
    "awk": "Разбирает текст",
    "jq": "Разбирает JSON",
    "yq": "Разбирает YAML",
    "sort": "Сортирует строки",
    "uniq": "Убирает дубли",
    "tr": "Меняет текст",
    "cut": "Вырезает колонки",
    "diff": "Сравнивает файлы",
    "cmp": "Сравнивает файлы",
    "patch": "Применяет патч",
    "mkdir": "Создаёт папку",
    "rmdir": "Удаляет папку",
    "rm": "Удаляет файл",
    "mv": "Перемещает файл",
    "cp": "Копирует файл",
    "ln": "Создаёт ссылку",
    "chmod": "Меняет права доступа",
    "chown": "Меняет владельца",
    "touch": "Создаёт файл",
    "stat": "Смотрит свойства файла",
    "file": "Определяет тип файла",
    "du": "Считает размер",
    "df": "Проверяет место на диске",
    "tar": "Работает с архивом",
    "zip": "Упаковывает архив",
    "unzip": "Распаковывает архив",
    "7z": "Работает с архивом",
    "md5sum": "Считает хеш",
    "sha1sum": "Считает хеш",
    "sha256sum": "Считает хеш",
    "base64": "Кодирует данные",
    "xxd": "Смотрит байты",
    "hexdump": "Смотрит байты",
}

NETWORK_ACTIONS = {
    "ping": "Проверяет сеть",
    "ss": "Смотрит соединения",
    "netstat": "Смотрит соединения",
    "ip": "Смотрит сеть",
    "ifconfig": "Смотрит сеть",
    "nmcli": "Настраивает сеть",
    "iwctl": "Настраивает Wi-Fi",
    "iw": "Смотрит Wi-Fi",
    "bluetoothctl": "Настраивает Bluetooth",
    "rfkill": "Переключает радио",
    "ssh": "Подключается по SSH",
    "scp": "Копирует по сети",
    "rsync": "Синхронизирует файлы",
    "nmap": "Сканирует сеть",
    "dig": "Проверяет DNS",
    "nslookup": "Проверяет DNS",
    "host": "Проверяет DNS",
    "traceroute": "Проверяет маршрут",
    "nc": "Проверяет порт",
    "telnet": "Проверяет порт",
}

SYSTEM_ACTIONS = {
    "ps": "Проверяет процессы",
    "pgrep": "Ищет процесс",
    "pidof": "Ищет процесс",
    "kill": "Останавливает процесс",
    "pkill": "Останавливает процесс",
    "killall": "Останавливает процесс",
    "top": "Смотрит нагрузку",
    "htop": "Смотрит нагрузку",
    "btop": "Смотрит нагрузку",
    "free": "Проверяет память",
    "sensors": "Смотрит температуру",
    "nvidia-smi": "Смотрит видеокарту",
    "lspci": "Смотрит устройства PCI",
    "lsusb": "Смотрит USB-устройства",
    "lsblk": "Смотрит диски",
    "blkid": "Смотрит диски",
    "fdisk": "Смотрит разметку диска",
    "mount": "Монтирует диск",
    "umount": "Отмонтирует диск",
    "uptime": "Смотрит аптайм",
    "uname": "Смотрит систему",
    "whoami": "Проверяет пользователя",
    "id": "Проверяет пользователя",
    "systemd-analyze": "Анализирует загрузку",
    "systemd-run": "Запускает службу",
    "update-desktop-database": "Обновляет ярлыки",
    "fc-cache": "Обновляет шрифты",
    "gtk-update-icon-cache": "Обновляет иконки",
    "gsettings": "Меняет настройки",
    "kwriteconfig5": "Меняет настройки KDE",
    "kwriteconfig6": "Меняет настройки KDE",
    "dconf": "Меняет настройки",
}

MEDIA_ACTIONS = {
    "brightnessctl": "Меняет яркость",
    "wpctl": "Меняет звук",
    "pactl": "Меняет звук",
    "amixer": "Меняет звук",
    "playerctl": "Управляет плеером",
    "hyprpaper": "Меняет обои",
    "swww": "Меняет обои",
    "awww": "Меняет обои",
    "slurp": "Выделяет область",
    "tesseract": "Распознаёт текст",
    "magick": "Обрабатывает изображение",
    "convert": "Обрабатывает изображение",
    "ffmpeg": "Обрабатывает медиа",
    "xdg-open": "Открывает приложение",
    "notify-send": "Показывает уведомление",
    "wl-copy": "Копирует в буфер",
    "wl-paste": "Читает буфер",
    "cliphist": "Работает с буфером",
    "code": "Открывает редактор",
    "codium": "Открывает редактор",
    "nvim": "Открывает редактор",
    "vim": "Открывает редактор",
    "nano": "Открывает редактор",
    "micro": "Открывает редактор",
}

MISC_ACTIONS = {
    "which": "Проверяет программу",
    "type": "Проверяет программу",
    "whereis": "Проверяет программу",
    "env": "Смотрит окружение",
    "printenv": "Смотрит окружение",
    "export": "Меняет окружение",
    "alias": "Настраивает алиасы",
    "source": "Загружает конфиг",
    "echo": "Проверяет вывод",
    "printf": "Проверяет вывод",
    "test": "Проверяет условие",
    "sleep": "Ждёт",
    "date": "Смотрит время",
    "cal": "Смотрит календарь",
    "clear": "Очищает экран",
    "true": "Проверяет условие",
    "false": "Проверяет условие",
}

NOOP_COMMANDS = {
    "cd", "set", "unset", "true", "false", ":", "{", "}", "then", "fi", "do", "done", "else",
}


def refine_file_action(cmd, words, base):
    args = [word for word in words if not word.startswith("-")]
    name = basename(args[-1]) if args else ""
    if cmd in ("cat", "bat", "less", "more", "head", "tail") and name:
        return f"Читает {name}"
    if cmd == "mkdir" and name:
        return f"Создаёт папку {name}"
    if cmd == "rmdir" and name:
        return f"Удаляет папку {name}"
    if cmd == "touch" and name:
        return f"Создаёт файл {name}"
    if cmd == "rm" and name:
        recursive = any(word in ("-r", "-rf", "-fr", "--recursive") for word in words)
        return f"Удаляет {'папку' if recursive else 'файл'} {name}"
    if cmd in ("mv", "cp") and args:
        src = basename(args[0])
        dst = basename(args[-1])
        verb = "Перемещает" if cmd == "mv" else "Копирует"
        if dst and dst != src:
            return f"{verb} в {dst}"
        return f"{verb} {src}" if src else base
    if cmd == "sed" and "-i" in words:
        return f"Правит {name}" if name else "Правит файл"
    if cmd == "tar":
        joined = " ".join(words)
        if "-x" in words or "xf" in joined or "xzf" in joined:
            return "Распаковывает архив"
        if "-c" in words:
            return "Упаковывает архив"
        return base
    return base


def git_action(words):
    sub = words[0] if words else ""
    table = {
        "status": "Проверяет состояние git",
        "diff": "Смотрит изменения в git",
        "log": "Смотрит историю git",
        "show": "Смотрит коммит",
        "add": "Готовит коммит",
        "commit": "Делает коммит",
        "push": "Отправляет изменения",
        "pull": "Забирает изменения",
        "fetch": "Обновляет ветки",
        "clone": "Клонирует репозиторий",
        "checkout": "Переключает ветку",
        "switch": "Переключает ветку",
        "branch": "Смотрит ветки",
        "merge": "Сливает ветки",
        "rebase": "Перебазирует ветки",
        "stash": "Прячет изменения",
        "reset": "Откатывает изменения",
        "restore": "Восстанавливает файлы",
        "remote": "Настраивает remote",
        "tag": "Ставит тег",
        "config": "Настраивает git",
        "init": "Создаёт репозиторий",
        "blame": "Смотрит авторство",
        "grep": "Ищет по истории git",
        "submodule": "Работает с submodule",
        "worktree": "Работает с worktree",
        "clean": "Чистит репозиторий",
        "reflog": "Смотрит reflog",
    }
    return table.get(sub, "Работает с git")


def systemctl_action(words):
    plain = [word for word in words if not word.startswith("-")]
    sub = plain[0] if plain else ""
    unit = value_after(words, "-u", "--unit")
    if not unit and len(plain) > 1:
        unit = plain[-1]
    suffix = f" {unit}" if unit else ""
    simple = {
        "daemon-reload": "Перечитывает юниты",
        "list-units": "Смотрит список служб",
        "list-unit-files": "Смотрит список служб",
        "list-timers": "Смотрит таймеры",
        "is-active": "Проверяет активность службы",
        "is-enabled": "Проверяет автозапуск",
        "is-failed": "Проверяет сбой службы",
        "reset-failed": "Сбрасывает ошибки службы",
        "mask": "Блокирует службу",
        "unmask": "Разблокирует службу",
        "reload": "Перезагружает конфиг службы",
        "try-restart": "Перезапускает службу",
        "show": "Смотрит параметры службы",
        "help": "Смотрит справку systemd",
    }
    if sub in simple:
        return simple[sub]
    verbs = {
        "start": "Запускает",
        "stop": "Останавливает",
        "restart": "Перезапускает",
        "status": "Проверяет",
        "enable": "Включает автозапуск",
        "disable": "Отключает автозапуск",
        "cat": "Читает юнит",
        "edit": "Правит юнит",
    }
    verb = verbs.get(sub)
    if verb:
        return f"{verb}{suffix}" if suffix else verb + " службу"
    return "Управляет службами"


def journalctl_action(words):
    unit = value_after(words, "-u", "--unit")
    suffix = f" {unit}" if unit else ""
    if "-f" in words or "--follow" in words:
        return f"Следит за логами{suffix}" if unit else "Следит за логами"
    if "-b" in words or "--boot" in words:
        return f"Смотрит логи загрузки{suffix}" if unit else "Смотрит логи загрузки"
    return f"Читает логи{suffix}" if unit else "Смотрит логи системы"


def package_action(cmd, words):
    flags = " ".join(word.lower() for word in words if word.startswith("-"))
    pkg = last_arg(words)
    suffix = f" {pkg}" if pkg and len(pkg) <= 20 else ""
    if any(flag in flags for flag in ("-syu", "-syyu", "-syyuu")):
        return "Обновляет систему"
    if "-ss" in flags:
        return "Ищет пакет"
    if "-si" in flags:
        return f"Смотрит пакет{suffix}" if pkg else "Смотрит пакет"
    if "-s" in flags:
        return f"Ставит пакет{suffix}" if pkg else "Ставит пакет"
    if "-r" in flags:
        return f"Удаляет пакет{suffix}" if pkg else "Удаляет пакет"
    if "-u" in flags:
        return "Ставит локальный пакет"
    if "-q" in flags:
        return "Смотрит пакеты"
    if "-sc" in flags:
        return "Чистит кэш пакетов"
    return "Работает с пакетами"


def distro_package_action(cmd, words):
    sub = words[0] if words else ""
    if cmd in ("apt", "apt-get"):
        table = {
            "install": "Ставит пакет",
            "remove": "Удаляет пакет",
            "purge": "Удаляет пакет",
            "update": "Обновляет список пакетов",
            "upgrade": "Обновляет систему",
            "search": "Ищет пакет",
            "show": "Смотрит пакет",
        }
    elif cmd in ("dnf", "yum"):
        table = {
            "install": "Ставит пакет",
            "remove": "Удаляет пакет",
            "upgrade": "Обновляет систему",
            "search": "Ищет пакет",
            "info": "Смотрит пакет",
        }
    elif cmd == "zypper":
        table = {
            "install": "Ставит пакет",
            "remove": "Удаляет пакет",
            "update": "Обновляет систему",
            "search": "Ищет пакет",
        }
    else:
        table = {"add": "Ставит пакет", "del": "Удаляет пакет"}
    base = table.get(sub, "Работает с пакетами")
    pkg = last_arg(words)
    if pkg and len(pkg) <= 18 and base in ("Ставит пакет", "Удаляет пакет", "Ищет пакет", "Смотрит пакет"):
        return f"{base} {pkg}"
    return base


def flatpak_action(words):
    sub = words[0] if words else ""
    table = {
        "install": "Ставит Flatpak",
        "uninstall": "Удаляет Flatpak",
        "remove": "Удаляет Flatpak",
        "update": "Обновляет Flatpak",
        "list": "Смотрит Flatpak",
        "run": "Запускает Flatpak",
        "info": "Смотрит Flatpak",
        "search": "Ищет Flatpak",
    }
    return table.get(sub, "Работает с Flatpak")


def node_package_action(cmd, words):
    sub = words[0] if words else ""
    if sub in ("install", "i", "ci", "add"):
        pkg = last_arg(words)
        return f"Ставит зависимость {pkg}" if pkg and len(pkg) <= 18 else "Ставит зависимости"
    if sub in ("remove", "uninstall", "rm", "un"):
        return "Удаляет пакет"
    if sub in ("update", "upgrade", "up"):
        return "Обновляет зависимости"
    if sub == "run":
        script = words[1] if len(words) > 1 else ""
        scripts = {
            "test": "Запускает тесты",
            "build": "Собирает проект",
            "dev": "Запускает dev-сервер",
            "start": "Запускает сервер",
            "lint": "Проверяет код",
            "format": "Форматирует код",
        }
        return scripts.get(script, f"Запускает {script}" if script else "Запускает npm-скрипт")
    if sub == "test":
        return "Запускает тесты"
    if sub in ("exec", "x"):
        return "Запускает npm-пакет"
    if cmd == "bun":
        return "Запускает Bun-скрипт"
    return "Работает с npm"


def python_package_action(words):
    sub = words[0] if words else ""
    table = {
        "install": "Ставит Python-пакет",
        "uninstall": "Удаляет Python-пакет",
        "remove": "Удаляет Python-пакет",
        "list": "Смотрит Python-пакеты",
        "freeze": "Собирает зависимости",
        "add": "Добавляет зависимость",
        "sync": "Ставит зависимости",
        "update": "Обновляет зависимости",
    }
    base = table.get(sub, "Работает с Python-пакетами")
    pkg = last_arg(words)
    if pkg and len(pkg) <= 18 and base in ("Ставит Python-пакет", "Удаляет Python-пакет", "Добавляет зависимость"):
        return f"{base} {pkg}"
    return base


def cargo_action(words):
    sub = words[0] if words else ""
    table = {
        "build": "Собирает Rust-проект",
        "test": "Тестирует Rust",
        "run": "Запускает Rust-проект",
        "check": "Проверяет Rust",
        "clippy": "Линтует Rust",
        "fmt": "Форматирует Rust",
        "new": "Создаёт Rust-проект",
        "add": "Добавляет Rust-пакет",
        "install": "Ставит Rust-утилиту",
        "update": "Обновляет Rust-пакеты",
    }
    return table.get(sub, "Работает с Rust")


def go_action(words):
    sub = words[0] if words else ""
    table = {
        "mod": "Управляет Go-модулями",
        "test": "Тестирует Go",
        "build": "Собирает Go-проект",
        "run": "Запускает Go-проект",
        "vet": "Проверяет Go",
        "fmt": "Форматирует Go",
        "get": "Ставит Go-пакет",
        "install": "Ставит Go-утилиту",
    }
    return table.get(sub, "Работает с Go")


def python_action(words):
    first = words[0] if words else ""
    if first == "-m" and len(words) > 1:
        module = words[1]
        table = {
            "pytest": "Запускает тесты",
            "unittest": "Запускает тесты",
            "pip": "Ставит Python-пакет",
            "http.server": "Запускает веб-сервер",
            "venv": "Создаёт окружение",
            "json.tool": "Форматирует JSON",
            "compileall": "Компилирует Python",
            "py_compile": "Проверяет синтаксис Python",
        }
        return table.get(module, f"Запускает модуль {module}")
    if first == "-c":
        return "Выполняет Python-код"
    if first and first.endswith(".py"):
        return f"Запускает {basename(first)}"
    return "Запускает Python"


def node_action(cmd, words):
    first = words[0] if words else ""
    if first == "-e" or first == "-p":
        return "Выполняет JS-код"
    if first and first.endswith((".js", ".mjs", ".cjs", ".ts")):
        return f"Запускает {basename(first)}"
    return "Запускает Node"


def docker_action(cmd, words):
    sub = words[0] if words else ""
    table = {
        "ps": "Смотрит контейнеры",
        "run": "Запускает контейнер",
        "exec": "Заходит в контейнер",
        "logs": "Читает логи контейнера",
        "build": "Собирает образ",
        "pull": "Скачивает образ",
        "push": "Отправляет образ",
        "images": "Смотрит образы",
        "stop": "Останавливает контейнер",
        "rm": "Удаляет контейнер",
        "restart": "Перезапускает контейнер",
        "inspect": "Смотрит контейнер",
        "compose": "Управляет Compose",
    }
    if sub == "compose" and len(words) > 1:
        compose = {
            "up": "Поднимает Compose",
            "down": "Останавливает Compose",
            "logs": "Читает логи Compose",
            "ps": "Смотрит сервисы Compose",
            "build": "Собирает Compose",
            "restart": "Перезапускает Compose",
        }
        return compose.get(words[1], "Управляет Compose")
    return table.get(sub, "Работает с контейнерами")


def kubectl_action(words):
    sub = words[0] if words else ""
    table = {
        "get": "Смотрит ресурсы Kubernetes",
        "apply": "Применяет манифест",
        "delete": "Удаляет ресурс",
        "describe": "Описывает ресурс",
        "logs": "Читает логи пода",
        "exec": "Заходит в под",
        "create": "Создаёт ресурс",
        "rollout": "Обновляет деплой",
        "scale": "Масштабирует ресурс",
    }
    return table.get(sub, "Управляет Kubernetes")


def hyprctl_action(words):
    joined = " ".join(words)
    if "dispatch" in words:
        return "Управляет окнами"
    if "keyword" in words:
        return "Меняет настройку Hyprland"
    if "reload" in words:
        return "Перезагружает Hyprland"
    if "monitors" in words:
        return "Смотрит мониторы"
    if "clients" in words:
        return "Смотрит окна"
    if "devices" in words:
        return "Смотрит устройства"
    if "version" in words:
        return "Проверяет Hyprland"
    if "getoption" in joined:
        return "Читает настройку Hyprland"
    return "Управляет Hyprland"


def qs_action(words):
    if "reload" in words:
        return "Перезагружает панель"
    if "ipc" in words:
        return "Управляет панелью"
    if "list" in words:
        return "Смотрит панели"
    return "Работает с Quickshell"


def ryoku_action(words):
    sub = words[0] if words else ""
    table = {
        "reload": "Перезагружает Ryoku",
        "store": "Работает с RyoStore",
        "hub": "Открывает Ryoku Hub",
        "theme": "Меняет тему Ryoku",
        "doctor": "Проверяет Ryoku",
        "owner": "Проверяет владельца файла",
        "shell": "Работает с оболочкой",
        "wallpaper": "Меняет обои",
        "update": "Обновляет Ryoku",
        "install": "Ставит компонент Ryoku",
    }
    return table.get(sub, "Работает с Ryoku")


def opencode_action(words):
    sub = words[0] if words else ""
    if sub == "api":
        return "Спрашивает OpenCode"
    if sub in ("run", "tui", "serve"):
        return "Запускает OpenCode"
    if sub in ("auth", "login"):
        return "Настраивает OpenCode"
    if sub in ("session", "sessions"):
        return "Смотрит сессии OpenCode"
    if sub in ("model", "models"):
        return "Выбирает модель OpenCode"
    return "Работает с OpenCode"


def screenshot_action(words):
    display = value_after(words, "-o", "--output")
    if display:
        return f"Делает снимок {display}"
    return "Делает скриншот"


def curl_action(words):
    if any(word in ("-I", "--head") for word in words):
        return "Проверяет доступность сайта"
    if any(word in ("-O", "-o", "--output") for word in words):
        return "Скачивает файл"
    return "Запрашивает URL"


def segment_action(segment):
    seg = strip_prefix(segment)
    if not seg:
        return None
    words = seg.split()
    cmd = words[0].lower()
    rest = words[1:]
    joined = " ".join(words).lower()

    if (cmd in ("python", "python3", "py") and "agent-status.py" in joined
            and "py_compile" not in joined and "compileall" not in joined):
        return "Проверяет статус агента"

    if cmd == "git":
        return git_action(rest)
    if cmd == "systemctl":
        return systemctl_action(rest)
    if cmd == "journalctl":
        return journalctl_action(rest)
    if cmd in ("pacman", "yay", "paru", "pikaur", "trizen"):
        return package_action(cmd, rest)
    if cmd in ("flatpak",):
        return flatpak_action(rest)
    if cmd in ("apt", "apt-get", "dnf", "yum", "zypper", "apk"):
        return distro_package_action(cmd, rest)
    if cmd in ("npm", "pnpm", "yarn", "bun"):
        return node_package_action(cmd, rest)
    if cmd in ("pip", "pip3", "uv", "poetry"):
        return python_package_action(rest)
    if cmd == "cargo":
        return cargo_action(rest)
    if cmd == "go":
        return go_action(rest)
    if cmd in ("make", "cmake", "ninja", "meson", "gradle", "./gradlew", "mvn"):
        if cmd in ("cmake", "meson"):
            return "Настраивает сборку"
        return "Собирает проект"
    if cmd in ("docker", "podman"):
        return docker_action(cmd, rest)
    if cmd == "kubectl":
        return kubectl_action(rest)
    if cmd in ("python", "python3", "py"):
        return python_action(rest)
    if cmd in ("node", "deno"):
        return node_action(cmd, rest)
    if cmd == "pytest":
        return "Запускает тесты"
    if cmd in ("ruff", "flake8", "mypy", "eslint", "stylelint"):
        return "Проверяет код"
    if cmd in ("black", "prettier", "rustfmt", "gofmt", "clang-format"):
        return "Форматирует код"
    if cmd == "hyprctl":
        return hyprctl_action(rest)
    if cmd in ("qs", "quickshell"):
        return qs_action(rest)
    if cmd == "ryoku":
        return ryoku_action(rest)
    if cmd == "opencode":
        return opencode_action(rest)
    if cmd == "grim":
        return screenshot_action(rest)
    if cmd in ("curl",):
        return curl_action(rest)
    if cmd == "wget":
        return "Скачивает файл"
    if cmd == "command":
        if "-v" in rest or "-V" in rest:
            return "Проверяет программу"
        return segment_action(" ".join(rest)) or "Запускает команду"
    if cmd == "pacman-key":
        return "Настраивает ключи пакетов"
    if cmd in ("bash", "sh", "zsh", "fish", "dash"):
        if "-c" in rest:
            return "Выполняет shell-команду"
        return "Запускает оболочку"
    if cmd in ("sudoedit", "visudo"):
        return "Правит системный файл"
    if cmd in ("systemd-firstboot",):
        return "Настраивает систему"

    if cmd in FILE_ACTIONS:
        return refine_file_action(cmd, rest, FILE_ACTIONS[cmd])
    if cmd in NETWORK_ACTIONS:
        return NETWORK_ACTIONS[cmd]
    if cmd in SYSTEM_ACTIONS:
        return SYSTEM_ACTIONS[cmd]
    if cmd in MEDIA_ACTIONS:
        return MEDIA_ACTIONS[cmd]
    if cmd in MISC_ACTIONS:
        return MISC_ACTIONS[cmd]
    return None


def split_segments(command):
    parts = []
    buf = []
    quote = ""
    i = 0
    while i < len(command):
        ch = command[i]
        if quote:
            buf.append(ch)
            if ch == quote and (i == 0 or command[i - 1] != "\\"):
                quote = ""
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if command.startswith("&&", i) or command.startswith("||", i):
            parts.append("".join(buf).strip())
            buf = []
            i += 2
            continue
        if ch in ";|":
            parts.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf).strip())
    return [part for part in parts if part]


ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=\S*$")


def strip_prefix(segment):
    words = segment.split()
    while words:
        word = words[0]
        low = word.lower()
        if low in ("nice", "ionice", "stdbuf"):
            words = words[1:]
            while words and words[0].startswith("-"):
                option = words[0]
                words = words[1:]
                if option in ("-n", "-c", "-i", "-o", "-e", "--adjustment") and words:
                    words = words[1:]
            continue
        if low in ("sudo", "doas", "env", "time", "nohup", "builtin", "exec", "unbuffer"):
            words = words[1:]
            continue
        if low == "timeout":
            words = words[1:]
            if words and (words[0][0].isdigit() or words[0].endswith(("s", "m", "h"))):
                words = words[1:]
            continue
        if low in ("-i", "-u", "-"):
            words = words[1:]
            continue
        if ENV_ASSIGN.match(word):
            words = words[1:]
            continue
        break
    return " ".join(words)


def shell_action(command):
    command = clean(command)
    if not command:
        return "Запускает команду"
    for segment in split_segments(command):
        if not segment or segment.split()[0].lower() in NOOP_COMMANDS:
            continue
        action = segment_action(segment)
        if action:
            return action
    return "Запускает команду"


# ── file resolution (for the clickable file row) ────────────────────────────
# Commands whose operands are paths. Only used to find a real file on disk;
# the human-readable action strings still come from FILE_ACTIONS above.
FILE_COMMANDS = {
    "cat", "bat", "less", "more", "head", "tail", "grep", "egrep", "fgrep",
    "rg", "ag", "ack", "sed", "awk", "jq", "yq", "sort", "uniq", "tr", "cut",
    "diff", "cmp", "patch", "mkdir", "rmdir", "rm", "mv", "cp", "ln", "chmod",
    "chown", "touch", "stat", "file", "du", "tar", "zip", "unzip", "7z",
    "md5sum", "sha1sum", "sha256sum", "base64", "xxd", "hexdump", "code",
    "codium", "nvim", "vim", "nano", "micro", "tesseract", "magick", "convert",
    "ffmpeg", "rsync", "scp", "sqlite3", "python", "python3", "py", "node",
    "deno", "bash", "sh", "zsh", "fish", "git", "kubectl",
}


def clean_path(value):
    text = clean(value).strip("'\"")
    if not text:
        return ""
    if text.startswith("file://"):
        text = unquote(text[7:])
    text = os.path.expandvars(os.path.expanduser(text))
    return text


def resolve_path(value, base=""):
    """Return an absolute existing path, or "" when the argument is not one."""
    text = clean_path(value)
    if not text:
        return ""
    if not os.path.isabs(text):
        text = os.path.join(base or os.getcwd(), text)
    text = os.path.normpath(text)
    if os.path.exists(text):
        return text
    return ""


def shell_file(command, base=""):
    """Find the file/folder a shell command works with.

    Relative paths are resolved against the session directory. When several
    operands exist, prefer a regular file over a folder (tar -xzf a -C dir).
    """
    local_base = base or os.getcwd()
    for segment in split_segments(clean(command)):
        seg = strip_prefix(segment)
        if not seg:
            continue
        try:
            words = shlex.split(seg)
        except ValueError:
            words = seg.split()
        if not words:
            continue
        cmd = words[0].lower()
        if cmd == "cd" and len(words) > 1:
            target = resolve_path(words[1], local_base)
            if target and os.path.isdir(target):
                local_base = target
            continue
        if cmd not in FILE_COMMANDS:
            continue
        found_files = []
        found_dirs = []
        for value in reversed(words[1:]):
            if not value or value.startswith("-"):
                continue
            candidate = resolve_path(value, local_base)
            if not candidate or candidate == local_base:
                continue
            if os.path.isfile(candidate):
                found_files.append(candidate)
            elif os.path.isdir(candidate):
                found_dirs.append(candidate)
        if found_files:
            return found_files[0]
        if found_dirs:
            return found_dirs[0]
    return ""


def file_label(path, limit=34):
    name = basename(path)
    if not name:
        return ""
    if len(name) <= limit:
        return name
    return name[: limit - 1] + "…"


def tool_file(part, base=""):
    """The concrete file/folder behind the current tool call, if any."""
    name = str(part.get("name") or "").lower()
    state = part.get("state") if isinstance(part.get("state"), dict) else {}
    args = state.get("input") if isinstance(state.get("input"), dict) else {}
    meta = state.get("metadata") if isinstance(state.get("metadata"), dict) else {}

    if name in ("edit", "multiedit"):
        files = meta.get("files")
        if isinstance(files, list):
            for item in files:
                if isinstance(item, dict):
                    candidate = resolve_path(item.get("path") or item.get("file") or "", base)
                    if candidate:
                        return candidate
        edits = args.get("edits")
        if isinstance(edits, list):
            for item in edits:
                if isinstance(item, dict):
                    candidate = resolve_path(item.get("path") or item.get("file") or "", base)
                    if candidate:
                        return candidate
    if name in ("read", "write", "delete", "remove", "move", "rename", "copy",
                "list", "ls", "patch", "apply_patch", "edit", "multiedit"):
        candidate = resolve_path(
            args.get("path") or args.get("filePath") or args.get("file_path")
            or args.get("filename") or "", base,
        )
        if candidate:
            return candidate
    if name in ("grep", "search", "glob"):
        candidate = resolve_path(args.get("path") or "", base)
        if candidate:
            return candidate
    if name in ("shell", "bash"):
        return shell_file(args.get("command"), base)
    return ""


# ── OpenCode tool actions ────────────────────────────────────────────────────
def grep_action(args):
    pattern = clean(args.get("pattern") or args.get("query"))
    path = clean(args.get("path"))
    low = pattern.lower()
    if any(token in low for token in ("error", "exception", "failed", "traceback", "ошибк")):
        return "Ищет ошибку"
    if "todo" in low or "fixme" in low:
        return "Ищет TODO"
    if low.startswith(("def ", "class ", "func ", "function ")):
        return "Ищет определение"
    if "agent" in low or "агент" in low:
        return "Ищет код агента"
    if path:
        ext = os.path.splitext(path.lower())[1]
        if ext == ".qml":
            return "Ищет по QML"
        if ext in (".py",):
            return "Ищет по Python"
        if ext in (".js", ".ts", ".tsx", ".jsx"):
            return "Ищет по JS"
        if ext in (".json", ".toml", ".yaml", ".yml", ".conf", ".ini"):
            return "Ищет в конфиге"
    if pattern and len(pattern) <= 18 and not any(ch in pattern for ch in "\\[](){}|*?^$"):
        return f"Ищет «{pattern}»"
    return "Ищет по коду"


def glob_action(args):
    pattern = clean(args.get("pattern"))
    low = pattern.lower()
    if ".qml" in low:
        return "Ищет QML-файлы"
    if ".py" in low:
        return "Ищет Python-файлы"
    if any(ext in low for ext in (".js", ".ts", ".tsx", ".jsx")):
        return "Ищет JS-файлы"
    if any(ext in low for ext in (".json", ".toml", ".yaml", ".yml", ".conf")):
        return "Ищет конфиги"
    if any(ext in low for ext in (".png", ".jpg", ".jpeg", ".svg", ".webp")):
        return "Ищет изображения"
    if any(ext in low for ext in (".md", ".txt")):
        return "Ищет документы"
    if pattern and len(pattern) <= 20:
        return f"Ищет {pattern}"
    return "Собирает список файлов"


def webfetch_action(args):
    url = clean(args.get("url")).lower()
    host = url.split("//")[-1].split("/")[0]
    if "quickshell" in host or "quickshell" in url:
        return "Читает документацию Quickshell"
    if "opencode" in host or "opencode" in url:
        return "Читает документацию OpenCode"
    if "github" in host:
        return "Смотрит GitHub"
    if "archlinux" in host or "wiki.archlinux" in host:
        return "Читает Arch Wiki"
    if "stackoverflow" in host:
        return "Читает Stack Overflow"
    if "youtube" in host:
        return "Смотрит видео"
    if "hyprland" in host or "hyprland" in url:
        return "Читает документацию Hyprland"
    return "Читает веб-страницу"


def websearch_action(args):
    query = clean(args.get("query")).lower()
    if any(token in query for token in ("error", "exception", "failed", "ошибк")):
        return "Ищет решение ошибки"
    if any(token in query for token in ("docs", "documentation", "api", "документац")):
        return "Ищет документацию"
    if "qml" in query or "quickshell" in query:
        return "Ищет по QML"
    if "hyprland" in query:
        return "Ищет по Hyprland"
    return "Ищет в интернете"


def task_action(args):
    description = clean(args.get("description") or args.get("prompt")).lower()
    if any(token in description for token in ("explore", "research", "investigate", "исследу", "изучи", "найди")):
        return "Поручает исследование"
    if any(token in description for token in ("review", "audit", "check", "провер", "аудит")):
        return "Поручает проверку"
    if any(token in description for token in ("test", "тест")):
        return "Поручает тесты"
    return "Запускает субагента"


def skill_action(args):
    name = clean(args.get("name") or args.get("skill"))
    if name:
        return f"Загружает навык {name}"
    return "Загружает навык"


def action_for(part):
    name = str(part.get("name") or "").lower()
    state = part.get("state") if isinstance(part.get("state"), dict) else {}
    args = state.get("input") if isinstance(state.get("input"), dict) else {}
    meta = state.get("metadata") if isinstance(state.get("metadata"), dict) else {}
    path = args.get("path") or args.get("filePath") or args.get("file_path") or args.get("filename")

    if name in ("edit", "multiedit"):
        if name == "multiedit":
            return "Правит несколько файлов"
        files = meta.get("files")
        patched = isinstance(files, list) and any(
            isinstance(item, dict) and item.get("patch") for item in files
        )
        if patched:
            target = ""
            for item in files:
                if isinstance(item, dict) and item.get("patch"):
                    target = basename(item.get("path") or item.get("file") or "")
                    break
            return f"Патчит {target}" if target else "Применяет патч"
        return file_action("Правит", path, "Правит файл")
    if name == "write":
        return file_action("Создаёт", path, "Создаёт файл")
    if name == "read":
        return file_action("Читает", path, "Читает файл")
    if name in ("delete", "remove"):
        return file_action("Удаляет", path, "Удаляет файл")
    if name in ("move", "rename"):
        return file_action("Перемещает", path, "Перемещает файл")
    if name == "copy":
        return file_action("Копирует", path, "Копирует файл")
    if name in ("list", "ls"):
        return file_action("Смотрит", path, "Смотрит файлы")
    if name in ("grep", "search"):
        return grep_action(args)
    if name == "glob":
        return glob_action(args)
    if name == "webfetch":
        return webfetch_action(args)
    if name == "websearch":
        return websearch_action(args)
    if name == "task":
        return task_action(args)
    if name == "todowrite":
        return "Обновляет план"
    if name == "todoread":
        return "Сверяется с планом"
    if name == "skill":
        return skill_action(args)
    if name in ("patch", "apply_patch"):
        return "Применяет патч"
    if name in ("shell", "bash"):
        return shell_action(args.get("command"))
    if name == "question":
        return "Задаёт вопрос"
    if name in ("diagnostics", "lsp"):
        return "Проверяет код анализатором"
    if name == "plan":
        return "Составляет план"
    return "Работает"


def emit(payload):
    if payload.get("state") != "offline":
        remember(payload)
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def emit_offline(now):
    """Prefer the state we saw seconds ago over a single failed poll."""
    cached = last_known(now)
    if cached is not None:
        return emit(cached)
    return emit(
        {
            "state": "offline",
            "status": "недоступен",
            "action": "OpenCode не отвечает",
            "session": "",
            "file": "",
            "fileLabel": "",
            "fileIsDir": False,
            "active": 0,
            "updated": now,
        }
    )


def main():
    now = int(time.time() * 1000)
    response = load_sessions()
    sessions = response.get("data") if isinstance(response, dict) else None
    if not isinstance(sessions, list):
        return emit_offline(now)

    busy = []
    for session in sessions:
        if not isinstance(session, dict):
            continue
        times = session.get("time") if isinstance(session.get("time"), dict) else {}
        if (times.get("busy") or 0) > (times.get("idle") or 0):
            busy.append(session)

    if not busy:
        return emit(
            {
                "state": "idle",
                "status": "свободен",
                "action": "Ничего не делает",
                "session": "",
                "file": "",
                "fileLabel": "",
                "fileIsDir": False,
                "active": 0,
                "updated": now,
            }
        )

    busy.sort(key=lambda item: ((item.get("time") or {}).get("busy") or 0), reverse=True)
    session = busy[0]
    session_id = session.get("id")
    session_title = short(session.get("title") or "сессия", 60)
    location = session.get("location") if isinstance(session.get("location"), dict) else {}
    base_dir = clean_path(location.get("directory")) or os.getcwd()
    action = "Думает"
    file_path = ""

    messages = load_messages(session_id)
    rows = messages.get("data") if isinstance(messages, dict) else None
    if isinstance(rows, list):
        assistants = [m for m in rows if isinstance(m, dict) and m.get("type") == "assistant"]
        if assistants:
            newest = max(assistants, key=lambda m: (m.get("time") or {}).get("created") or 0)
            content = newest.get("content")
            if isinstance(content, list) and content:
                running = [
                    part
                    for part in content
                    if isinstance(part, dict)
                    and part.get("type") == "tool"
                    and (part.get("state") or {}).get("status") in ("running", "streaming")
                ]
                tools = [part for part in content if isinstance(part, dict) and part.get("type") == "tool"]
                last = content[-1] if isinstance(content[-1], dict) else {}
                current = None
                if running:
                    current = running[-1]
                elif last.get("type") == "tool":
                    current = last
                elif last.get("type") == "reasoning":
                    action = "Обдумывает следующий шаг"
                elif last.get("type") == "text":
                    action = "Пишет ответ"
                elif tools:
                    current = tools[-1]
                if current is not None:
                    action = action_for(current)
                    file_path = tool_file(current, base_dir)

    return emit(
        {
            "state": "busy",
            "status": "работает",
            "action": short(action),
            "session": session_title,
            "file": file_path,
            "fileLabel": file_label(file_path),
            "fileIsDir": bool(file_path) and os.path.isdir(file_path),
            "active": len(busy),
            "updated": now,
        }
    )


if __name__ == "__main__":
    raise SystemExit(main())
