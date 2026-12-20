from datetime import datetime, timezone
import json
import smtplib
from unittest.mock import Mock

import pytest
from pytest_bdd import given, scenarios, then, when

from career_observer.agent import ask
from career_observer.clients import Mailer, ObserverError
from career_observer.config import MailSettings, Settings
from career_observer.worker import Worker


scenarios("observer.feature")
NOW = datetime(2026, 12, 21, 6, 15, tzinfo=timezone.utc)


def sample(minutes=60, scope="production", errors=3, cost=2.45):
    return {
        "minutes": minutes, "scope": scope,
        "window_start": "2026-12-21T06:10:00+00:00", "window_end": "2026-12-21T06:15:00+00:00",
        "requests": {"count": 4, "errors": errors, "error_rate": errors / 4, "p95_ms": 1200},
        "model": {
            "calls": 7, "errors": 0, "retries": 0, "prompt_tokens": 1200,
            "completion_tokens": 400, "cost_rub": cost, "billed_cost_rub": cost,
            "estimated_cost_rub": 0, "unpriced_calls": 0,
        },
        "tools": [{"name": "get_trial", "calls": 4, "errors": errors, "pending": 0, "p95_ms": 4}],
        "expensive": [], "slow": [], "timeline": [],
    }


def tool_response(call_id="metrics-1", minutes=5, scope="canary"):
    return {
        "choices": [{"finish_reason": "tool_calls", "message": {
            "role": "assistant", "content": None,
            "tool_calls": [{"id": call_id, "type": "function", "function": {
                "name": "get_metrics", "arguments": json.dumps({"minutes": minutes, "scope": scope}),
            }}],
        }}],
    }


