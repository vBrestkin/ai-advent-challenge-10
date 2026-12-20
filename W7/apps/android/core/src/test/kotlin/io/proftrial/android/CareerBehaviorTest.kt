package io.proftrial.android

import java.io.IOException
import java.net.SocketTimeoutException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CareerBehaviorTest {
    private var nextResponse = HttpResponse(200, CATALOG)
    private var failure: IOException? = null
    private val requests = mutableListOf<HttpRequest>()
    private val session = CareerSession(CareerApi { request ->
        requests += request
        failure?.let { throw it }
        nextResponse
    })

    @Test
    fun `given catalog is available when student opens it then order and profession are shown`() {
        val state = session.load(CareerState())

        assertEquals("/api/v1/professions", requests.single().path)
        assertEquals("GET", requests.single().method)
        assertEquals("24 подставки для растений", state.catalog?.order?.title)
        assertEquals("Оператор ЧПУ", state.catalog?.professions?.single()?.name)
        assertNull(state.error)
    }

    @Test
    fun `given interests when student asks advice then trimmed question and demo recommendation are used`() {
        val loaded = session.load(CareerState())
        requests.clear()
        nextResponse = HttpResponse(
            200,
            """{"answer":"Попробуй ЧПУ.","profession_ids":["cnc"],"mode":"demo"}""",
        )

        val advised = session.ask(loaded, "  Люблю геометрию  ")

        val sent = requests.single()
        assertEquals("/api/v1/recommendations", sent.path)
        assertEquals("POST", sent.method)
        assertEquals("""{"question":"Люблю геометрию"}""", sent.body)
        assertEquals(Recommendation("Попробуй ЧПУ.", listOf("cnc"), "demo"), advised.recommendation)
        assertEquals("Оператор ЧПУ", advised.catalog?.professions?.single()?.name)
    }

    @Test
    fun `given a mini trial when student picks two different options then explanation accompanies both results`() {
        val trial = session.load(CareerState()).catalog!!.professions.single().trial

        assertEquals(TrialFeedback(false, "Сверь размер с чертежом."), trial.choose(0))
        assertEquals(TrialFeedback(true, "Сверь размер с чертежом."), trial.choose(1))
        assertNull(trial.choose(2))
    }

    @Test
    fun `given no question when student submits then a validation error appears without a request`() {
        val state = session.ask(CareerState(), "  ")

        assertTrue(requests.isEmpty())
        assertEquals(CareerError.EmptyQuestion, state.error)
    }

    @Test
    fun `given 400 Unicode characters when student submits then question is sent`() {
        val question = "🌱".repeat(400)
        nextResponse = HttpResponse(200, """{"answer":"Совет","profession_ids":[],"mode":"demo"}""")

        val state = session.ask(CareerState(), question)

        assertNull(state.error)
        assertEquals(1, requests.size)
    }

    @Test
    fun `given more than 400 characters when student submits then validation stays local`() {
        val state = session.ask(CareerState(), "я".repeat(401))

        assertEquals(CareerError.QuestionTooLong, state.error)
        assertTrue(requests.isEmpty())
    }

    @Test
    fun `given unavailable network when opening catalog then show failure and allow retry`() {
        failure = IOException("connection reset")
        val disconnected = session.load(CareerState())

        assertEquals(CareerError.Network, disconnected.error)
        assertNull(disconnected.catalog)

        failure = null
        val recovered = session.load(disconnected)
        assertNotNull(recovered.catalog)
        assertNull(recovered.error)
    }

    @Test
    fun `given recommendation timeout when submitting then keep existing catalog and report timeout`() {
        val loaded = session.load(CareerState())
        failure = SocketTimeoutException()

        val timedOut = session.ask(loaded, "Люблю физику")

        assertEquals(CareerError.Timeout, timedOut.error)
        assertEquals(loaded.catalog, timedOut.catalog)
        assertNull(timedOut.recommendation)
    }

    @Test
    fun `given broken JSON when opening catalog then show protocol error`() {
        nextResponse = HttpResponse(200, "{")

        val state = session.load(CareerState())
        assertEquals(CareerError.Protocol, state.error)
        assertNull(state.catalog)
    }

    @Test
    fun `given HTTP error when loading then show status and keep existing catalog`() {
        val loaded = session.load(CareerState())
        nextResponse = HttpResponse(503, "unavailable")

        val state = session.load(loaded)
        assertEquals(CareerError.Server(503), state.error)
        assertEquals(loaded.catalog, state.catalog)
    }

    @Test
    fun `given demo and ai modes when each is returned then they remain distinct`() {
        nextResponse = HttpResponse(200, """{"answer":"Совет","profession_ids":[],"mode":"ai"}""")
        val state = session.ask(CareerState(), "Люблю числа")

        assertEquals("ai", state.recommendation?.mode)
        assertFalse(state.recommendation?.mode == "demo")
    }

    @Test
    fun `given deployment settings when URLs are resolved then cleartext is local and debug only`() {
        assertEquals(
            "http://10.0.2.2:8000/api/v1/professions",
            ApiEndpoint("http://10.0.2.2:8000", debug = true).url("/api/v1/professions").toString(),
        )
        assertTrue(runCatching { ApiEndpoint("http://10.0.2.2:8000", debug = false) }.isFailure)
        assertTrue(runCatching { ApiEndpoint("http://example.com", debug = true) }.isFailure)
        assertTrue(runCatching { ApiEndpoint("https://user:secret@example.com", debug = false) }.isFailure)
        assertEquals(
            "https://example.com/api/v1/professions",
            ApiEndpoint("https://example.com/", debug = false).url("/api/v1/professions").toString(),
        )
    }

    private companion object {
        const val CATALOG = """
        {
          "order": {"title":"24 подставки для растений","summary":"Сделаем учебный заказ."},
          "professions": [
            {
              "id":"cnc","name":"Оператор ЧПУ","tagline":"Точная обработка",
              "description":"Читает чертежи и работает на станке.",
              "activities":["Проверяет размеры"],"interests":["Геометрия"],
              "question":"Любишь геометрию?",
              "trial": {
                "prompt":"Что проверить перед запуском?",
                "options":["Цвет стен","Размер по чертежу"],
                "correct_index":1,
                "explanation":"Сверь размер с чертежом."
              }
            }
          ]
        }
        """
    }
}
