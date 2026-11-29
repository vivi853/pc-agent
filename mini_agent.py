# -*- coding: utf-8 -*-
"""
mini_agent.py v3.2.3 — агент поверх LM Studio: текстовый протокол tool-calls,
терминал+файлы, плюс GUI-управление через UI Automation (pywinauto).
Изменения v3.2.3 (по логам прогонов 28.11 на v3.2): (13) путь вида
~/agent_sandbox/... теперь раскрывается в реальный домашний путь ДО проверок
политики и до открытия файла — раньше abspath("~/...") считал "~" обычной
папкой, корректные пути модели ложно отклонялись ("запись только в
песочницу"), а read_file давал Errno 2; цикл sandbox-прогона уходил в
отказы до лимита шагов. Логика запретов не ослаблена: проверка песочницы
идёт ПОСЛЕ раскрытия "~", обход через ../ по-прежнему отсекается.
Изменения v3.1: (1) в запрос передаётся repeat_penalty=1.0, чтобы серверный
пресет 1.1 не портил JSON/код в tool-calls; (2) автоподбор id модели по
/v1/models, если захардкоженный id исчез после обновления/смены кванта.
Изменения v3.2 (по журналу прогонов 06.11): (3) run_shell форсирует UTF-8 —
лечит кракозябры после Win11; (4) type_text/click_element отклоняют пустое
имя элемента — раньше ввод уходил в случайный элемент, текст не попадал в
Блокнот, диалог сохранения не появлялся и агент циклил до лимита шагов;
(5) починен эндпоинт выгрузки VLM (/api/v1/models/unload на корне сервера,
а не /v1/api/v1/...); (6) посчётчик повторов одного вызова: 3-й повтор —
подсказка в контекст, 4-й — остановка.
Изменения v3.2.1 (страховки, поведение прежнего кода не меняет): (7) в запрос
явно передаётся max_tokens=1024 — страховка от «бесконечной» генерации, если в
пресете LM Studio выставлен большой/неограниченный лимит токенов; (8) журнал
agent_log.md ищется рядом с этим файлом (C:\\agent), а не в текущей папке
запуска — раньше при запуске из другой папки журнал писался туда и его
«не было видно»; (9) run_shell: cwd вне песочницы принимается только если
папка существует (иначе — тихий возврат в ~/agent_sandbox вместо ошибки).
Изменения v3.2.2 (только усиление политики, логика цикла прежняя):
(10) ВАЖНО: write_file/make_dir теперь проходят проверку allowed() и в
ручном режиме — раньше запись вне ~/agent_sandbox была возможна после одного
«y» (расхождение с MCP-сервером); ручное подтверждение остаётся для всех
записей; (11) жёстный чёрный список для shell во ВСЕХ режимах (КриптоПро,
Рутокен/CryptToken, kontur, certutil, reg.exe, sc.exe, netsh, msiexec,
uninstall и т.п.) — не снимается даже ответом «y»; (12) в авто-режимах
read_file/list_dir ограничены песочницей и папкой агента (C:\agent), чтобы
агент не вычитывал личные данные; в ручном режиме чтение по-прежнему
свободное (под ранбук: packet_for_qwen.txt читается агентом вручную).

Режимы:
  (без флагов)          — все действия по ручному подтверждению [y/N]
  --auto-readonly       — без вопросов, но только ЧТЕНИЕ (shell-белый список,
                          read_file/list_dir, list_windows/get_window_controls)
  --auto-sandbox        — чтение + запись, но файлы строго в ~/agent_sandbox;
                          GUI-изменения и запуск программ запрещены

GUI-инструменты требуют:  python -m pip install pywinauto pillow

Запуск:
  python mini_agent.py --auto-readonly
  python mini_agent.py --goal "Какие окна сейчас открыты? Кратко охарактеризуй, чем я занят." --auto-readonly
  python mini_agent.py --goal "Открой калькулятор (calc.exe), вычисли 123*456, назови результат"
"""

import argparse
import base64
import datetime
import inspect
import io
import json
import os
import re
import subprocess
import sys

try:
    from openai import OpenAI
except ImportError:
    sys.exit("Нужен пакет openai:  python -m pip install openai")

