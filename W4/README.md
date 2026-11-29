# Неделя 4 · MCP в проекте «Маяк»

CLI продолжает агент дня 6 и добавляет обнаружение инструментов, собственные MCP-серверы, планировщик, композицию и работу с несколькими соединениями. Все демонстрации используют только учебные данные.

| День | Задание | Отчёт | Видео и озвучка |
|---|---|---|---|
| 16 | Подключение MCP | [Отчёт](D1/submission/report.md) | [MP4](D1/submission/screencast.mp4) · [Сценарий](D1/VIDEO.md) |
| 17 | Первый инструмент MCP | [Отчёт](D2/submission/report.md) | [MP4](D2/submission/screencast.mp4) · [Сценарий](D2/VIDEO.md) |
| 18 | Планировщик и фоновые задачи | [Отчёт](D3/submission/report.md) | [MP4](D3/submission/screencast.mp4) · [Сценарий](D3/VIDEO.md) |
| 19 | Композиция MCP-инструментов | [Отчёт](D4/submission/report.md) | [MP4](D4/submission/screencast.mp4) · [Сценарий](D4/VIDEO.md) |
| 20 | Оркестрация MCP | [Отчёт](D5/submission/report.md) | [MP4](D5/submission/screencast.mp4) · [Сценарий](D5/VIDEO.md) |

[План и уточнения из переписки](PLAN.md) · [Итоги недели](SUMMARY.md)

## Тесты

Из корня репозитория, с Python 3.12:

```bash
python3.12 -m venv W4/.venv
W4/.venv/bin/python -m pip install -r W4/requirements.txt
cd W4
.venv/bin/python -m pytest -q
```

В тестах ответы модели подставляются, а MCP-процессы, HTTP API и SQLite работают локально. Тесты не требуют ключа и не обращаются к платному API. Для мок-сервиса нужен доступ к loopback.

## Реальные прогоны

Укажите `POLZA_API_KEY` в окружении, `W4/.env` или `W1/D1/.env`. Каждый запуск требует новый каталог вывода. Команды выполняются из корня репозитория.

```bash
W4/run 16 mcp      --out W4/.lab/my-16-mcp
W4/run 16 mixed    --out W4/.lab/my-16-mixed
W4/run 17 A-104    --out W4/.lab/my-17
W4/run 18 schedule --out W4/.lab/my-18 --interval 4
W4/run 19 ok       --out W4/.lab/my-19
W4/run 20 outage   --out W4/.lab/my-20
```

Приложение печатает вывод в CLI, сохраняет JSON и журнал `.log` с датой и секундами. Журнал содержит тело запроса и ответ без заголовка авторизации. Бюджет хранится в `W4/.lab/budget.sqlite3`. Перед каждой отправкой приложение проверяет общий лимит и резервирует верхнюю оценку по окну модели и проверенным ценам маршрута. При ответе с ценой резерв заменяется фактическим списанием. При неизвестном списании резерв сохраняется. Сетевые POST-запросы автоматически не повторяются.

## Скринкасты

MP4 содержат живые запуски CLI, показ сохранённых трасс и BDD-проверки. Звук будет добавлен отдельно. `submission/timecodes.json` содержит границы сцен по кадрам и отметки вывода команд. Для повторной записи нужен FFmpeg с libx264 и доступ к Polza.ai.

```bash
cd W4
.venv/bin/python record.py 16 17 18 19 20
```

Источники: [официальный MCP SDK](https://github.com/modelcontextprotocol/python-sdk/tree/v1.x) · [официальный сервер MCP Time](https://github.com/modelcontextprotocol/servers/tree/main/src/time) · [каталог Polza.ai](https://polza.ai/models).
