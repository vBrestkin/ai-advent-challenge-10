# День 28 · локальный RAG с проверкой цитат

Ассистент отвечает на вопросы о вымышленном ботаническом архиве «Маяк». Он ищет фрагменты в структурном индексе дня 21 с локальными эмбеддингами и генерирует ответы через Ollama. Формат и доказательство проверяются по правилам дня 24. Облачная модель используется в отдельном сравнительном прогоне.

## Цель

Проверить, как локальное окно контекста и строгий формат влияют на правильность, число повторных запросов и защиту от выдуманных ответов. Эксперимент использует одну выдачу поиска, десять вопросов с эталонами и пять ловушек.

## Установка и тесты

В каталоге `W6/D3`:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e ../../W5/D1 -e ../../W5/D2 -e ../../W5/D3 -e ../../W5/D4 -e '.[test]'
python -m pytest -q
```

## Реальные прогоны

Подготовьте локальный Ollama с моделями `qwen3-embedding:0.6b` и `qwen3.5:4b-q4_K_M`. Если Ollama слушает другой локальный порт, задайте `OLLAMA_HOST`.

```bash
agent28 ask 'Какая вкладка впервые появилась в версии 2.7.14?'
```

Все варианты контрольного эксперимента воспроизводят одну выдачу, сохранённую командой `prepare`.

```bash
agent28 prepare --output .lab/retrieval.json
agent28 benchmark --snapshot .lab/retrieval.json --variant local-plain --output .lab/local-plain.json
agent28 benchmark --snapshot .lab/retrieval.json --variant local-full --output .lab/local-full.json
agent28 benchmark --snapshot .lab/retrieval.json --variant local-window --output .lab/local-window.json
agent28 benchmark --snapshot .lab/retrieval.json --variant local-extract --output .lab/local-extract.json
agent28 show --directory .lab
```

Для облачной контрольной серии дополнительно задайте `POLZA_API_KEY` или настройте ключ в `W5/.env`. По умолчанию используется `mistralai/mistral-small-2603`, маршрут `mistral/zdr`. Для другого маршрута укажите `--cloud-model` и `--cloud-provider`. Общий бюджет экспериментов недели задаёт `RAG_RUNTIME_DIR`.

```bash
agent28 benchmark --snapshot .lab/retrieval.json --variant cloud-full --output .lab/cloud-full.json
```

Команда сохраняет ответ и измерения после каждого вопроса. С теми же входами и настройками прогон можно продолжить из того же файла. Консольные сообщения также пишутся в датированные `.log` в `.lab/logs`. Путь можно изменить через `RAG28_LOG_DIR`. Ответы и сравнение лежат в `submission`. Технический отчёт — `submission/report.md`.