# ----------------------------- НАСТРОЙКИ ------------------------------------
BASE_URL = "http://localhost:1234/v1"
API_KEY = "lm-studio"
MODEL = "qwen2.5-coder-32b-instruct-heretic@q4_k_m"   # API id из /v1/models (суффикс @квант)
VLM_MODEL = "qwen2.5-vl-7b-instruct"   # «глаза»: id визуальной модели из /v1/models (флаг --vlm)
MAX_STEPS = 20
REQUIRE_CONFIRM = True
# v3.2.1: журнал рядом с этим файлом (C:\agent), а не в текущей папке запуска
AGENT_DIR = os.path.dirname(os.path.abspath(__file__))   # v3.2.2: папка агента — тоже зона чтения авто-режимов
LOG_FILE = os.path.join(AGENT_DIR, "agent_log.md")
WORKDIR = os.path.join(os.path.expanduser("~"), "agent_sandbox")
SHELL_TIMEOUT = 120
CONTEXT_TOKENS = 32768
SAFE_TOKENS = int(CONTEXT_TOKENS * 0.75)
MAX_TOKENS_ANSWER = 1024   # v3.2.1: явный лимит генерации одного хода
AUTO_MODE = ""          # "", "readonly", "sandbox"

DEFAULT_AUTO_GOAL = (
    "Собери сведения: версия ОС, CPU, GPU, свободное место на всех дисках - "
    "выведи таблицей. Используй только команды чтения."
)

GUI_INSTALL_HINT = "pywinauto не установлен:  python -m pip install pywinauto pillow"
HARD_DENY_SHELL = (   # v3.2.2: жёсткий стоп-лист — действует во ВСЕХ режимах, «y» не спасает
    "cryptopro", "криптопро", "rutoken", "crypttoken", "jnsmnd", "kontur", "sbis",
    "certutil", "certmgr", "makecert", "pvk2pfx",
    "reg add", "reg delete", "reg import", "reg.exe", "regedit", "reg query", "reg save", "gpo",
    "sc create", "sc delete", "sc config", "sc start", "sc stop", "services.msc",
    "netsh", "route add", "ipconfig /", "firewall.cpl", "netsh advfirewall",
    "msiexec", "appx", "winget", "choco", "scoop", "install-module",
    "format ", "diskpart", "takeown", "icacls", "cipher /",
    "schtasks", "taskkill /f /im lsass", "shutdown", "restart-computer", "stop-computer",
    "start-process", "start-vm", "vmware", "virtualbox", "vboxmanage",   # v3.2.3: запуск программ/ВМ из shell в обход launch_app
)

SYSTEM_PROMPT = (
    "Ты — агент, управляющий ПК с Windows (PowerShell + UI Automation). Инструменты:\n"
    '[0] run_shell(command, cwd="") — выполнить команду PowerShell.\n'
    "[1] read_file(path) — прочитать текстовый файл.\n"
    "[2] write_file(path, content) — записать текстовый файл.\n"
    "[3] list_dir(path) — список содержимого папки.\n"
    "[4] make_dir(path) — создать папку.\n"
    "[5] list_windows() — список открытых окон (заголовок, pid).\n"
    "[6] get_window_controls(title_contains, control_type=\"\") — список элементов окна "
    "(кнопки/поля/тексты) для нажатий; control_type необязателен, напр. 'Button'.\n"
    "[7] activate_window(title_contains) — фокус на окно.\n"
    "[8] click_element(title_contains, element_name) — клик по элементу окна.\n"
    "[9] type_text(title_contains, element_name, text) — ввод текста в элемент окна.\n"
    "[10] launch_app(command) — запустить программу (cmd, например calc.exe).\n"
    '[11] screenshot(save_path="") — сохранить снимок всего экрана в песочницу.\n'
    '[12] look_at_screen(question="...") — «глаза»: снять экран и вернуть текстовое\n'
    "     описание от визуальной модели (используй, когда UIA-данных не хватает).\n"
    "Системные диалоги (сохранение, подтверждение) — ОТДЕЛЬНЫЕ окна: их заголовок\n"
    "уточняй через list_windows, а кнопки зовутся 'Сохранить', 'Не сохранять',\n"
    "'Отмена'; закрытие без сохранения = click_element по 'Не сохранять'.\n"
    "v3.2-уточнения: поле ввода Блокнота/редактора ищи через\n"
    "get_window_controls(title, control_type='Edit') и передавай в type_text ТОЧНОЕ\n"
    "имя поля (пустое имя = ошибка); кнопки 'Сохранить'/'Не сохранять' существуют\n"
    "в дампе только если в окне ЕСТЬ несохранённые изменения — если после закрытия\n"
    "их нет, проверь look_at_screen, дошёл ли текст до поля, и вводи заново.\n\n"
    "ПРОТОКОЛ ВЫЗОВА — каждое действие строго одним блоком:\n"
    '<tools>{"name": "run_shell", "arguments": {"command": "Get-Date"}}</tools>\n'
    "После вызова жди сообщение, начинающееся с RESULT[имя]: — это вывод.\n"
    "Для GUI: сначала get_window_controls, потом клики по точным именам элементов.\n"
    "Когда данных достаточно, заверши ответ строкой 'FINAL:' и текстом ответа.\n"
    "Не откладывай ответ: если цель достигнута, пиши FINAL: в ближайшем ходе;\n"
    "финишные действия (закрыть окно и т.п.) делай до FINAL только если их просили.\n"
    "Правила: одна цель за раз; для чтения используй Get-CimInstance, Get-PSDrive,\n"
    "Get-ChildItem, Get-Content, Get-ComputerInfo, Get-Volume, systeminfo, dir;\n"
    "не пиши, не удаляй, не запускай и не кликай без явной нужды."
)

