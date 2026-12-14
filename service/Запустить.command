#!/bin/bash
# Двойной щелчок по этому файлу запускает сервис и открывает его в браузере.
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/uvicorn ]; then
  echo "Первый запуск: ставлю библиотеки, это займёт минуту..."
  python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt || exit 1
fi
[ -f .env ] || cp .env.example .env

# Берём первый свободный номер: если 8000 занят прошлым запуском, откроемся на 8001
PORT=8000
while lsof -nP -iTCP:$PORT -sTCP:LISTEN >/dev/null 2>&1; do PORT=$((PORT + 1)); done

# Браузер открываем только тогда, когда сервис уже отвечает
(until curl -s -o /dev/null "http://127.0.0.1:$PORT"; do sleep 0.5; done; open "http://127.0.0.1:$PORT") &
echo "Сервис работает: http://127.0.0.1:$PORT"
echo "Чтобы остановить, закройте это окно."
.venv/bin/uvicorn app.main:app --port $PORT
