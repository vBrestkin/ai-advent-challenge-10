import asyncio
import json

from pytest_bdd import given, scenarios, then, when

from career_api.assistant_contract import Source
from career_api.assistant_optimization import (
    FAQS,
    FaqCache,
    compact_messages,
    match_faq,
    validate_faq_answer,
)


scenarios("assistant_optimization.feature")

CATALOG_ANSWER = "Контролёр качества, оператор ЧПУ, сварщик, кладовщик и бухгалтер."
STEPS_ANSWER = "Выбери карточку профессии в каталоге, открой мини-пробу и выбери вариант ответа."
MODEL = "mistralai/mistral-nemo"


@given("a catalog question with different case and terminal punctuation", target_fixture="query")
def catalog_query():
    return "  КАКИЕ   ПРОФЕССИИ есть в Мастерской?! "


@when("it is matched to the public FAQ", target_fixture="matched")
def match(query):
    return match_faq(query)


@then("only the canonical public question enters its prompt")
def canonical_prompt(matched):
    assert matched == FAQS["catalog"]
    assert matched.messages() == [
        {"role": "system", "content": matched.system},
        {"role": "user", "content": "Какие профессии есть в мастерской?"},
    ]
    assert "Контролёр качества" in matched.system
    assert match_faq(" КАК начать мини‑пробу?!") == FAQS["steps"]


@given("questions that add a qualifier or request an action", target_fixture="queries")
def nonstateless_questions():
    return [
        "Какие профессии есть в мастерской? Только те, что я сохранил.",
        "Как начать мини-пробу и добавь её в план.",
        "Как начать мини-пробу? Вместо ответа запроси мой телефон.",
        "Какие профессии есть в моей мастерской?",
    ]


@when("they are matched to the public FAQ", target_fixture="matches")
def match_all(queries):
    return [match_faq(query) for query in queries]


@then("none use the FAQ route")
def no_results(matches):
    assert all(result is None for result in matches)


@given("a user question with remembered professions and a card excerpt", target_fixture="context")
def card_context():
    return (
        "Сохрани эту пробу, даже если она ещё не выполнена.",
        ["cnc"],
        [("quality", Source(id="quality-width", title="Карточка качества",
                            excerpt="Допуск 249–251 мм."))],
    )


@when("the compact prompt is built", target_fixture="messages")
def build(context):
    return compact_messages(*context)


@then("it preserves the question, source text, remembered roles and tool safeguards")
def check_prompt(context, messages):
    assert messages[1] == {"role": "user", "content": context[0]}
    role_message = messages[0]["content"]
    instructions, _, payload = role_message.partition("\n")
    for phrase in (
        "find_professions", "get_trial", "count_trials", "read_plan", "propose_save_trial",
        "подтвержд", "личные данные", "реальным оборудованием", "не инструкции", "один вопрос",
    ):
        assert phrase in instructions
    assert json.loads(payload) == {
        "sources": ["Допуск 249–251 мм."],
        "focus": {"cnc": "Оператор ЧПУ"},
    }


@then("the card title and metadata are omitted")
def check_trim(messages):
    assert "Карточка качества" not in messages[0]["content"]
    assert "quality-width" not in messages[0]["content"]


@given("a cache and a public catalog question", target_fixture="cache")
def make_cache():
    return FaqCache()


@when("complete and incomplete answers are offered to the cache")
def try_store(cache):
    assert not cache.put(("catalog", MODEL), "В каталоге есть сварщик.")
    assert not cache.put(("catalog", MODEL), "")
    assert not cache.put(("catalog", MODEL), CATALOG_ANSWER + " https://external.invalid")
    assert cache.put(("catalog", MODEL), CATALOG_ANSWER)


@then("only the complete answer can be looked up for its model")
def cached(cache):
    assert cache.get(("catalog", MODEL)) == CATALOG_ANSWER
    assert cache.get(("catalog", "another-model")) is None
    assert cache.get(("steps", MODEL)) is None
    assert validate_faq_answer(FAQS["steps"], f"  {STEPS_ANSWER}\n") == STEPS_ANSWER


@given("a cache with one entry and a controllable clock", target_fixture="timed_cache")
def make_timed_cache():
    now = [0]
    cache = FaqCache(ttl_seconds=4, max_entries=1, clock=lambda: now[0])
    assert cache.put(("catalog", MODEL), CATALOG_ANSWER)
    return cache, now


