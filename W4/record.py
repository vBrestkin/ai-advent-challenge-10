"""Записывает терминальные команды и их вывод в MP4 без звуковой дорожки."""
import argparse
from itertools import accumulate, pairwise
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import textwrap
from time import monotonic

from PIL import Image, ImageDraw, ImageFont


WEEK = Path(__file__).resolve().parent
FPS = 12
SIZE = (1280, 800)
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
SCENES = {
    16: [
        (13, "Готовый сервер MCP Time", ("16", "mcp", "trace"),
         "Я подключил готовый MCP Time и получил список инструментов. Агент попросил перевести пятнадцать тридцать из Москвы в Токио. Сервер вернул двадцать один тридцать."),
        (14, "Один запрос и две схемы", ("16", "mixed", "schemas"),
         "В первом запросе к модели я передаю два описания. Калькулятор остался локальным. Инструмент конвертации мы обнаружили через MCP. Псевдоним в имени помогает приложению выбрать маршрут."),
        (18, "Смешанный вызов", ("16", "mixed", "live"),
         "Модель сначала вызвала конвертацию, получила двадцать один тридцать и передала число двадцать один в калькулятор вместе с числом два. Поэтому итог — двадцать три тридцать."),
        (15, "Проверка маршрутизации", None,
         "Эти тесты выполняют настоящий обмен с MCP. Для одинаковых условий ответы модели подставляются. Проверка подтверждает, что обе схемы ушли в запрос, а неизвестный инструмент вернул понятную ошибку."),
    ],
    17: [
        (17, "Заказ найден", ("17", "A-104", "live"),
         "Я зарегистрировал lookup на своём MCP-сервере. Агент передал номер заказа, инструмент сделал обычный HTTP-запрос к учебному API, а модель получила статус и сумму две тысячи триста девяносто рублей."),
        (15, "Заказ отсутствует", ("17", "Z-000", "trace"),
         "Для другого номера API вернул четыреста четыре. Этот результат прошёл обратно через MCP, и ассистент сообщил об ошибке. Суммы для такого заказа в ответе нет."),
        (18, "Проверка сетевых ошибок", None,
         "Здесь я запускаю автоматические проверки. Они поднимают тот же HTTP-сервис и MCP-процесс. Помимо успеха и отсутствующего заказа проверяются недоступность API, таймаут и разрыв соединения."),
    ],
    18: [
        (25, "Три сбора и запуск сводки", ("18", "schedule", "live"),
         "Планировщик уже работает. Через заданные интервалы он запустит три сбора и затем сводку. Если предыдущая задача ещё идёт, следующая дождётся её завершения."),
        (21, "SQLite и сводка модели", ("18", "schedule", "summary"),
         "Каждый сбор записал отдельную строку в SQLite. Для сводки модель запросила все строки за тот же период. Она перечислила двенадцать, восемнадцать и пятнадцать минут. Среднее значение — пятнадцать."),
        (16, "Проверка всех трёх записей", None,
         "В BDD-тесте мы также открываем SQLite отдельно и проверяем количество строк. Это подтверждает, что сводка строится по всем самостоятельным запускам."),
    ],
    19: [
        (19, "Полная цепочка", ("19", "ok", "live"),
         "Сначала модель получила две задачи, затем передала тот же список в обработку и сохранила полученную строку. Код на каждом шаге сверял аргументы с предыдущим результатом."),
        (12, "Содержимое файла", ("19", "ok", "file"),
         "Открываю фактический файл отчёта. В нём название проекта и обе задачи. Текст совпадает с результатом обработки."),
        (15, "Пустой поиск", ("19", "empty", "trace"),
         "Для неизвестного проекта поиск вернул пустой список. Цепочка остановилась прямо здесь. Инструменты обработки и сохранения не вызывались."),
        (17, "Ошибка в середине", ("19", "error", "trace"),
         "В этом прогоне задачи нашлись, но второй инструмент вернул учебную ошибку. Агент показал, где выполнение остановилось. Файл не создан."),
        (16, "Проверка преждевременного сохранения", None,
         "Тесты дополнительно проверяют попытку сразу сохранить отчёт и передачу подменённых задач. В обоих случаях следующий вызов блокируется до исполнения."),
    ],
    20: [
        (23, "Три MCP-соединения", ("20", "ok", "trace"),
         "Полный прогон идёт через трекер, готовый сервер времени и сервер задач. У трекера и сервера задач одинаковое имя lookup. В запросе к модели их различают префиксы."),
        (12, "Готовый файл", ("20", "ok", "file"),
         "В файл попали сумма заказа, время в Токио и две задачи. Эти данные получены тремя соединениями в заданном порядке."),
        (21, "Работа без трекера", ("20", "outage", "live"),
         "Теперь трекер недоступен уже на старте. Сервер времени и сервер задач снова отработали и закрылись. Ассистент назвал время и задачи, а по заказу честно сообщил, что сумма неизвестна."),
        (17, "Проверка закрытия соединений", None,
         "Тест проверяет порядок инструментов и закрытие всех поднятых соединений. Если один сервер не запустился, его инструменты не попадают в список модели."),
    ],
}


