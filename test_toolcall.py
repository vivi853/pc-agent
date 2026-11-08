# -*- coding: utf-8 -*-
"""
test_toolcall.py (v3.2) — быстрая проверка связки «LM Studio сервер + tool calling модели».
Запуск:  pip install openai  ->  python test_toolcall.py
Ожидаемый результат: «OK: модель запросила инструмент» и валидный JSON аргументов.
v3.2: засчитывает ОБА протокола — нативный tool_calls И текстовый <tools>{...}</tools>
(мини-агент работает именно с текстовым, поэтому прежний «FAIL» при <tools> был ложным).
"""
import json
import re

from openai import OpenAI

BASE_URL = "http://localhost:1234/v1"
MODEL = "qwen2.5-coder-32b-instruct-heretic@q4_k_m"   # <-- id из GET http://localhost:1234/v1/models

client = OpenAI(base_url=BASE_URL, api_key="lm-studio")

print("Модели на сервере:", [m.id for m in client.models.list()])

tools = [{
    "type": "function",
    "function": {
        "name": "get_pc_info",
        "description": "Вернуть имя компьютера и версию ОС",
        "parameters": {"type": "object", "properties": {}},
    },
}]

r = client.chat.completions.create(
    model=MODEL,
    messages=[{"role": "user",
               "content": "Обязательно вызови инструмент get_pc_info и перескажи его результат."}],
    tools=tools,
    temperature=0.2,
)
msg = r.choices[0].message

if msg.tool_calls:
    tc = msg.tool_calls[0]
    print("OK: модель запросила инструмент (нативный protocol):",
          tc.function.name, tc.function.arguments)
    try:
        json.loads(tc.function.arguments or "{}")
        print("OK: аргументы — валидный JSON")
    except json.JSONDecodeError:
        print("ВНИМАНИЕ: аргументы — НЕ валидный JSON (проблема шаблона tool calling)")
elif re.search(r"<tools\s*>", msg.content or "", re.I):
    m = re.search(r"<tools\s*>(.*?)</tools>", msg.content, re.S | re.I)
    blob = m.group(1).strip() if m else ""
    print("OK: модель запросила инструмент ТЕКСТОВЫМ протоколом <tools> —"
          " мини-агент понимает именно его:")
    print("   ", blob[:200])
    try:
        d = json.loads(blob)
        ok = isinstance(d, dict) and d.get("name") == "get_pc_info"
        print("OK: аргументы — валидный JSON" + (", имя инструмента верное" if ok
              else ", но имя инструмента отличается"))
    except json.JSONDecodeError:
        print("ВНИМАНИЕ: внутри <tools> НЕ валидный JSON (проблема шаблона tool calling)")
else:
    print("FAIL: tool_calls нет. Текстовый ответ:", msg.content)