# ------------------------- БЕЛЫЙ СПИСОК / ПОЛИТИКА --------------------------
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
GUI_READ = {"list_windows", "get_window_controls", "screenshot", "look_at_screen"}
GUI_WRITE = {"activate_window", "click_element", "type_text", "launch_app"}

AUTO_DENY_SHELL = (
    "[авто-отклонено] команда вне белого списка чтения. Используй ОДНУ читающую команду "
    "без ';', перенаправлений и записи: Get-CimInstance, Get-PSDrive, Get-ChildItem, "
    "Get-Content, Get-ComputerInfo, Get-Volume, dir, hostname, whoami, systeminfo "
    "(конвейер | Select-Object / | Format-Table разрешён)."
)
AUTO_DENY_GUI = ("[авто-отклонено] GUI-действия (клики, ввод, запуск программ) запрещены "
                 "в авто-режимах. Для них нужен запуск без --auto-readonly/--auto-sandbox "
                 "с ручными подтверждениями.")
AUTO_DENY_WRITE = ("[авто-отклонено] запись возможна только внутри песочницы ~/agent_sandbox "
                   "(флаг path вида C:\\Users\\...\\agent_sandbox\\...).")


def _norm_path(p: str) -> str:
    """v3.2.3: раскрывает "~" (модель стабильно пишет ~/agent_sandbox/...) и
    приводит путь к абсолютному ДО проверок политики. Без этого abspath("~/x")
    давал <cwd>\\~\\x, песочница не узнавалась, read_file — Errno 2."""
    s = (p or "").strip().strip('"')
    if s == "~" or s.startswith("~" + os.sep) or s.startswith("~/"):
        s = os.path.join(os.path.expanduser("~"), s[1:].lstrip("/\\"))
    return os.path.abspath(s)


def _in_sandbox(p: str) -> bool:
    ap = _norm_path(p)   # v3.2.3: раскрытие "~" перед сравнением с песочницей
    wp = os.path.abspath(WORKDIR)
    return ap == wp or ap.startswith(wp + os.sep)


def _readable_auto(p: str) -> bool:
    """v3.2.2: в авто-режимах чтение разрешено только из песочницы и папки агента."""
    ap = _norm_path(p)   # v3.2.3: те же правила для "~"
    for base in (os.path.abspath(WORKDIR), AGENT_DIR):
        if ap == base or ap.startswith(base + os.sep):
            return True
    return False


def allowed(name: str, args: dict) -> str:
    """'ok' | текст причины отказа. v3.2.2: вызывается во ВСЕХ режимах
    (жёсткие запреты не снимаются даже ручным подтверждением 'y')."""
    c = ""
    if name == "run_shell":
        c = (args.get("command") or "").lower().strip()
        # v3.2.2: жёсткий стоп-лист — вне зависимости от AUTO_MODE
        if any(b in c for b in HARD_DENY_SHELL):
            return ("[запрещено] команда затрагивает защищённые зоны ПК "
                    "(КриптоПро/Рутокен/сертификаты/реестр/службы/сеть/установка ПО). "
                    "Это красная линия проекта — выполните действие вручную сами.")
    if not AUTO_MODE:
        return "ok"
    if name in GUI_READ:
        return "ok"
    if name in GUI_WRITE:
        return AUTO_DENY_GUI
    if name in ("read_file", "list_dir"):
        # v3.2.2: авто-режимы читают только песочницу и папку агента
        return "ok" if _readable_auto(args.get("path", "")) else (
            "[авто-отклонено] в авто-режимах чтение доступно только внутри "
            "~/agent_sandbox и папки агента (C:\\agent)")
    if name in ("write_file", "make_dir"):
        if AUTO_MODE == "readonly":
            return "[авто-отклонено] в режиме только чтения запись запрещена"
        return "ok" if _in_sandbox(args.get("path", "")) else AUTO_DENY_WRITE
    if name == "run_shell":
        if not c or any(ch in c for ch in "><;&"):
            return AUTO_DENY_SHELL
        if any(b in c for b in BLACKLIST):
            return AUTO_DENY_SHELL
        return "ok" if c.startswith(READONLY_PREFIXES) else AUTO_DENY_SHELL
    return f"[авто-отклонено] инструмент {name} недоступен в авто-режиме"