def scene_bounds(lengths):
    return list(pairwise(accumulate(lengths, initial=0)))


def timestamp(frame, fps=FPS):
    milliseconds = round(frame * 1000 / fps)
    seconds, ms = divmod(milliseconds, 1000)
    minutes, sec = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours:02d}:{minute:02d}:{sec:02d}.{ms:03d}"


def mono_font():
    candidates = [
        Path("/System/Library/Fonts/Supplemental/Courier New.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
    ]
    return ImageFont.truetype(str(next(path for path in candidates if path.exists())), 21)


def command_for(day, source):
    if source is None:
        return [".venv/bin/python", "-m", "pytest", "-q", "-v", f"D{day - 15}"]
    return [".venv/bin/python", "-u", "view.py", *source]


def capture(command):
    start = monotonic()
    frames = [(0, "$ " + " ".join(command))]
    with subprocess.Popen(command, cwd=WEEK, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, env={**os.environ, "PYTHONUNBUFFERED": "1", "NO_COLOR": "1"}) as child:
        for line in child.stdout:
            clean = ANSI.sub("", line.rstrip("\r\n"))
            frame = max(FPS // 2, math.ceil((monotonic() - start) * FPS))
            frames.append((frame, clean))
        status = child.wait()
    frames.append((max(FPS, frames[-1][0]), f"\nКод завершения: {status}"))
    if status:
        raise RuntimeError(f"{command}: {status}\n" + "\n".join(line for _, line in frames))
    return frames


def screen(day, title, lines, font):
    canvas = Image.new("RGB", SIZE, "#111827")
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, SIZE[0], 70), fill="#202d3f")
    draw.text((42, 25), f"ДЕНЬ {day}  /  {title}", font=font, fill="#dbeafe")
    displayed = []
    for line in lines:
        color = "#86efac" if line.startswith("$") else "#e5e7eb"
        for part in line.split("\n"):
            displayed.extend((part, color) for part in (textwrap.wrap(part, width=91, replace_whitespace=False) or [""]))
    for index, (line, color) in enumerate(displayed[-23:]):
        draw.text((42, 101 + index * 27), line, font=font, fill=color)
    draw.text((42, 758), "Маяк · терминальная демонстрация", font=font, fill="#a5b4c7")
    return canvas.tobytes()


def build(day):
    destination = WEEK / f"D{day - 15}"
    clips = []
    for minimum, title, source, speech in SCENES[day]:
        cmd = command_for(day, source)
        print(f"День {day}: {title}", flush=True)
        events = capture(cmd)
        count = max(minimum * FPS, events[-1][0] + 5 * FPS)
        clips.append((count, title, events, speech, cmd))

    marks = []
    video = destination / "submission" / "screencast.mp4"
    staging = video.with_name("screencast.build.mp4")
    encoder = [shutil.which("ffmpeg") or "ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo",
               "-pixel_format", "rgb24", "-video_size", f"{SIZE[0]}x{SIZE[1]}", "-framerate", str(FPS),
               "-i", "pipe:0", "-an", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "19",
               "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(staging)]
    font = mono_font()
    with subprocess.Popen(encoder, stdin=subprocess.PIPE) as process:
        for (start, end), (count, title, events, speech, cmd) in zip(scene_bounds(c[0] for c in clips), clips):
            marks.append({"start": timestamp(start), "end": timestamp(end), "start_frame": start,
                          "end_frame_exclusive": end, "action": title, "command": " ".join(cmd),
                          "outputs": [{"at": timestamp(start + frame), "text": line}
                                      for frame, line in events if line.strip()], "narration": speech})
            index = 0
            lines = []
            pixels = None
            for frame in range(count):
                if index < len(events) and events[index][0] <= frame:
                    while index < len(events) and events[index][0] <= frame:
                        lines.append(events[index][1])
                        index += 1
                    pixels = screen(day, title, lines, font)
                process.stdin.write(pixels)
        process.stdin.close()
        if process.wait() != 0:
            raise RuntimeError("FFmpeg завершился с ошибкой.")
    staging.replace(video)
    (destination / "submission" / "timecodes.json").write_text(
        json.dumps({"fps": FPS, "scenes": marks}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (destination / "VIDEO.md").open("w", encoding="utf-8") as script:
        script.write(f"# День {day} · сценарий озвучки\n\n"
                     "В MP4 записаны команды CLI и их вывод. Команда с аргументом `live` запускает реальный повтор сценария. Остальные трассы читаются из сохранённого "
                     "прогона. BDD-тесты запускаются во время записи с подставленными ответами модели и настоящим MCP. "
                     "Видео без звуковой дорожки. Границы указаны по кадрам в `submission/timecodes.json`.\n")
        for mark in marks:
            script.write(f"\n## {mark['start']}–{mark['end']} · {mark['action']}\n\n"
                         f"**На экране** выполняется `{mark['command']}`.\n\n"
                         f"**Речь.** «{mark['narration']}»\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("days", type=int, nargs="+", choices=tuple(SCENES))
    for day in parser.parse_args().days:
        build(day)
