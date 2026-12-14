#!/bin/bash
# То же самое, но сервис виден телефону в той же сети Wi-Fi. Запускай только в домашней сети:
# страницу входа сможет открыть любой, кто подключён к этому же Wi-Fi.
cd "$(dirname "$0")" || exit 1
IP=$(ipconfig getifaddr en0 || ipconfig getifaddr en1)
echo "Открой на телефоне: http://$IP:8000"
echo "Чтобы остановить, нажмите Ctrl+C или закройте это окно."
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