# ----------------------------- ИНСТРУМЕНТЫ ----------------------------------
def _cut(text: str, limit: int = 8000) -> str:
    return text if len(text) <= limit else text[:limit] + f"\n...[обрезано, всего {len(text)} симв.]"


def run_shell(command: str, cwd: str = "") -> str:
    try:
        # v3.2.1: cwd принимается только если папка существует; иначе — песочница
        workdir = WORKDIR
        if cwd and os.path.isdir(_norm_path(cwd)):   # v3.2.3: cwd тоже понимает "~"
            workdir = _norm_path(cwd)
        # v3.2: форсируем UTF-8 в piped-выводе PowerShell, иначе после Win11
        # русские буквы приходят кракозябрами (CP866/CP1251 вместо UTF-8)
        wrapped = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                   "chcp 65001 | Out-Null; " + command)
        p = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", wrapped],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=SHELL_TIMEOUT, cwd=workdir,
        )
        out = (p.stdout or "") + (("\n[stderr]\n" + p.stderr) if p.stderr else "")
        return f"[code {p.returncode}]\n{_cut(out)}"
    except subprocess.TimeoutExpired:
        return "[ошибка] команда превысила таймаут и прервана"


def read_file(path: str) -> str:
    try:
        with open(_norm_path(path), "r", encoding="utf-8", errors="replace") as f:   # v3.2.3: поддержка "~"
            return _cut(f.read(), 20000)
    except OSError as e:
        return f"[ошибка] {e}"


def write_file(path: str, content: str) -> str:
    try:
        path = _norm_path(path)   # v3.2.3: "~" раскрываем до записи (иначе файл лёг бы в папку "~")
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return f"[ок] записано {len(content)} симв. в {path}"
    except OSError as e:
        return f"[ошибка] {e}"


def make_dir(path: str) -> str:
    try:
        path = _norm_path(path)   # v3.2.3: поддержка "~"
        os.makedirs(path, exist_ok=True)
        return f"[ок] папка готова: {path}"
    except OSError as e:
        return f"[ошибка] {e}"


def list_dir(path: str) -> str:
    try:
        items = []
        for i, e in enumerate(os.scandir(_norm_path(path))):   # v3.2.3: поддержка "~"
            if i >= 200:
                items.append("...[ещё записи]")
                break
            size = "" if e.is_dir() else f" {e.stat().st_size} Б"
            items.append(("DIR  " if e.is_dir() else "FILE ") + e.name + size)
        return "\n".join(items) or "[пусто]"
    except OSError as e:
        return f"[ошибка] {e}"


def launch_app(command: str) -> str:
    try:
        subprocess.Popen(command, shell=True)
        return f"[ок] запущено: {command}. Появление окна займёт 1-5 с."
    except OSError as e:
        return f"[ошибка запуска] {e}"


# --------------------------------- GUI --------------------------------------
def _desktop():
    try:
        from pywinauto import Desktop
    except ImportError:
        raise RuntimeError(GUI_INSTALL_HINT)
    return Desktop(backend="uia")


def _visible_windows():
    out = []
    for w in _desktop().windows():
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


def list_windows() -> str:
    try:
        wins = _visible_windows()[:40]
        if not wins:
            return "[нет видимых окон]"
        return "\n".join(f"{i}. {t!r} | pid={pid}" for i, (t, _w, pid) in enumerate(wins, 1))
    except Exception as e:
        return f"[ошибка GUI] {e}"


def _find_window(title_contains: str):
    needle = (title_contains or "").lower().strip()
    wins = _visible_windows()
    exact = [x for x in wins if x[0].lower() == needle]
    part = [x for x in wins if needle and needle in x[0].lower()]
    if exact:
        return exact[0][1]
    if part:
        return part[0][1]
    avail = _cut("; ".join(x[0] for x in wins[:25]), 1500)
    log(f"window not found: {title_contains!r}; available: {avail}")
    return f"[ошибка] окно не найдено: '{title_contains}'. Доступны: {avail}"


INTERESTING_CT = {"Button", "Edit", "Text", "List", "ListItem", "ComboBox",
                  "CheckBox", "MenuItem", "Tab", "TabItem", "Hyperlink",
                  "Pane", "Document", "Spinner"}


