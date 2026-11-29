# -*- coding: utf-8 -*-
"""
agent_mcp_server.py v1.3 — безопасный MCP-сервер «руки» для чат-режима LM Studio.
Даёт модели в чате те же возможности и ту же политику, что и mini_agent:
shell только на чтение, запись только в ~/agent_sandbox, GUI только осмотр.
Каждый вызов пишется в agent_log.md рядом с этим файлом.
Изменения v1.3 (по логам прогонов 28.11): (5) пути вида ~/agent_sandbox/...
теперь раскрываются в реальный домашний путь ДО проверок политики и до
записи — как в mini_agent v3.2.3; раньше "~" считался обычной папкой и
корректные пути модели ложно отклонялись. Границы песочницы не ослаблены.
Изменения v1.1 (по аналогии со страховками mini_agent v3.2/v3.2.1):
(1) run_shell_read форсирует UTF-8 в выводе PowerShell — лечит кракозябры
после Win11; (2) явная ловля ImportError pywinauto в get_window_controls
(раньше при отсутствующем пакете инструмент возвращал сырую ошибку FastMCP).
Изменения v1.2 (зеркало политики mini_agent v3.2.2, аудит красных линий):
(3) HARD_DENY_SHELL — жёсткий стоп-лист (КриптоПро/Рутокен/Контур/сертификаты/
реестр/службы/сеть/установка ПО) проверяется ДО всего остального; совпадение
отклоняется даже если команда формально начинается с разрешённого префикса
(напр. Get-Content ...|certutil ...); (4) read_file/list_dir ограничены
песочницей ~/agent_sandbox и папкой сервера — раньше читали любой файл ПК,
что противоречало описанию режима «только осмотр».

Установка:   python -m pip install mcp pywinauto pillow
Подключение: LM Studio -> Model Server -> кнопка mcp.json ->
             вставить содержимое mcp_pc_agent.json -> сохранить.
Запуск:      LM Studio сам поднимает этот процесс, когда в чате включены инструменты.
"""

import datetime
import json
import os
import subprocess

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("pc-agent")

HERE = os.path.dirname(os.path.abspath(__file__))
WORKDIR = os.path.join(os.path.expanduser("~"), "agent_sandbox")
LOG_FILE = os.path.join(HERE, "agent_log.md")
SHELL_TIMEOUT = 120

READONLY_PREFIXES = (
    "get-ciminstance", "get-wmiobject", "get-psdrive", "get-childitem",
    "get-item", "get-content", "get-computerinfo", "get-process",
    "get-volume", "get-service", "get-location", "get-date",
    "dir", "ls", "cat ", "type ", "hostname", "whoami", "systeminfo",
)
BLACKLIST = (
    "remove-", "del ", "rm ", "set-", "new-", "invoke-", "iex",
    "start-process", "stop-", "shutdown", "format-", "install",
    "uninstall", "copy-item", "move-item", "rename-", "out-file",
    "set-content", "add-content", "clear-", "reg ", "net ", "curl",
    "wget", "download", "upload", "write-", "erase", "mklink",
    "takeown", "icacls",
)
# v1.2: жёсткий стоп-лист красных линий (зеркало mini_agent v3.2.2).
# Проверяется ПЕРВЫМ: отклоняет команду даже если она начинается с
# разрешённого префикса (обход через конвейер: Get-Content x | certutil ...).
HARD_DENY_SHELL = (
    "cryptopro", "криптопро", "rutoken", "crypttoken", "jnsmnd", "kontur", "sbis",
    "certutil", "certmgr", "makecert", "pvk2pfx",
    "reg add", "reg delete", "reg import", "reg.exe", "regedit",
    "sc create", "sc delete", "sc config", "sc start", "sc stop", "services.msc",
    "netsh", "route add", "ipconfig /", "firewall.cpl", "netsh advfirewall",
    "msiexec", "appx", "winget", "choco", "scoop", "install-module",
    "format ", "diskpart", "takeown", "icacls", "cipher /",
    "schtasks", "taskkill /f /im lsass", "shutdown", "restart-computer", "stop-computer",
)
DENY = ("[авто-отклонено] в чате доступны только читающие команды: Get-CimInstance, "
        "Get-PSDrive, Get-ChildItem, Get-Content, Get-ComputerInfo, Get-Volume, "
        "Get-Process, dir, hostname, whoami, systeminfo — ОДНА команда, без ';', "
        "перенаправлений и записи (конвейер | Select-Object / | Format-Table разрешён).")

os.makedirs(WORKDIR, exist_ok=True)


def log(line: str) -> None:
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {line}\n")


def _cut(text: str, limit: int = 8000) -> str:
    return text if len(text) <= limit else text[:limit] + f"\n...[обрезано, всего {len(text)} симв.]"


