from argparse import ArgumentParser
from datetime import datetime, timezone
import logging
from logging.handlers import RotatingFileHandler
import sqlite3
import sys
from time import sleep

from .agent import ask
from .clients import SCOPES, Mailer, MetricsClient, ObserverError, PolzaClient
from .config import Settings
from .reports import summarize
from .worker import Worker


def init_logging(state_dir):
    state_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H-%M-%S")
    handlers = [
        logging.StreamHandler(),
        RotatingFileHandler(state_dir / f"observer_{stamp}.log", maxBytes=1024 * 1024,
                            backupCount=2, encoding="utf-8"),
    ]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)


def run_worker(args, settings, metrics):
    init_logging(settings.state_dir)
    if settings.mail is None:
        if args.action == "poll":
            print("SMTP пока не настроен. Сводка для предварительного просмотра.")
            print(summarize(metrics.summary(settings.error_window_minutes, args.scope)))
            return
        logging.info("observer.mail_disabled")

    worker = Worker(settings, metrics.summary, Mailer(settings.mail).send) if settings.mail else None
    if args.action == "poll":
        worker.poll(scope=args.scope)
        return
    while True:
        if worker:
            try:
                worker.poll()
            except (sqlite3.Error, OSError, KeyError, ValueError, TypeError):
                logging.error("observer.poll_failed")
        sleep(settings.poll_seconds)


def main():
    parser = ArgumentParser(prog="career_observer")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("run", help="Фоновая почта по расписанию и по порогам")
    poll = commands.add_parser("poll", help="Один цикл проверки и отправки уведомлений")
    poll.add_argument("--scope", choices=SCOPES, default="production")
    summary = commands.add_parser("summary", help="Сводка по API без модели и отправки писем")
    summary.add_argument("--minutes", type=int, default=60)
    summary.add_argument("--scope", choices=SCOPES, default="production")
    question = commands.add_parser("ask", help="Вопрос наблюдателю с доступом к API мониторинга")
    question.add_argument("question")
    args = parser.parse_args()

    try:
        settings = Settings.from_env()
        metrics = MetricsClient(settings.monitoring_url)
        if args.action == "summary":
            print(summarize(metrics.summary(args.minutes, args.scope)))
        elif args.action == "ask":
            print(ask(args.question, model=PolzaClient(settings).complete, get_metrics=metrics.summary))
        else:
            run_worker(args, settings, metrics)
    except (ValueError, ObserverError) as error:
        print(error, file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error, KeyError, TypeError):
        print("Наблюдатель не смог обработать запрос.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
