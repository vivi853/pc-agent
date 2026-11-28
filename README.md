# pc-agent — локальный агент «LM Studio управляет ПК»

Связка **«LM Studio = мозг, Python = руки»** на домашнем ПК (Windows 11, GPU 16 ГБ VRAM):
локальная модель `qwen2.5-coder-32b-instruct-heretic` через OpenAI-совместимый сервер
`http://localhost:1234/v1` выдаёт tool-calls, а Python-код исполняет их: терминал, файлы,
GUI через UI Automation (pywinauto), «глаза» через VLM `qwen2.5-vl-7b-instruct`.

Никаких облачных API: всё крутится локально. Репозиторий = исходники и документация;
**исполняющая среда — ПК пользователя** (рабочая папка `C:\agent`), см. § «Работа через Qwen Coder».

---

## Состав

| Файл | Что это |
|---|---|
| `mini_agent.py` (v3.2.2) | Автономный агент: текстовый протокол `<tools>…</tools>`, терминал+файлы+GUI, режимы подтверждений / `--auto-readonly` / `--auto-sandbox`, жёсткий стоп-лист красных линий, анти-loop, журнал `agent_log.md` |
| `agent_mcp_server.py` (v1.1) | MCP-сервер «pc-agent» (FastMCP) — те же руки и та же политика для **чат-режима LM Studio** |
| `mcp_pc_agent.json` | Конфиг подключения MCP в LM Studio (абсолютные пути ПК: `C:\Users\maylz\…\python.exe`, `C:\agent\agent_mcp_server.py`) |
| `chat_system_prompt.txt` | Системный промпт чата LM Studio с MCP-инструментами (политика безопасности) |
| `test_toolcall.py` (v3.2) | Быстрая проверка связки «сервер + tool calling модели» (оба протокола: нативный и текстовый) |
| `collect_diag.ps1` | Read-only сборщик диагностики ПК → `diag_packet.txt` (ASCII-only: PowerShell 5.1 без UTF-8 BOM читает .ps1 как CP1251) |
| `docs/analysis_current.md` | Анализ состояния на 07.11.2026 (+дополнение 09.11): диагноз «агент замолчал после апгрейда Win11», очередь работ |
| `docs/README_fix.md` | Ранбук возобновления v2.1: починка PATH/псевдонимов, 3 пункта LM Studio, прогоны 1–2, самопроверка |
| `docs/vm_polygon_draft.md` | ЧЕРНОВИК пакета «ВМ-полигон» (VirtualBox, снапшоты, односторонние шары, USB/Рутокен — нет); финализация после зелёных прогонов |
| `docs/qwen_coder_start_prompt.md` | Стартовый промпт для продолжения работы в Qwen Coder |

## Установка и запуск (на ПК, Windows)

```powershell
# 1. зависимости (интерпретатор: C:\Users\maylz\AppData\Local\Python\bin\python.exe, 3.14.6)
python -m pip install -r requirements.txt

# 2. LM Studio: сервер Developer -> Status: Running (127.0.0.1:1234),
#    пресет agent-main-32b: repeat penalty 1.05 + Save; VLM выгрузить (Eject), GPU-слоёв VLM = 0

# 3. проверка связки
python test_toolcall.py

# 4. прогоны агента
python mini_agent.py --auto-readonly --goal "Собери кратко: версия ОС, свободное место на дисках C: и E:, список открытых окон."
python mini_agent.py --goal "Открой Блокнот, вставь строку 'проверка агента 123', убедись через look_at_screen, закрой без сохранения"

# 5. диагностика для отчёта
powershell -ExecutionPolicy Bypass -File .\collect_diag.ps1
```

Чат-режим LM Studio с MCP: Model Server → mcp.json → вставить содержимое
`mcp_pc_agent.json`; в чате включить инструменты; системный промпт — из `chat_system_prompt.txt`.

## Режимы и политика безопасности (красные линии)

- **Подтверждения (по умолчанию):** каждое действие — вопрос `Разрешить? [y/N]`.
- **`--auto-readonly`:** без вопросов, но только чтение (белый список shell, чтение файлов, осмотр окон).
- **`--auto-sandbox`:** чтение + запись, но файлы строго в `~/agent_sandbox`; GUI-воздействия и запуск программ запрещены.
- **MCP/чат-режим:** shell только чтение, запись только в `~/agent_sandbox`, GUI только осмотр.
- НЕ прикасаться: КриптоПро, Рутокен, Контур, сертификаты/ключи, реестр, службы, сетевые настройки, установка/удаление ПО.
- Всё рискованное — только на **ВМ-полигон (VirtualBox)**: на этом ПК живут КЭП/Рутокен.
- Журнал `agent_log.md` не отключать никогда (в git не коммитится, см. `.gitignore`).

## Текущее состояние и очередь работ (на 09.11.2026)

Диагноз закрыт: после inplace-апгрейда до Win11 26H2 первой в PATH встала заглушка
Microsoft Store `WindowsApps\python.exe` — запуски «молчали». Лечится отключением
псевдонимов (ранбук, шаг 1). Код и сервер пережили апгрейд.

Эталон `mini_agent.py` v3.2.2 (15.11, усиление политики поверх v3.2.1): **42601 Б,
SHA256 7e191bbdcb809b31e6925741bfbae9255d86cfcaeb0e2e2eb80352e3538185c3** —
жёсткий стоп-лист shell во всех режимах (КриптоПро/Рутокен/сертификаты/реестр/службы/
сеть/установка), запись вне песочницы требует подтверждения даже в ручном режиме,
чтение в авто-режимах ограничено песочницей и папкой агента.
Предыдущие эталоны: v3.2.1 — 38884 Б, SHA256 b7e794e8…00245; v3.2 — 37329 Б,
SHA256 2fc5b6a2…7c53d (прогоны 1–2 допустимы на любом из трёх, но рекомендуется v3.2.2).

Открытые хвосты:
1. Пресет `agent-main-32b`: repeat penalty всё ещё 1.1 → поставить 1.05 + Save (в коде есть страховка `repeat_penalty=1.0`).
2. VLM: GPU-слоёв = 0 и Eject (на скриншоте 07.11 загружена, делит VRAM).
3. Прогоны 1–2 по ранбуку на v3.2 не выполнены: ждать от пользователя `run1.txt`, `run2.txt`, `agent_log.md`, `packet_for_qwen.txt`.
4. Дальше по плану: пакет «ВМ-полигон», GUI-инструменты v2, зрение по требованию, UFO².

Подробности: `docs/analysis_current.md`, `docs/README_fix.md`.

## Работа через Qwen Coder (workflow)

- **Репозиторий = источник кода и docs.** Среда Qwen Coder — НЕ исполняющая: агент, GUI и
  nvidia-smi там не запустить. Qwen Coder правит код/доки, пользователь прогоняет на ПК и присылает логи.
- После правок от Qwen Coder: `git pull` на ПК (или скачать изменённые файлы) → заменить в `C:\agent`
  (старую версию файла сначала в backup) → прогон → логи обратно в чат/репозиторий.
- Стартовый промпт новой сессии: `docs/qwen_coder_start_prompt.md`.

## Публикация репозитория на GitHub

Папка уже содержит git-коммит. Создать пустой приватный репозиторий на GitHub
(github.com → New → имя `pc-agent`, Private, **без** README/.gitignore/license), затем:

```powershell
git remote add origin https://github.com/vivi853/pc-agent.git
git push -u origin main
```

Либо одной командой, если установлен GitHub CLI:
`gh repo create pc-agent --private --source=pc-agent --remote=origin --push`
