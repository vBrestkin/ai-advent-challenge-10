def money(value):
    if value is None:
        return "неизвестно"
    return f"{value:.6f}".rstrip("0").rstrip(".") + " ₽"


def cost_details(model):
    return (
        f"Известная стоимость {money(model['cost_rub'])}. "
        f"Биллинг Polza {money(model['billed_cost_rub'])}, оценка по тарифу {money(model['estimated_cost_rub'])}. "
        f"Обращений без цены — {model['unpriced_calls']}."
    )


def summarize(metrics):
    requests = metrics["requests"]
    model = metrics["model"]
    p95 = requests["p95_ms"]
    p95_text = f"{p95} мс" if p95 is not None else "нет измерений"
    lines = [
        f"Окружение {metrics['scope']}, период {metrics['minutes']} мин.",
        f"Окно UTC {metrics['window_start']} — {metrics['window_end']}.",
        f"Запросы: {requests['count']}, ошибки: {requests['errors']} ({requests['error_rate']:.1%}), p95: {p95_text}.",
        f"Обращения к модели: {model['calls']}, ошибки: {model['errors']}, повторы: {model['retries']}.",
        f"Токены: {model['prompt_tokens']} вход, {model['completion_tokens']} выход.",
        cost_details(model),
    ]
    if metrics["tools"]:
        lines.append("Инструменты за период")
        for item in metrics["tools"]:
            lines.append(f"- {item['name']}: вызовы {item['calls']}, ошибки {item['errors']}.")
    lines.extend(top_rows(metrics["slow"], "Самые медленные запросы"))
    lines.extend(top_rows(metrics["expensive"], "Самые дорогие запросы"))
    return "\n".join(lines)


def top_rows(rows, title):
    if not rows:
        return []
    return [title, *[
        f"- {item['request_id']}: {item['duration_ms']} мс, {money(item['cost_rub'])}."
        for item in rows[:3]
    ]]