def final_response(text):
    return {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": text}}]}


@given("a canary incident and a model that requests metrics", target_fixture="incident")
def model_incident():
    return Mock(return_value=sample(5, "canary")), Mock(side_effect=[
        tool_response(), final_response("Три ошибки открытия пробы, модель ответила без ошибок."),
    ])


@given("the model can call monitoring but fails while composing the answer", target_fixture="incident")
def model_times_out():
    return Mock(return_value=sample(5, "canary")), Mock(side_effect=[
        tool_response(), ObserverError("Причина: локальный тест сетевого таймаута."),
    ])


@when("an operator asks about the canary incident", target_fixture="answer")
def operator_asks(incident):
    metrics, model = incident
    return ask("Что произошло на canary за пять минут?", model=model, get_metrics=metrics)


@then("the answer is based on the matching monitoring result")
def verify_answer(incident, answer):
    metrics, model = incident
    metrics.assert_called_once_with(5, "canary")
    tool_result = model.call_args.args[0][-1]
    assert tool_result["role"] == "tool" and tool_result["tool_call_id"] == "metrics-1"
    assert json.loads(tool_result["content"])["tools"][0]["errors"] == 3
    assert "Три ошибки" in answer


@then("the observer reports the interruption and shows the actual measurements")
def check_fallback(incident, answer):
    incident[0].assert_called_once_with(5, "canary")
    assert "Модель не завершила ответ" in answer
    assert "Окружение canary, период 5 мин." in answer
    assert "Запросы: 4, ошибки: 3 (75.0%)" in answer
    assert "Причина: локальный тест сетевого таймаута" not in answer


@pytest.fixture
def settings(tmp_path):
    return Settings.from_env({
        "OBSERVER_STATE_DIR": str(tmp_path),
        "OBSERVER_BUDGET_RUB": "2",
        "OBSERVER_ERROR_MIN_REQUESTS": "3",
        "OBSERVER_ERROR_RATE": "0.5",
    })


@pytest.fixture
def poller(settings):
    metrics = Mock(side_effect=sample)
    send = Mock()
    return Worker(settings, metrics, send), metrics, send


@given("an error burst and a crossed budget at reporting time", target_fixture="deliveries")
def first_poll(poller):
    worker, _, send = poller
    worker.poll(NOW)
    return send


@when("the worker polls again after restart")
def new_worker(settings, poller):
    _, metrics, send = poller
    Worker(settings, metrics, send).poll(NOW)


@then("exactly one digest, one error alert and one budget alert were delivered")
def each_delivered_once(deliveries):
    ids = [call.args[0].key for call in deliveries.call_args_list]
    assert sorted(key.split("/")[0] for key in ids) == ["budget", "error", "report"]
    assert all("/production/" in key for key in ids)


@given("a report is due and email temporarily rejects delivery")
def temporarily_rejected(poller):
    worker, _, send = poller
    send.side_effect = smtplib.SMTPServerDisconnected("sensitive user detail")
    worker.poll(NOW)
    assert send.call_count == 3
    send.reset_mock(side_effect=True)


@when("the next poll succeeds")
def next_poll(poller):
    worker, _, _ = poller
    worker.poll(NOW)
    worker.poll(NOW)


@then("the worker delivered each due notification exactly once")
def delivery_recovered(poller):
    each_delivered_once(poller[2])


@given("an incident was reported and the error rate returned to normal")
def reported_once(poller):
    worker, metrics, _ = poller
    worker.poll(NOW)
    metrics.side_effect = lambda minutes, scope: sample(minutes, scope, errors=0)
    worker.poll(NOW)


@when("the error rate breaches the threshold again")
def incident_recurs(poller):
    worker, metrics, _ = poller
    metrics.side_effect = sample
    worker.poll(NOW)


@then("another error alert is sent for the new incident")
def reports_rearmed(poller):
    alerts = [call.args[0].key for call in poller[2].call_args_list if call.args[0].key.startswith("error/")]
    assert len(alerts) == 2 and len(set(alerts)) == 2


def test_canary_polls_are_separate_from_production_and_daily_schedule(poller):
    worker, _, send = poller
    worker.poll(NOW.replace(hour=5, minute=59), scope="canary")
    worker.poll(NOW.replace(minute=0), scope="canary")
    worker.poll(NOW.replace(minute=0))
    assert [call.args[0].key.split("/")[:2] for call in send.call_args_list] == [
        ["error", "canary"], ["budget", "canary"], ["report", "canary"],
        ["error", "production"], ["budget", "production"], ["report", "production"],
    ]


def test_unavailable_monitoring_preserves_incident_and_does_not_send_false_report(poller):
    worker, metrics, send = poller
    worker.poll(NOW)
    metrics.side_effect = ObserverError("sensitive provider detail")
    worker.poll(NOW)
    metrics.side_effect = sample
    worker.poll(NOW)
    assert send.call_count == 3


def test_partially_priced_calls_are_visible_in_alert_and_digest(poller):
    worker, metrics, send = poller

    def partial(minutes, scope):
        snapshot = sample(minutes, scope, errors=0, cost=2.29)
        snapshot["model"].update(billed_cost_rub=1.29, estimated_cost_rub=1, unpriced_calls=2)
        return snapshot

    metrics.side_effect = partial
    worker.poll(NOW)
    notices = [call.args[0] for call in send.call_args_list]
    assert [notice.key.split("/")[0] for notice in notices] == ["budget", "report"]
    assert all("Биллинг Polza 1.29 ₽, оценка по тарифу 1 ₽" in notice.body for notice in notices)
    assert all("Обращений без цены — 2." in notice.body for notice in notices)


def test_unobserved_model_answer_is_rejected():
    metrics = Mock()
    with pytest.raises(ObserverError, match="метрик"):
        ask("Что происходит?", model=Mock(return_value=final_response("Выдуманный ответ")), get_metrics=metrics)
    metrics.assert_not_called()


@pytest.mark.parametrize("reply", [{}, {"choices": [{"finish_reason": "length", "message": {
    "role": "assistant", "content": "Обрезанная догадка модели",
}}]}])
def test_malformed_or_truncated_post_evidence_answer_uses_actual_metrics(reply):
    model = Mock(side_effect=[tool_response(), reply])
    metrics = Mock(return_value=sample(5, "canary"))
    answer = ask("Что происходит?", model=model, get_metrics=metrics)
    assert "Модель не завершила ответ" in answer and "Известная стоимость 2.45 ₽" in answer
    assert "Обрезанная догадка модели" not in answer


def test_failed_first_completion_does_not_claim_to_have_read_monitoring():
    metrics = Mock()
    model = Mock(side_effect=ObserverError("Модель наблюдателя недоступна."))
    with pytest.raises(ObserverError, match="наблюдателя недоступна"):
        ask("Что происходит?", model=model, get_metrics=metrics)
    metrics.assert_not_called()


def test_model_gets_compact_evidence_without_mutating_monitoring_snapshot():
    rows = [{
        "request_id": f"request-{number}", "occurred_at": "2026-12-21T06:14:00+00:00",
        "status": "tool_error", "duration_ms": 1200, "cost_rub": 0.05,
        "tools": [{"name": "get_trial", "status": "error", "duration_ms": 4},
                  {"name": "get_trial", "status": "error", "duration_ms": 2}],
        "model_attempts": [{"status": "ok", "unneeded_detail": "metadata" * 90}],
    } for number in range(8)]
    snapshot = sample(5, "canary")
    snapshot.update(timeline=rows, expensive=rows, slow=rows)
    model = Mock(side_effect=[tool_response(), final_response("Ошибка в инструменте.")])
    ask("Что происходит?", model=model, get_metrics=Mock(return_value=snapshot))
    raw = model.call_args.args[0][-1]["content"]
    evidence = json.loads(raw)
    assert len(raw.encode()) < 4000 and "unneeded_detail" not in raw
    assert evidence["requests"]["errors"] == 3
    assert len(evidence["slow"]) == len(evidence["expensive"]) == 3
    assert len(evidence["timeline"]) <= 5
    assert evidence["timeline"][0]["tools"] == [{"name": "get_trial", "status": "error", "count": 2}]
    assert len(snapshot["timeline"]) == 8


@pytest.mark.parametrize("minutes, scope", [(0, "production"), (10081, "production"), (5, "external"), (True, "production")])
def test_invalid_model_tool_parameters_are_rejected(minutes, scope):
    metrics = Mock()
    with pytest.raises(ObserverError, match="параметры"):
        ask("Что происходит?", model=Mock(return_value=tool_response(minutes=minutes, scope=scope)), get_metrics=metrics)
    metrics.assert_not_called()


def test_default_worker_without_smtp_starts_after_read_only_settings():
    settings = Settings.from_env({})
    assert settings.mail is None and settings.report_hour == 9


def test_partial_smtp_configuration_is_invalid():
    with pytest.raises(ValueError, match="SMTP"):
        Settings.from_env({"SMTP_HOST": "mail.example.com"})


def test_plain_smtp_refuses_credentials():
    with pytest.raises(ValueError, match="TLS"):
        Settings.from_env({
            "SMTP_HOST": "mail.example.com", "SMTP_FROM": "service@example.com",
            "SMTP_TO": "operator@example.com", "SMTP_MODE": "plain",
            "SMTP_USER": "service", "SMTP_PASSWORD": "test-password",
        })


def test_smtp_starttls_and_login_precede_delivery(monkeypatch):
    calls = Mock()
    calls.send_message.return_value = {}
    connection = Mock()
    connection.__enter__ = Mock(return_value=calls)
    connection.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(smtplib, "SMTP", Mock(return_value=connection))

    config = MailSettings("mail.example.com", 587, "starttls", "service@example.com",
                          "operator@example.com", "service", "test-password")
    Mailer(config).send(Mock(key="report/production/2026-12-21", subject="Сводка", body="Три запроса"))

    methods = [call[0] for call in calls.method_calls]
    assert methods == ["ehlo", "starttls", "ehlo", "login", "send_message"]
    message = calls.send_message.call_args.args[0]
    assert str(message["To"]) == "operator@example.com"
    assert "Три запроса" in message.get_content()
