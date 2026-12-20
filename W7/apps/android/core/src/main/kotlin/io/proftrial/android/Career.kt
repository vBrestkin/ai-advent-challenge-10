package io.proftrial.android

import com.google.gson.JsonObject
import com.google.gson.JsonParseException
import com.google.gson.JsonParser
import java.io.IOException
import java.net.HttpURLConnection
import java.net.SocketTimeoutException
import java.net.URI
import java.net.URL

data class Order(val title: String, val summary: String)

data class Profession(
    val id: String,
    val name: String,
    val tagline: String,
    val description: String,
    val activities: List<String>,
    val interests: List<String>,
    val question: String,
    val trial: Trial,
)

data class Trial(
    val prompt: String,
    val options: List<String>,
    val correctIndex: Int,
    val explanation: String,
) {
    fun choose(index: Int): TrialFeedback? =
        options.getOrNull(index)?.let { TrialFeedback(index == correctIndex, explanation) }
}

data class TrialFeedback(val correct: Boolean, val explanation: String)
data class Catalog(val order: Order, val professions: List<Profession>)
data class Recommendation(val answer: String, val professionIds: List<String>, val mode: String)
data class CareerState(
    val catalog: Catalog? = null,
    val recommendation: Recommendation? = null,
    val error: CareerError? = null,
)

sealed interface CareerError {
    data object EmptyQuestion : CareerError
    data object QuestionTooLong : CareerError
    data object Network : CareerError
    data object Timeout : CareerError
    data object Protocol : CareerError
    data class Server(val status: Int) : CareerError
}

private class CareerApiException(val error: CareerError) : RuntimeException()

class CareerSession(private val api: CareerApi) {
    fun load(previous: CareerState): CareerState = apply(previous) {
        previous.copy(catalog = api.catalog(), error = null)
    }

    fun ask(previous: CareerState, question: String): CareerState {
        val trimmed = question.trim()
        val draft = previous.copy(recommendation = null)
        if (trimmed.isEmpty()) return draft.copy(error = CareerError.EmptyQuestion)
        if (Character.codePointCount(trimmed, 0, trimmed.length) > 400) {
            return draft.copy(error = CareerError.QuestionTooLong)
        }

        return apply(draft) { draft.copy(recommendation = api.recommend(trimmed), error = null) }
    }

    private inline fun apply(previous: CareerState, action: () -> CareerState): CareerState =
        try {
            action()
        } catch (error: CareerApiException) {
            previous.copy(error = error.error)
        } catch (_: SocketTimeoutException) {
            previous.copy(error = CareerError.Timeout)
        } catch (_: IOException) {
            previous.copy(error = CareerError.Network)
        }
}

data class HttpRequest(val method: String, val path: String, val body: String? = null)
data class HttpResponse(val status: Int, val body: String)

fun interface Transport {
    fun request(request: HttpRequest): HttpResponse
}

class CareerApi(private val transport: Transport) {
    fun catalog(): Catalog {
        val json = requestJson(HttpRequest("GET", "/api/v1/professions"))
        val order = json.obj("order")
        val professions = json.array("professions").map { item ->
            if (!item.isJsonObject) invalidJson()
            val profession = item.asJsonObject
            val trial = profession.obj("trial")
            val options = trial.strings("options")
            val correct = trial.get("correct_index")
                ?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isNumber }
                ?.asString?.toIntOrNull()
            if (correct == null || correct !in options.indices || options.size < 2) invalidJson()
            Profession(
                profession.string("id"),
                profession.string("name"),
                profession.string("tagline"),
                profession.string("description"),
                profession.strings("activities"),
                profession.strings("interests"),
                profession.string("question"),
                Trial(trial.string("prompt"), options, correct, trial.string("explanation")),
            )
        }
        return Catalog(Order(order.string("title"), order.string("summary")), professions)
    }

    fun recommend(question: String): Recommendation {
        val body = JsonObject().apply { addProperty("question", question) }.toString()
        val json = requestJson(HttpRequest("POST", "/api/v1/recommendations", body))
        val mode = json.string("mode").takeIf { it == "ai" || it == "demo" } ?: invalidJson()
        return Recommendation(json.string("answer"), json.strings("profession_ids"), mode)
    }

    private fun requestJson(request: HttpRequest): JsonObject {
        val response = transport.request(request)
        if (response.status !in 200..299) throw CareerApiException(CareerError.Server(response.status))
        val json = try {
            JsonParser.parseString(response.body)
        } catch (_: JsonParseException) {
            invalidJson()
        }
        if (!json.isJsonObject) invalidJson()
        return json.asJsonObject
    }

    private fun JsonObject.obj(name: String) =
        get(name)?.takeIf { it.isJsonObject }?.asJsonObject ?: invalidJson()

    private fun JsonObject.array(name: String) =
        get(name)?.takeIf { it.isJsonArray }?.asJsonArray ?: invalidJson()

    private fun JsonObject.string(name: String) =
        get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isString }?.asString ?: invalidJson()

    private fun JsonObject.strings(name: String) = array(name).map { element ->
        if (!element.isJsonPrimitive || !element.asJsonPrimitive.isString) invalidJson()
        element.asString
    }

    private fun invalidJson(): Nothing = throw CareerApiException(CareerError.Protocol)
}

class ApiEndpoint(origin: String, debug: Boolean) {
    private val uri = URI(origin)

    init {
        val localHosts = setOf("10.0.2.2", "127.0.0.1", "localhost")
        val allowed = uri.scheme == "https" || (debug && uri.scheme == "http" && uri.host in localHosts)
        require(allowed && uri.host != null && uri.userInfo == null &&
            uri.rawQuery == null && uri.rawFragment == null && uri.path in listOf("", "/")
        ) { "Backend must be an HTTPS origin, or a local HTTP origin in debug." }
    }

    fun url(path: String): URL =
        URI(uri.scheme, null, uri.host, uri.port, path, null, null).toURL()
}

class UrlTransport(private val endpoint: ApiEndpoint) : Transport {
    override fun request(request: HttpRequest): HttpResponse {
        val connection = endpoint.url(request.path).openConnection() as HttpURLConnection
        try {
            connection.instanceFollowRedirects = false
            connection.requestMethod = request.method
            connection.setRequestProperty("Accept", "application/json")
            connection.connectTimeout = 4_000
            connection.readTimeout = 45_000
            request.body?.let { body ->
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                val bytes = body.toByteArray(Charsets.UTF_8)
                connection.setFixedLengthStreamingMode(bytes.size)
                connection.outputStream.use { it.write(bytes) }
            }
            val status = connection.responseCode
            val body = if (status in 200..299) {
                connection.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
            } else {
                connection.errorStream?.close()
                ""
            }
            return HttpResponse(status, body)
        } finally {
            connection.disconnect()
        }
    }
}