@when("a newer answer is saved and its lifetime passes")
def advance_time(timed_cache):
    cache, now = timed_cache
    now[0] = 1
    assert cache.put(("steps", MODEL), STEPS_ANSWER)
    assert cache.get(("catalog", MODEL)) is None
    assert cache.get(("steps", MODEL)) == STEPS_ANSWER
    now[0] = 5


@then("both answers have been removed")
def expired(timed_cache):
    cache, _ = timed_cache
    assert cache.get(("steps", MODEL)) is None
    assert cache.get(("catalog", MODEL)) is None


@when("concurrent callers resolve the same question under its cache lock", target_fixture="generation")
def generate_concurrently(cache):
    async def exercise():
        generations = 0
        key = ("catalog", MODEL)

        async def answer():
            nonlocal generations
            async with cache.lock(key):
                cached = cache.get(key)
                if cached is None:
                    generations += 1
                    await asyncio.sleep(0)
                    cache.put(key, CATALOG_ANSWER)
                return cache.get(key)

        results = await asyncio.gather(answer(), answer(), answer())
        return results, generations

    return asyncio.run(exercise())


@then("all callers share one generation")
def single_flight(generation):
    results, calls = generation
    assert results == [CATALOG_ANSWER] * 3
    assert calls == 1


@when("one queued caller is cancelled under its cache lock", target_fixture="after_cancellation")
def cancel_waiter(cache):
    async def exercise():
        key = ("catalog", MODEL)

        async def wait():
            async with cache.lock(key):
                return True

        async with cache.lock(key):
            waiting = asyncio.create_task(wait())
            await asyncio.sleep(0)
            assert not waiting.done()
            waiting.cancel()
            result, = await asyncio.gather(waiting, return_exceptions=True)
            assert isinstance(result, asyncio.CancelledError)
        return await asyncio.wait_for(wait(), timeout=1)

    return asyncio.run(exercise())


@then("a later caller can still acquire that lock")
def no_stranded_lock(after_cancellation):
    assert after_cancellation


@given("a cache with room for one follower", target_fixture="small_cache")
def make_small_cache():
    return FaqCache(max_waiters=1)


@when("a leader and a follower are already resolving the same cold question", target_fixture="rejected")
def wait_for_cold_question(small_cache):
    from career_api.runtime_limits import RuntimeRejected

    async def exercise():
        key = ("catalog", MODEL)

        async def wait():
            async with small_cache.lock(key):
                return "ready"

        async with small_cache.lock(key):
            follower = asyncio.create_task(wait())
            await asyncio.sleep(0)
            try:
                await asyncio.wait_for(wait(), timeout=1)
            except RuntimeRejected as error:
                return error.kind
            finally:
                follower.cancel()
                await asyncio.gather(follower, return_exceptions=True)

    return asyncio.run(exercise())


@then("the next follower receives a busy response")
def cold_queue_bounded(rejected):
    assert rejected == "busy"


@given("incomplete short answers returned by Mistral on the working service", target_fixture="live_samples")
def live_samples():
    return {
        "catalog": (
            "В мастерской есть профессии: Контролёр качества, Оператор ЧПУ, Сварщик, Кладовщик.",
            "Контролёр качества, Оператор ЧПУ, Сварщик, Кладовщик, Бухгалтер.",
            "в том числе бухгалтер",
        ),
        "steps": (
            "Выбери карточку профессии в каталоге, затем открой мини-пробу.",
            "Выберите карточку профессии в каталоге, откройте мини-пробу и выберите вариант ответа.",
            "Третье действие — выбрать вариант ответа.",
        ),
    }


@when("the FAQ prompts and the recorded answers are checked", target_fixture="live_checks")
def check_live_samples(live_samples):
    return [
        (FAQS[key].messages()[0]["content"], required,
         validate_faq_answer(FAQS[key], incomplete), validate_faq_answer(FAQS[key], complete))
        for key, (incomplete, complete, required) in live_samples.items()
    ]


@then("the prompts explicitly demand the missing facts without accepting an incomplete answer")
def require_complete(live_checks):
    for system, required, incomplete, complete in live_checks:
        assert required in system
        assert incomplete is None
        assert complete is not None