def _norm_path(p: str) -> str:
    """v1.3: раскрывает "~" в путях (модель пишет ~/agent_sandbox/...), иначе
    abspath("~/x") даёт <cwd>/~/x и песочница ложно не узнаётся."""
    s = (p or "").strip().strip('"')
    if s == "~" or s.startswith("~/") or s.startswith("~" + os.sep):
        s = os.path.join(os.path.expanduser("~"), s[1:].lstrip("/\\"))
    return os.path.abspath(s)


def _in_sandbox(p: str) -> bool:
    ap = _norm_path(p)   # v1.3: поддержка "~"
    wp = os.path.abspath(WORKDIR)
    return ap == wp or ap.startswith(wp + os.sep)


# v1.2: где разрешено ЧИТАТЬ в чат-режиме (зеркало mini_agent v3.2.2):
# песочница и папка агента (рядом с этим файлом). Путь нормализуется,
# ".." наружу не выпускает.
READ_ROOTS = (os.path.abspath(WORKDIR), os.path.abspath(HERE))


def _readable(p: str) -> bool:
    try:
        ap = os.path.realpath(_norm_path(p))   # v1.3: поддержка "~"
    except OSError:
        return False
    return any(ap == r or ap.startswith(r + os.sep) for r in READ_ROOTS)


HARD_DENY_MSG = ("[запрещено] команда затрагивает защищённые зоны ПК "
                 "(КриптоПро/Рутокен/сертификаты/реестр/службы/сеть/установка ПО). "
                 "Это красная линия проекта — выполните действие вручную сами.")


# ----------------------------- ИНСТРУМЕНТЫ ----------------------------------
@mcp.tool()
def run_shell_read(command: str) -> str:
    """Выполнить ОДНУ читающую команду PowerShell (сведения о системе, списка
    файлов/дисков/процессов). Запись, удаление, запуск программ, реестр и сеть
    запрещены политикой и будут отклонены."""
    log(f"mcp tool_call: run_shell_read {json.dumps(command, ensure_ascii=False)}")
    c = (command or "").lower().strip()
    # v1.2: стоп-лист красных линий проверяется ПЕРВЫМ (до префиксов/чёрного списка)
    if any(b in c for b in HARD_DENY_SHELL):
        log("mcp result: run_shell_read [hard-deny]")
        return HARD_DENY_MSG
    if not c or any(ch in c for ch in "><;&"):
        return DENY
    if any(b in c for b in BLACKLIST):
        return DENY
    if not c.startswith(READONLY_PREFIXES):
        return DENY
    # v1.1: форсируем UTF-8 в piped-выводе PowerShell (как mini_agent v3.2),
    # иначе после Win11 русские буквы приходят кракозябрами (CP866/CP1251)
    wrapped = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
               "chcp 65001 | Out-Null; " + command)
    try:
        p = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", wrapped],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=SHELL_TIMEOUT, cwd=WORKDIR,
        )
        out = (p.stdout or "") + (("\n[stderr]\n" + p.stderr) if p.stderr else "")
        res = f"[code {p.returncode}]\n{_cut(out)}"
    except subprocess.TimeoutExpired:
        res = "[ошибка] команда превысила таймаут и прервана"
    log(f"mcp result: run_shell_read {_cut(res, 500)}")
    return res


@mcp.tool()
def read_file(path: str) -> str:
    """Прочитать текстовый файл (только чтение). Политика v1.2: доступы только
    песочница C:\\Users\\maylz\\agent_sandbox и папка агента; вне них — отклонение."""
    log(f"mcp tool_call: read_file {json.dumps(path, ensure_ascii=False)}")
    if not _readable(path):
        return ("[авто-отклонено] в чат-режиме чтение файлов доступно только "
                f"внутри {WORKDIR} и {HERE}")
    try:
        with open(_norm_path(path), "r", encoding="utf-8", errors="replace") as f:   # v1.3: "~"
            return _cut(f.read(), 20000)
    except OSError as e:
        return f"[ошибка] {e}"


@mcp.tool()
def list_dir(path: str) -> str:
    """Список содержимого папки (файлы и подпапки с размерами, до 200 записей).
    Политика v1.2: только песочница и папка агента."""
    log(f"mcp tool_call: list_dir {json.dumps(path, ensure_ascii=False)}")
    if not _readable(path):
        return ("[авто-отклонено] в чат-режиме просмотр папок доступен только "
                f"внутри {WORKDIR} и {HERE}")
    try:
        items = []
        for i, e in enumerate(os.scandir(_norm_path(path))):   # v1.3: "~"
            if i >= 200:
                items.append("...[ещё записи]")
                break
            size = "" if e.is_dir() else f" {e.stat().st_size} Б"
            items.append(("DIR  " if e.is_dir() else "FILE ") + e.name + size)
        return "\n".join(items) or "[пусто]"
    except OSError as e:
        return f"[ошибка] {e}"


