package io.proftrial.android

import java.io.IOException
import java.net.SocketTimeoutException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AssistantBehaviorTest {
    private val requests = mutableListOf<HttpRequest>()
    private val responses = ArrayDeque<() -> HttpResponse>()
    private val store = object : AssistantSessionStore {
        override var sessionId: String? = null
    }
    private val session = CareerAssistant(CareerApi { request ->
        requests += request
        responses.removeFirst()()
    }, store)

    @Test
    fun `given an initial question when answer arrives then actual sources and trace are preserved`() {
        reply(kind = "answer", source = SOURCE, trace = """[{"tool":"find_professions","status":"ok"}]""")

        val state = session.ask(AssistantState(), "  Как сверять размеры?  ")

        assertEquals(HttpRequest("POST", "/api/v1/assistant", """{"question":"Как сверять размеры?"}"""), requests.single())
        assertEquals("opaque-one", store.sessionId)
        val turn = state.turns.single()
        assertEquals("Как сверять размеры?", turn.question)
        assertEquals("Ответ помощника", turn.message)
        assertEquals(AssistantKind.ANSWER, turn.kind)
        assertEquals(listOf("quality"), turn.professionIds)
        assertEquals(listOf(AssistantSource("k1", "Проверка размеров", "Сверь допуск.")), turn.sources)
        assertEquals(listOf(AssistantTrace("find_professions", TraceStatus.OK)), turn.trace)
        assertNull(state.error)
    }

    @Test
    fun `given a clarification when sending a follow-up then the same session and history are used`() {
        reply(kind = "clarification", message = "Тебе интереснее собирать детали или проверять размеры?")
        val clarified = session.ask(AssistantState(), "Мне нравится работать руками")
        reply()

        val answered = session.ask(clarified, "Проверять размеры по чертежу")

        assertEquals(
            """{"question":"Проверять размеры по чертежу","session_id":"opaque-one"}""",
            requests.last().body,
        )
        assertEquals(listOf(AssistantKind.CLARIFICATION, AssistantKind.ANSWER), answered.turns.map { it.kind })
        assertEquals("Тебе интереснее собирать детали или проверять размеры?", answered.turns.first().message)
    }

    @Test
    fun `given a server proposal when user has not decided then plan remains unchanged`() {
        reply(kind = "confirmation", proposal = SAVE, trace = """[{"tool":"propose_save_trial","status":"pending"}]""")

        val pending = session.ask(AssistantState(), "Добавь контролёра качества в мой маршрут")

        assertEquals(AssistantProposal("action-1", PlanOperation.SAVE, "Контролёр качества", "quality"), pending.proposal)
        assertTrue(pending.plan.isEmpty())
        assertEquals(TraceStatus.PENDING, pending.turns.last().trace.single().status)
        assertEquals(1, requests.size)
    }

    @Test
    fun `given a save proposal when user confirms then the server plan replaces the old plan`() {
        val pending = saveProposal()
        reply(plan = PLAN)

        val confirmed = session.decide(pending, AssistantDecision.CONFIRM)

        assertEquals(
            HttpRequest("POST", "/api/v1/assistant/actions/action-1", """{"session_id":"opaque-one","decision":"confirm"}"""),
            requests.last(),
        )
        assertEquals(listOf(PlanItem("quality", "Контролёр качества", PlanStatus.WANT_TO_TRY)), confirmed.plan)
        assertNull(confirmed.proposal)
        assertTrue(confirmed.turns.last().trace.isEmpty())
    }

    @Test
    fun `given an update proposal when user cancels then the old plan is returned`() {
        reply(kind = "confirmation", proposal = SAVE.replace("\"save\"", "\"update\""), plan = PLAN)
        val update = session.ask(AssistantState(), "Отметь профессию пройденной")
        reply(plan = PLAN)

        val cancelled = session.decide(update, AssistantDecision.CANCEL)

        assertEquals(PlanOperation.UPDATE, update.proposal?.operation)
        assertEquals("""{"session_id":"opaque-one","decision":"cancel"}""", requests.last().body)
        assertEquals(update.plan, cancelled.plan)
        assertNull(cancelled.proposal)
    }

    @Test
    fun `given no proposal when a decision is attempted then no request is sent`() {
        val before = AssistantState()
        assertEquals(before, session.decide(before, AssistantDecision.CONFIRM))
        assertTrue(requests.isEmpty())
    }

    @Test
    fun `given persisted anonymous id when app reopens then request plan with session header`() {
        store.sessionId = "old-token"
        enqueue(HttpResponse(200, """{"plan":$PLAN}"""))

        val restored = session.restore(AssistantState())

        assertEquals(
            HttpRequest("GET", "/api/v1/assistant/plan", headers = mapOf("X-Career-Session" to "old-token")),
            requests.single(),
        )
        assertEquals(PlanStatus.WANT_TO_TRY, restored.plan.single().status)
        assertTrue(restored.turns.isEmpty())
        assertEquals("old-token", store.sessionId)
    }

    @Test
    fun `given unknown saved session when restoring then reset token and discard stale plan`() {
        store.sessionId = "old-token"
        enqueue(HttpResponse(404, "{}"))
        val initial = AssistantState(plan = listOf(PlanItem("quality", "Контролёр качества", PlanStatus.DONE)))

        val restored = session.restore(initial)

        assertNull(store.sessionId)
        assertTrue(restored.plan.isEmpty())
        assertNull(restored.error)
        assertEquals(1, requests.size)
    }

    @Test
    fun `given expired conversation when student resubmits then retry without its token`() {
        store.sessionId = "old-token"
        enqueue(HttpResponse(404, "{}"))
        val expired = session.ask(AssistantState(), "Помоги выбрать направление")
        assertEquals(CareerError.ExpiredSession, expired.error)
        assertNull(store.sessionId)
        assertEquals(1, requests.size)
        reply(id = "fresh-token")

        val state = session.ask(expired, "Помоги выбрать направление")

        assertEquals(
            listOf(
                """{"question":"Помоги выбрать направление","session_id":"old-token"}""",
                """{"question":"Помоги выбрать направление"}""",
            ),
            requests.map { it.body },
        )
        assertEquals("fresh-token", store.sessionId)
        assertEquals(1, state.turns.size)
    }

    @Test
    fun `given lost connection during confirm when request fails then do not replay or change plan`() {
        val pending = saveProposal()
        responses += { throw IOException("connection reset") }

        val failed = session.decide(pending, AssistantDecision.CONFIRM)

        assertEquals(CareerError.Network, failed.error)
        assertEquals(pending.plan, failed.plan)
        assertEquals(pending.proposal, failed.proposal)
        assertEquals(2, requests.size)
    }

    @Test
    fun `given expired proposal when a decision is rejected then reload plan without replay`() {
        val pending = saveProposal()
        enqueue(HttpResponse(409, "{}"))
        enqueue(HttpResponse(200, """{"plan":$PLAN}"""))

        val refreshed = session.decide(pending, AssistantDecision.CONFIRM)

        assertNull(refreshed.proposal)
        assertEquals(CareerError.ExpiredProposal, refreshed.error)
        assertEquals(PlanStatus.WANT_TO_TRY, refreshed.plan.single().status)
        assertEquals(listOf("POST", "POST", "GET"), requests.map { it.method })
        assertEquals("opaque-one", store.sessionId)
    }

    @Test
    fun `given real tool failure when server replies then show the failed tool and keep session`() {
        reply(kind = "tool_error", trace = """[{"tool":"find_professions","status":"error"}]""")

        val state = session.ask(AssistantState(), "Какие бывают допуски?")

        assertEquals(AssistantKind.TOOL_ERROR, state.turns.single().kind)
        assertEquals(TraceStatus.ERROR, state.turns.single().trace.single().status)
        assertNull(state.error)
        assertEquals("opaque-one", store.sessionId)
    }

    @Test
    fun `given a timeout when asking then keep the route and return a timeout error`() {
        responses += { throw SocketTimeoutException() }
        val prior = AssistantState(plan = listOf(PlanItem("quality", "Контролёр качества", PlanStatus.DONE)))

        val timedOut = session.ask(prior, "Нужна подсказка")

        assertEquals(CareerError.Timeout, timedOut.error)
        assertEquals(prior.plan, timedOut.plan)
        assertTrue(timedOut.turns.isEmpty())
    }

    @Test
    fun `given malformed response when asking then do not save its session`() {
        enqueue(HttpResponse(200, """{"session_id":"unexpected","trace":[{"tool":"look","status":"fake"}]}"""))

        val state = session.ask(AssistantState(), "Нужна подсказка")

        assertEquals(CareerError.Protocol, state.error)
        assertNull(store.sessionId)
    }

    @Test
    fun `given empty and overlength questions when submitting then validate them without any request`() {
        assertEquals(CareerError.EmptyQuestion, session.ask(AssistantState(), " ").error)
        assertEquals(CareerError.QuestionTooLong, session.ask(AssistantState(), "я".repeat(401)).error)
        assertTrue(requests.isEmpty())
    }

    @Test
    fun `given 400 Unicode code points when submitting then send the question`() {
        reply()
        assertNull(session.ask(AssistantState(), "🌱".repeat(400)).error)
        assertFalse(requests.isEmpty())
    }

    private fun saveProposal(): AssistantState {
        reply(kind = "confirmation", proposal = SAVE)
        return session.ask(AssistantState(), "Сохрани профессию")
    }

    private fun reply(
        id: String = "opaque-one",
        kind: String = "answer",
        message: String = "Ответ помощника",
        source: String = "[]",
        trace: String = "[]",
        proposal: String = "null",
        plan: String = "[]",
    ) {
        enqueue(HttpResponse(200, """
            {"session_id":"$id","kind":"$kind","message":"$message","profession_ids":["quality"],
             "sources":$source,"trace":$trace,"proposal":$proposal,"plan":$plan}
        """.trimIndent()))
    }

    private fun enqueue(response: HttpResponse) {
        responses += { response }
    }

    private companion object {
        const val SOURCE = """[{"id":"k1","title":"Проверка размеров","excerpt":"Сверь допуск."}]"""
        const val SAVE = """{"id":"action-1","operation":"save","title":"Контролёр качества","profession_id":"quality"}"""
        const val PLAN = """[{"profession_id":"quality","title":"Контролёр качества","status":"want_to_try"}]"""
    }
}