def get_window_controls(title_contains: str, control_type: str = "") -> str:
    w = _find_window(title_contains)
    if isinstance(w, str):
        return w
    try:
        wanted = (control_type or "").strip().lower()
        lines = []
        for el in w.descendants():          # без kwargs: pywinauto 0.6.9 не любит кортежи
            try:
                ct = el.element_info.control_type or ""
                name = (el.window_text() or "").strip()
                aid = el.element_info.automation_id or ""
            except Exception:
                continue
            if wanted:
                if ct.lower() != wanted:
                    continue
            elif ct not in INTERESTING_CT:
                continue
            if not name and not aid:
                continue
            lines.append(f"{len(lines) + 1}. [{ct}] name={name!r} aid={aid!r}")
            if len(lines) >= 60:
                lines.append("...[обрезано]")
                break
        return "\n".join(lines) or "[элементы не найдены]"
    except Exception as e:
        return f"[ошибка GUI] {e}"


def activate_window(title_contains: str) -> str:
    w = _find_window(title_contains)
    if isinstance(w, str):
        return w
    try:
        w.set_focus()
        return f"[ок] фокус на окне: {w.window_text()!r}"
    except Exception as e:
        return f"[ошибка] {e}"


def _find_element(w, element_name: str):
    needle = (element_name or "").lower().strip()
    try:
        els = w.descendants()
    except Exception as e:
        return None, f"[ошибка] {e}"
    named = []
    for el in els:
        try:
            n = (el.window_text() or "").lower().strip()
            a = (el.element_info.automation_id or "").lower()
        except Exception:
            continue
        if n == needle or a == needle:
            return el, None
        if needle and (needle in n or needle in a):
            named.append(el)
    return (named[0], None) if named else (None,
           f"[ошибка] элемент '{element_name}' не найден. Сначала вызови get_window_controls.")


def click_element(title_contains: str, element_name: str) -> str:
    w = _find_window(title_contains)
    if isinstance(w, str):
        return w
    # v3.2: пустое имя элемента раньше матчилось на случайный элемент
    if not (element_name or "").strip():
        return ("[ошибка] не указано имя элемента. Сначала вызови "
                "get_window_controls(title_contains, control_type='Button' или 'Edit') "
                "и передай точное имя элемента из списка.")
    el, err = _find_element(w, element_name)
    if el is None:
        return err
    try:
        el.click_input()
        return f"[ок] клик по [{el.element_info.control_type}] {element_name!r} в окне {w.window_text()!r}"
    except Exception as e:
        return f"[ошибка клика] {e}"


def type_text(title_contains: str, element_name: str, text: str) -> str:
    w = _find_window(title_contains)
    if isinstance(w, str):
        return w
    # v3.2: без точного имени поля ввод уходил в случайный элемент (текст
    # не попадал в редактор → диалог сохранения не появлялся → цикл)
    if not (element_name or "").strip():
        return ("[ошибка] не указано имя поля ввода. Сначала вызови "
                "get_window_controls(title_contains, control_type='Edit') "
                "и передай точное имя поля (напр. 'Текстовый редактор').")
    el, err = _find_element(w, element_name)
    if el is None:
        return err
    try:
        el.click_input()
        try:
            el.set_edit_text(text)
            return f"[ок] текст введён в {element_name!r}: {text[:50]!r}"
        except Exception:
            el.type_keys(text, with_spaces=True, pause=0.05)
            return f"[ок] текст набран в {element_name!r}: {text[:50]!r}"
    except Exception as e:
        return f"[ошибка ввода] {e}"


# --------------------------------- ГЛАЗА ------------------------------------
client = None  # создаётся в main()


def _grab_jpeg_bytes(max_width: int = 1280) -> bytes:
    import mss
    from PIL import Image
    with mss.MSS() as sct:
        shot = sct.grab(sct.monitors[0])          # все мониторы
        img = Image.frombytes("RGB", shot.size, shot.rgb)
    if img.width > max_width:
        img = img.resize((max_width, int(img.height * max_width / img.width)))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def screenshot(save_path: str = "") -> str:
    try:
        data = _grab_jpeg_bytes(max_width=4096)
    except Exception as e:
        return f"[ошибка скриншота] {e} (нужно: python -m pip install mss pillow)"
    path = save_path or os.path.join(
        WORKDIR, f"screen_{datetime.datetime.now():%Y%m%d_%H%M%S}.jpg")
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return f"[ок] кадр сохранён: {path} ({len(data)} Б)"
    except OSError as e:
        return f"[ошибка] {e}"