@mcp.tool()
def write_sandbox(path: str, content: str) -> str:
    """Записать текстовый файл СТРОГО внутри песочницы C:\\Users\\maylz\\agent_sandbox
    (путь абсолютный внутри неё или относительный). Вне песочницы запись отклоняется."""
    log(f"mcp tool_call: write_sandbox {json.dumps(path, ensure_ascii=False)}")
    if not _in_sandbox(path):
        return f"[авто-отклонено] запись разрешена только внутри песочницы: {WORKDIR}"
    try:
        path = _norm_path(path)   # v1.3: "~" -> реальный путь до записи
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return f"[ок] записано {len(content)} симв. в {path}"
    except OSError as e:
        return f"[ошибка] {e}"


@mcp.tool()
def make_dir_sandbox(path: str) -> str:
    """Создать папку СТРОГО внутри песочницы C:\\Users\\maylz\\agent_sandbox."""
    log(f"mcp tool_call: make_dir_sandbox {json.dumps(path, ensure_ascii=False)}")
    if not _in_sandbox(path):
        return f"[авто-отклонено] создание папок разрешено только внутри песочницы: {WORKDIR}"
    try:
        path = _norm_path(path)   # v1.3: "~" -> реальный путь
        os.makedirs(path, exist_ok=True)
        return f"[ок] папка готова: {path}"
    except OSError as e:
        return f"[ошибка] {e}"


# --------------------------------- GUI (осмотр) -----------------------------
def _visible_windows():
    from pywinauto import Desktop
    out = []
    for w in Desktop(backend="uia").windows():
        try:
            t = (w.window_text() or "").strip()
            if not t:
                continue
            try:
                pid = w.element_info.process_id
            except Exception:
                pid = "?"
            out.append((t, w, pid))
        except Exception:
            continue
    return out


@mcp.tool()
def list_windows() -> str:
    """Список открытых окон (заголовок, pid). Осмотр, без воздействий."""
    log("mcp tool_call: list_windows")
    try:
        wins = _visible_windows()[:40]
        if not wins:
            return "[нет видимых окон]"
        return "\n".join(f"{i}. {t!r} | pid={pid}" for i, (t, _w, pid) in enumerate(wins, 1))
    except ImportError:
        return "[ошибка] pywinauto не установлен: python -m pip install pywinauto pillow"
    except Exception as e:
        return f"[ошибка GUI] {e}"


@mcp.tool()
def get_window_controls(title_contains: str, control_type: str = "") -> str:
    """Список элементов окна (кнопки/поля/тексты: имя и тип) для ОСМОТРА.
    title_contains — часть заголовка окна; control_type необязателен, напр. 'Button' или 'Edit'."""
    log(f"mcp tool_call: get_window_controls {json.dumps(title_contains, ensure_ascii=False)}")
    try:
        needle = (title_contains or "").lower().strip()
        wins = _visible_windows()
        exact = [x for x in wins if x[0].lower() == needle]
        part = [x for x in wins if needle and needle in x[0].lower()]
        w = (exact or part or [(None, None, None)])[0][1]
        if w is None:
            avail = _cut("; ".join(x[0] for x in wins[:25]), 1500)
            return f"[ошибка] окно не найдено: '{title_contains}'. Доступны: {avail}"
        wanted = (control_type or "").strip().lower()
        interesting = {"Button", "Edit", "Text", "List", "ListItem", "ComboBox",
                       "CheckBox", "MenuItem", "Tab", "TabItem", "Hyperlink",
                       "Pane", "Document", "Spinner"}
        lines = []
        for el in w.descendants():
            try:
                ct = el.element_info.control_type or ""
                name = (el.window_text() or "").strip()
                aid = el.element_info.automation_id or ""
            except Exception:
                continue
            if wanted:
                if ct.lower() != wanted:
                    continue
            elif ct not in interesting:
                continue
            if not name and not aid:
                continue
            lines.append(f"{len(lines) + 1}. [{ct}] name={name!r} aid={aid!r}")
            if len(lines) >= 60:
                lines.append("...[обрезано]")
                break
        return "\n".join(lines) or "[элементы не найдены]"
    except ImportError:
        # v1.1: явная подсказка вместо сырой ошибки FastMCP (как в list_windows)
        return "[ошибка] pywinauto не установлен: python -m pip install pywinauto pillow"
    except Exception as e:
        return f"[ошибка GUI] {e}"


if __name__ == "__main__":
    log("=== mcp server pc-agent запущен")
    mcp.run()
