package io.proftrial.android

enum class AssistantKind { ANSWER, CLARIFICATION, CONFIRMATION, TOOL_ERROR }
enum class TraceStatus { OK, ERROR, PENDING }
enum class PlanOperation { SAVE, UPDATE }
enum class PlanStatus { WANT_TO_TRY, DONE }
enum class AssistantDecision { CONFIRM, CANCEL }

data class AssistantSource(val id: String, val title: String, val excerpt: String)
data class AssistantTrace(val tool: String, val status: TraceStatus)
data class AssistantProposal(
    val id: String,
    val operation: PlanOperation,
    val title: String,
    val professionId: String,
)
data class PlanItem(val professionId: String, val title: String, val status: PlanStatus)
data class AssistantTurn(
    val question: String?,
    val kind: AssistantKind,
    val message: String,
    val professionIds: List<String>,
    val sources: List<AssistantSource>,
    val trace: List<AssistantTrace>,
)
data class AssistantState(
    val turns: List<AssistantTurn> = emptyList(),
    val proposal: AssistantProposal? = null,
    val plan: List<PlanItem> = emptyList(),
    val error: CareerError? = null,
)

interface AssistantSessionStore {
    var sessionId: String?
}

internal data class AssistantReply(
    val sessionId: String,
    val turn: AssistantTurn,
    val proposal: AssistantProposal?,
    val plan: List<PlanItem>,
)

class CareerAssistant(private val api: CareerApi, private val store: AssistantSessionStore) {
    fun restore(previous: AssistantState): AssistantState {
        val sessionId = store.sessionId ?: return previous.copy(plan = emptyList(), error = null)
        return onCareerError(
            onError = { error ->
                if (error.isExpired()) {
                    store.sessionId = null
                    AssistantState()
                } else {
                    previous.copy(error = error)
                }
            },
        ) {
            previous.copy(plan = api.plan(sessionId), error = null)
        }
    }

    fun ask(previous: AssistantState, question: String): AssistantState {
        if (previous.proposal != null) return previous.copy(error = CareerError.DecisionRequired)
        val trimmed = question.trim()
        if (trimmed.isEmpty()) return previous.copy(error = CareerError.EmptyQuestion)
        if (Character.codePointCount(trimmed, 0, trimmed.length) > 400) {
            return previous.copy(error = CareerError.QuestionTooLong)
        }

        val sessionId = store.sessionId
        return onCareerError(
            onError = { error ->
                if (sessionId != null && error.isExpired()) {
                    store.sessionId = null
                    AssistantState(error = CareerError.ExpiredSession)
                } else {
                    previous.copy(error = error)
                }
            },
        ) {
            applyReply(previous, api.assistant(trimmed, sessionId), trimmed)
        }
    }

    fun decide(previous: AssistantState, decision: AssistantDecision): AssistantState {
        val proposal = previous.proposal ?: return previous
        val sessionId = store.sessionId ?: return AssistantState(error = CareerError.ExpiredSession)
        return onCareerError(
            onError = { error ->
                if (error.isExpired() || error == CareerError.Server(409)) {
                    val refreshed = restore(previous.copy(proposal = null))
                    refreshed.copy(error = refreshed.error ?: CareerError.ExpiredProposal)
                } else {
                    previous.copy(error = error)
                }
            },
        ) {
            applyReply(previous, api.decide(proposal.id, sessionId, decision))
        }
    }

    private fun applyReply(
        previous: AssistantState,
        response: AssistantReply,
        question: String? = null,
    ): AssistantState {
        store.sessionId = response.sessionId
        return AssistantState(
            turns = (previous.turns + response.turn.copy(question = question)).takeLast(4),
            proposal = response.proposal,
            plan = response.plan,
        )
    }

    private fun CareerError.isExpired() = this == CareerError.Server(404) || this == CareerError.Server(410)
}