def _try_unload_vlm() -> None:
    """Выгрузить VLM после «взгляда», чтобы не держать +6 ГБ в RAM.
    v3.2: эндпоинт живёт на КОРНЕ сервера (http://localhost:1234/api/v1/models/unload),
    а не на /v1/... — раньше запрос уходил на /v1/api/v1/... и молча не выгружал."""
    try:
        import httpx
        root = BASE_URL[: -len("/v1")] if BASE_URL.endswith("/v1") else BASE_URL
        inst = None
        try:
            r = httpx.get(root + "/api/v1/models", timeout=20)
            for m in (r.json().get("data") or []):
                mid = str(m.get("id") or m.get("model_id") or "")
                if mid == VLM_MODEL or mid.startswith(VLM_MODEL + "@"):
                    inst = m.get("instance_id") or m.get("id") or mid
                    break
        except Exception as e:
            log(f"vlm list failed: {e}")
        if not inst:
            inst = VLM_MODEL
        r = httpx.post(root + "/api/v1/models/unload",
                       json={"instance_id": inst}, timeout=20)
        log(f"vlm unload: HTTP {r.status_code} {r.text[:120]}")
    except Exception as e:
        log(f"vlm unload failed: {e}")


def look_at_screen(question: str = "Опиши 3-5 предложениями, что происходит на экране.") -> str:
    if client is None:
        return "[ошибка] клиент не готов"
    try:
        data = _grab_jpeg_bytes()
    except Exception as e:
        return f"[ошибка скриншота] {e} (нужно: python -m pip install mss pillow)"
    b64 = base64.b64encode(data).decode()
    try:
        r = client.chat.completions.create(
            model=VLM_MODEL, temperature=0.2,
            messages=[{"role": "user", "content": [
                {"type": "text", "text": question},
                {"type": "image_url",
                 "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}]}],
        )
        out = (r.choices[0].message.content or "").strip()
        log(f"eyes: вопрос={question[:120]!r} ответ={out[:200]!r}")
        _try_unload_vlm()
        return f"[глаза] {out}" if out else "[глаза] пустой ответ визуальной модели"
    except Exception as e:
        return (f"[ошибка глаз] {type(e).__name__}: {e} "
                f"(визуальная модель '{VLM_MODEL}' доступна на сервере? проверьте /v1/models и флаг --vlm)")


EXECUTORS = {
    "run_shell": run_shell, "read_file": read_file, "write_file": write_file,
    "list_dir": list_dir, "make_dir": make_dir, "launch_app": launch_app,
    "list_windows": list_windows, "get_window_controls": get_window_controls,
    "activate_window": activate_window, "click_element": click_element,
    "type_text": type_text, "screenshot": screenshot, "look_at_screen": look_at_screen,
}


# ------------------------ ПАРСЕР ТЕКСТОВОГО ПРОТОКОЛА -----------------------
def _balanced(text: str, start: int):
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def _load_json_loose(s: str):
    if not s:
        return None
    s = s.strip()
    try:
        d = json.loads(s)
        if isinstance(d, dict) and "name" in d:
            return d
    except Exception:
        pass
    m = re.search(r'"name"\s*:\s*"([^"]+)"', s)
    if not m:
        return None
    args = {}
    am = re.search(r'"arguments"\s*:\s*', s)
    if am:
        sidx = s.find("{", am.end())
        if sidx != -1:
            blob = _balanced(s, sidx)
            if blob:
                try:
                    args = json.loads(blob)
                except Exception:
                    args = {}
    return {"name": m.group(1), "arguments": args}


def parse_tool_calls(text: str):
    found = []
    for m in re.finditer(r"<tools\s*>(.*?)</tools>", text, re.S | re.I):
        obj = _load_json_loose(m.group(1))
        if obj:
            found.append(obj)
    if not found:
        for m in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S):
            obj = _load_json_loose(m.group(1))
            if obj:
                found.append(obj)
    if not found:
        for m in re.finditer(r'\{\s*"name"', text):
            sidx = text.rfind("{", 0, m.start() + 1)
            blob = _balanced(text, sidx) if sidx != -1 else None
            obj = _load_json_loose(blob) if blob else None
            if obj:
                found.append(obj)
    out = []
    for c in found:
        args = c.get("arguments") or c.get("parameters") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                args = {}
        if c.get("name") and isinstance(args, dict):
            out.append((c["name"], args))
    return out


# ----------------------------- СЛУЖЕБНОЕ ------------------------------------
def log(line: str) -> None:
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {line}\n")


def _est_tokens(messages) -> int:
    return sum(len(json.dumps(m, ensure_ascii=False)) // 3 for m in messages)


def _trim_history(messages) -> list:
    while _est_tokens(messages) > SAFE_TOKENS and len(messages) > 4:
        i = 2
        if i >= len(messages):
            break
        m = messages[i]
        if m.get("role") == "assistant" and m.get("tool_calls"):
            j = i + 1
            while j < len(messages) and messages[j].get("role") == "tool":
                j += 1
            del messages[i:j]
        else:
            del messages[i]
    return messages


def confirm(name: str, args: dict) -> bool:
    print(f"\n>>> Агент хочет: {name}({json.dumps(args, ensure_ascii=False)[:400]})")
    return input("    Разрешить? [y/N] ").strip().lower() in ("y", "yes", "да")


def _call_tool(fn, args: dict) -> str:
    """Вызов инструмента с защитой: лишние аргументы отбрасываются,
    любые исключения превращаются в строку-результат (агент не падает)."""
    try:
        sig = inspect.signature(fn)
        accepted = {k: v for k, v in args.items() if k in sig.parameters}
        dropped = sorted(set(args) - set(accepted))
        if dropped:
            log(f"dropped unknown args for {fn.__name__}: {dropped}")
            print(f"    [примечание] отброшены неизвестные аргументы: {dropped}")
        return fn(**accepted)
    except Exception as e:
        log(f"tool exception: {fn.__name__}: {type(e).__name__}: {e}")
        return f"[ошибка инструмента {fn.__name__}] {type(e).__name__}: {e}"


def execute_one(name: str, args: dict) -> str:
    log(f"tool_call: {name} {json.dumps(args, ensure_ascii=False)}")
    # v3.2.2: политика проверяется ВСЕГДА (жёсткие запреты не обходятся «y»),
    # в ручном режиме дополнительно — ручное подтверждение
    deny = allowed(name, args)
    if deny != "ok":
        print("    [политика]: ОТКЛОНЕНО")
        log(f"{'auto-' + AUTO_MODE if AUTO_MODE else 'policy'}: deny {name}")
        return deny
    if AUTO_MODE:
        print("    [авто-режим]: разрешено")
        log(f"auto-{AUTO_MODE}: allow {name}")
    elif REQUIRE_CONFIRM and not confirm(name, args):
        return "[отклонено пользователем] операция НЕ выполнена"
    fn = EXECUTORS.get(name)
    return _call_tool(fn, args) if fn else f"[ошибка] неизвестный инструмент {name}"


# ----------------------------- ГЛАВНЫЙ ЦИКЛ ---------------------------------
def main() -> None:
    global AUTO_MODE, MAX_STEPS, MODEL, VLM_MODEL, client
    ap = argparse.ArgumentParser(description="Мини-агент LM Studio v4 (терминал+файлы+GUI+глаза)")
    ap.add_argument("--goal", default="")
    ap.add_argument("--model", default="", help="Переопределить модель (id из /v1/models)")
    ap.add_argument("--vlm", default="", help="Переопределить визуальную модель (id из /v1/models)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--auto-readonly", action="store_true")
    mode.add_argument("--auto-sandbox", action="store_true")
    ap.add_argument("--max-steps", type=int, default=MAX_STEPS)
    a = ap.parse_args()
    AUTO_MODE = "readonly" if a.auto_readonly else ("sandbox" if a.auto_sandbox else "")
    MAX_STEPS = a.max_steps
    if a.model.strip():
        MODEL = a.model.strip()
    if a.vlm.strip():
        VLM_MODEL = a.vlm.strip()

    client = OpenAI(base_url=BASE_URL, api_key=API_KEY)
    os.makedirs(WORKDIR, exist_ok=True)

    # v3.1: автоподбор id модели (id меняются после обновлений/смены кванта)
    try:
        ids = [m.id for m in client.models.list()]
        if MODEL not in ids:
            alt = next((i for i in ids if "coder" in i.lower()), None) or \
                  next((i for i in ids if i != VLM_MODEL), None)
            if alt:
                print(f"[предупреждение] модели '{MODEL}' нет на сервере,"
                      f" использую '{alt}'")
                log(f"model id auto-switch: {MODEL} -> {alt}")
                MODEL = alt
            else:
                sys.exit(f"На сервере нет моделей: {ids}")
        if VLM_MODEL not in ids:
            print(f"[предупреждение] VLM '{VLM_MODEL}' не загружена —"
                  f" инструмент look_at_screen будет недоступен")
    except Exception as e:
        print(f"[предупреждение] не удалось прочитать /v1/models: {e}")

    goal = a.goal.strip() or (DEFAULT_AUTO_GOAL if AUTO_MODE else input("Цель для агента: ").strip())
    if not goal:
        sys.exit("Пустая цель")

    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": goal}]
    log(f"=== НОВАЯ ЦЕЛЬ (режим: {AUTO_MODE or 'подтверждения вручную'}): {goal}")
    nudge_used = 0
    last_turn_key = None
    repeat_count = 0
    call_counter = {}   # v3.2: (имя, аргументы) -> {n, последний результат}

    for step in range(1, MAX_STEPS + 1):
        print(f"\n--- шаг {step}/{MAX_STEPS} ---")
        _trim_history(messages)
        try:
            resp = client.chat.completions.create(
                model=MODEL, messages=messages, temperature=0.2, top_p=0.9,
                max_tokens=MAX_TOKENS_ANSWER,   # v3.2.1: страховка от «бесконечной» генерации
                # v3.1: гасим серверный repeat_penalty (пресет 1.1 ломает JSON/код
                # в tool-calls); 1.0 = без штрафа. Передаётся через extra_body,
                # т.к. параметр нестандартный для OpenAI-клиента.
                extra_body={"repeat_penalty": 1.0},
            )
        except Exception as e:
            # если сервер вдруг отвергнет repeat_penalty в теле (400) —
            # повторяем запрос без extra_body, чтобы агент не падал
            if "400" not in str(e):
                raise
            log("repeat_penalty rejected by server, retry without extra_body")
            resp = client.chat.completions.create(
                model=MODEL, messages=messages, temperature=0.2, top_p=0.9,
                max_tokens=MAX_TOKENS_ANSWER,
            )
        msg = resp.choices[0].message

        if getattr(msg, "tool_calls", None):
            messages.append(json.loads(msg.model_dump_json()))
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                result = execute_one(tc.function.name, args)
                print(_cut(result, 1500))
                log(f"result(native): {_cut(result, 500)}")
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})
            continue

        text = (msg.content or "").strip()
        calls = parse_tool_calls(text)
        if calls:
            print(f"    распознано вызовов: {len(calls)}")
            answers = []
            turn_key = []
            hints = []
            for name, args in calls[:8]:
                result = execute_one(name, args)
                print(_cut(result, 1500))
                log(f"result(text): {_cut(result, 500)}")
                answers.append(f"RESULT[{name}]:\n{result}")
                turn_key.append((name, json.dumps(args, sort_keys=True, ensure_ascii=False),
                                 result[:120]))
                # v3.2: посчётчик ПОВТОРОВ ОДНОГО вызова (лечит «медленные»
                # циклы вроде четырёх кликов по несуществующей «Не сохранять»)
                key = (name, json.dumps(args, sort_keys=True, ensure_ascii=False))
                st = call_counter.setdefault(key, {"n": 0, "r": None})
                st["n"] += 1
                same = (st["r"] == result[:200])
                st["r"] = result[:200]
                if same and st["n"] == 3:
                    hints.append(
                        f"[СИСТЕМА] Ты уже 3-й раз повторяешь {name} с теми же "
                        f"аргументами и тем же результатом. Смени подход: другой "
                        f"элемент/окно/инструмент, другой control_type в "
                        f"get_window_controls, или пиши FINAL:.")
                if same and st["n"] >= 4:
                    print(f"Один вызов {name} с тем же результатом {st['n']} раза"
                          f" — остановка.")
                    log(f"=== стоп: повтор {name} x{st['n']}")
                    return
            payload = "\n\n".join(answers)
            if hints:
                payload += "\n\n" + "\n".join(hints)
            repeat_count = repeat_count + 1 if turn_key == last_turn_key else 0
            last_turn_key = turn_key
            if repeat_count >= 3:
                print("Один и тот же вызов с тем же результатом 4 раза подряд — остановка.")
                log("=== стоп: зацикливание (4 одинаковых хода)")
                return
            if repeat_count >= 1:
                payload += ("\n\n[СИСТЕМА] Ты повторяешь один и тот же вызов с тем же результатом. "
                            "Смени подход: сначала list_windows, затем другое окно/элемент/инструмент "
                            "— или пиши FINAL:. Кнопки системных диалогов ('Сохранить', 'Не сохранять', "
                            "'Отмена') живут в ОТДЕЛЬНОМ окне диалога, не в основном окне приложения.")
            messages.append({"role": "assistant", "content": text})
            messages.append({"role": "user", "content": payload})
            continue

        if text and len(text) > 40:
            print("ФИНАЛ:", _cut(text, 4000))
            log(f"ФИНАЛ: {_cut(text, 1500)}")
            return

        nudge_used += 1
        if nudge_used >= 2:
            print("Модель не выдаёт ни вызовов, ни внятного ответа — стоп.")
            log("=== стоп: нет прогресса (пустые ходы)")
            return
        messages.append({"role": "assistant", "content": text})
        messages.append({"role": "user",
                         "content": "Сейчас был вызов не в протоколе. Либо выполни один вызов "
                                    '<tools>{"name": "...", "arguments": {...}}</tools>, '
                                    "либо напиши 'FINAL:' и ответ."})

    print("Достигнут лимит шагов.")
    log("=== лимит шагов исчерпан")


if __name__ == "__main__":
    main()
