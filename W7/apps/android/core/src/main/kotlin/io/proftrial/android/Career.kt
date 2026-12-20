package io.proftrial.android

import com.google.gson.JsonElement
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
data class CareerState(
    val catalog: Catalog? = null,
    val error: CareerError? = null,
)

sealed interface CareerError {
    data object EmptyQuestion : CareerError
    data object QuestionTooLong : CareerError
    data object DecisionRequired : CareerError
    data object ExpiredSession : CareerError
    data object ExpiredProposal : CareerError
    data object Network : CareerError
    data object Timeout : CareerError
    data object Protocol : CareerError
    data class Server(val status: Int) : CareerError
}

internal class CareerApiException(val error: CareerError) : RuntimeException()

class CareerSession(private val api: CareerApi) {
    fun load(previous: CareerState): CareerState = onCareerError(
        onError = { previous.copy(error = it) },
    ) {
        previous.copy(catalog = api.catalog(), error = null)
    }
}

internal inline fun <T> onCareerError(onError: (CareerError) -> T, action: () -> T): T =
    try {
        action()
    } catch (error: CareerApiException) {
        onError(error.error)
    } catch (_: SocketTimeoutException) {
        onError(CareerError.Timeout)
    } catch (_: IOException) {
        onError(CareerError.Network)
    }

data class HttpRequest(
    val method: String,
    val path: String,
    val body: String? = null,
    val headers: Map<String, String> = emptyMap(),
)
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

    internal fun assistant(question: String, sessionId: String?): AssistantReply {
        val body = JsonObject().apply {
            addProperty("question", question)
            if (sessionId != null) addProperty("session_id", sessionId)
        }
        return requestJson(HttpRequest("POST", "/api/v1/assistant", body.toString())).assistantReply()
    }

    internal fun decide(actionId: String, sessionId: String, decision: AssistantDecision): AssistantReply {
        val body = JsonObject().apply {
            addProperty("session_id", sessionId)
            addProperty("decision", decision.name.lowercase())
        }
        return requestJson(HttpRequest("POST", "/api/v1/assistant/actions/$actionId", body.toString()))
            .assistantReply()
    }

    internal fun plan(sessionId: String): List<PlanItem> = requestJson(
        HttpRequest("GET", "/api/v1/assistant/plan", headers = mapOf("X-Career-Session" to sessionId)),
    ).planItems()

    private fun JsonObject.assistantReply(): AssistantReply {
        val sessionId = string("session_id")
        if (sessionId.isBlank() || sessionId.any { it.isISOControl() }) invalidJson()
        val kind = enumField<AssistantKind>("kind")
        val proposal = get("proposal")?.takeUnless(JsonElement::isJsonNull)?.let { value ->
            val item = value.asObject()
            val actionId = item.string("id")
            if (!actionId.matches(Regex("[a-zA-Z0-9_-]{1,200}"))) invalidJson()
            AssistantProposal(
                actionId,
                item.enumField("operation"),
                item.string("title"),
                item.string("profession_id"),
            )
        }
        if (kind == AssistantKind.CONFIRMATION && proposal == null) invalidJson()
        return AssistantReply(
            sessionId,
            AssistantTurn(
                null,
                kind,
                string("message"),
                strings("profession_ids"),
                array("sources").map { value ->
                    val item = value.asObject()
                    AssistantSource(item.string("id"), item.string("title"), item.string("excerpt"))
                },
                array("trace").map { value ->
                    val item = value.asObject()
                    AssistantTrace(item.string("tool"), item.enumField("status"))
                },
            ),
            proposal,
            planItems(),
        )
    }

    private fun JsonObject.planItems(): List<PlanItem> = array("plan").map { value ->
        val item = value.asObject()
        PlanItem(item.string("profession_id"), item.string("title"), item.enumField("status"))
    }

    private inline fun <reified T : Enum<T>> JsonObject.enumField(name: String): T {
        val value = string(name)
        return enumValues<T>().firstOrNull { it.name.lowercase() == value } ?: invalidJson()
    }

    private fun JsonElement.asObject(): JsonObject = if (isJsonObject) asJsonObject else invalidJson()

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
            request.headers.forEach { (name, value) -> connection.setRequestProperty(name, value) }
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
