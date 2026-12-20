package io.proftrial.android

import android.app.Activity
import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.content.res.ColorStateList
import android.os.Bundle
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.io.File
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.util.concurrent.Executors
import kotlin.math.roundToInt

class MainActivity : Activity() {
    private enum class Screen { CATALOG, ROUTE, DETAIL, TRIAL }

    private data class Snapshot(
        val state: CareerState = CareerState(),
        val route: AssistantState = AssistantState(),
        val screen: Screen = Screen.CATALOG,
        val previous: Screen = Screen.CATALOG,
        val question: String = "",
        val profession: Profession? = null,
        val option: Int? = null,
    )

    private val executor = Executors.newSingleThreadExecutor()
    private val api = CareerApi(UrlTransport(ApiEndpoint(BuildConfig.BACKEND_ORIGIN, BuildConfig.DEBUG)))
    private val session = CareerSession(api)
    private val assistant by lazy { CareerAssistant(api, routeSessionStore()) }
    private var snapshot = Snapshot()
    private var pending: Screen? = null
    private lateinit var scroll: ScrollView
    private lateinit var log: File

    private val canvasColor = Color.rgb(245, 243, 236)
    private val white = Color.rgb(255, 254, 250)
    private val ink = Color.rgb(33, 57, 47)
    private val green = Color.rgb(51, 97, 75)
    private val muted = Color.rgb(72, 91, 79)
    private val moss = Color.rgb(226, 236, 225)
    private val sand = Color.rgb(245, 227, 198)
    private val sandInk = Color.rgb(87, 51, 27)
    private val rose = Color.rgb(248, 229, 222)
    private val roseInk = Color.rgb(113, 40, 34)
    private val line = Color.rgb(213, 222, 211)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        snapshot = lastNonConfigurationInstance as? Snapshot ?: Snapshot()
        val start = LocalDateTime.now().format(DateTimeFormatter.ofPattern("yyyy-MM-dd_HH-mm-ss"))
        log = File(filesDir, "android_${start}.log")
        render()
        if (snapshot.state.catalog == null) loadCatalog()
        else if (snapshot.screen == Screen.ROUTE) restoreRoute()
    }

    @Suppress("DEPRECATION")
    override fun onRetainNonConfigurationInstance(): Any = snapshot

    override fun onDestroy() {
        executor.shutdownNow()
        super.onDestroy()
    }

    @Deprecated("Uses Activity navigation for this three-screen local prototype.")
    override fun onBackPressed() {
        when (snapshot.screen) {
            Screen.TRIAL -> goTo(Screen.DETAIL)
            Screen.DETAIL -> goTo(snapshot.previous)
            Screen.ROUTE -> goTo(Screen.CATALOG)
            Screen.CATALOG -> super.onBackPressed()
        }
    }

    private fun logEvent(name: String) {
        val time = LocalDateTime.now().format(DateTimeFormatter.ISO_LOCAL_DATE_TIME)
        runCatching { log.appendText("$time $name\n") }
    }

    private fun routeSessionStore(): AssistantSessionStore {
        val preferences = getSharedPreferences("career_route", Context.MODE_PRIVATE)
        val key = BuildConfig.BACKEND_ORIGIN
        return object : AssistantSessionStore {
            override var sessionId: String?
                get() = preferences.getString(key, null)
                set(value) {
                    preferences.edit().putString(key, value).apply()
                }
        }
    }

    private fun loadCatalog() = runRequest("catalog", Screen.CATALOG) { current ->
        current.copy(state = session.load(current.state))
    }

    private fun openRoute() {
        goTo(Screen.ROUTE)
        restoreRoute()
    }

    private fun restoreRoute() = runRequest("route_plan", Screen.ROUTE) { current ->
        current.copy(route = assistant.restore(current.route))
    }

    private fun askAssistant() {
        (getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager)
            .hideSoftInputFromWindow(currentFocus?.windowToken, 0)
        runRequest("route_question", Screen.ROUTE) { current ->
            val updated = assistant.ask(current.route, current.question)
            current.copy(route = updated, question = if (updated.error == null) "" else current.question)
        }
    }

    private fun decide(decision: AssistantDecision) =
        runRequest("route_${decision.name.lowercase()}", Screen.ROUTE) { current ->
            current.copy(route = assistant.decide(current.route, decision))
        }

    private fun runRequest(event: String, scope: Screen, action: (Snapshot) -> Snapshot) {
        if (pending != null) return
        if (scope == Screen.CATALOG) {
            snapshot = snapshot.copy(state = snapshot.state.copy(error = null))
        } else {
            snapshot = snapshot.copy(route = snapshot.route.copy(error = null))
        }
        val previous = snapshot
        pending = scope
        logEvent("${event}_requested")
        render()
        executor.submit {
            val updated = action(previous)
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                pending = null
                snapshot = snapshot.copy(state = updated.state, route = updated.route, question = updated.question)
                val error = if (scope == Screen.CATALOG) updated.state.error else updated.route.error
                val outcome = when {
                    error is CareerError.Server -> "server_${error.status}"
                    error != null -> error.javaClass.simpleName
                    event == "route_question" || event == "route_confirm" || event == "route_cancel" ->
                        updated.route.turns.lastOrNull()?.kind?.name?.lowercase() ?: "success"
                    else -> "success"
                }
                logEvent("${event}_$outcome")
                render(focusRouteResult = event == "route_question")
                if (scope == Screen.CATALOG && snapshot.screen == Screen.ROUTE) restoreRoute()
            }
        }
    }

    private fun goTo(screen: Screen) {
        snapshot = snapshot.copy(screen = screen)
        render()
    }

    private fun open(profession: Profession) {
        snapshot = snapshot.copy(
            screen = Screen.DETAIL,
            previous = snapshot.screen,
            profession = profession,
            option = null,
        )
        logEvent("profession_opened")
        render()
    }

    private fun render(focusRouteResult: Boolean = false) {
        scroll = ScrollView(this).apply {
            setBackgroundColor(canvasColor)
            isFillViewport = true
            clipToPadding = false
            isVerticalScrollBarEnabled = true
        }
        val column = stack(14).apply { setPadding(dp(18), dp(16), dp(18), dp(26)) }
        scroll.addView(column)
        setContentView(scroll)

        when (snapshot.screen) {
            Screen.CATALOG -> catalogPage(column)
            Screen.ROUTE -> routePage(column, focusRouteResult)
            Screen.DETAIL -> detailPage(column)
            Screen.TRIAL -> trialPage(column)
        }
    }

    private fun catalogPage(page: LinearLayout) {
        page.addView(stack(10).apply {
            frame(ink, 26, 22)
            addView(label("Попробуй профессию", 33, Color.WHITE, true))
            addView(label("Выбери роль и реши учебную задачу.", 16, Color.rgb(227, 241, 228)))
        })

        val catalog = snapshot.state.catalog
        if (catalog != null) {
            page.addView(stack(6).apply {
                frame(sand, 22, 17)
                addView(label("Учебный заказ", 14, sandInk, true))
                addView(label(catalog.order.title, 23, ink, true))
                addView(label(catalog.order.summary, 15, sandInk))
            })
        }
        page.addView(action("Мой маршрут", onClick = ::openRoute))
        showStatus(page, pending == Screen.CATALOG, snapshot.state.error,
            "Загружаем заказ и каталог…", "Повторить загрузку", ::loadCatalog)
        if (catalog == null) return

        page.addView(label("Профессии", 24, ink, true))
        catalog.professions.forEach { profession ->
            page.addView(stack(8).apply {
                frame(white, 20, 17, line)
                addView(label(profession.name, 20, ink, true))
                addView(label(profession.tagline, 15, muted))
                addView(action("Открыть профессию", appearance = "secondary") { open(profession) }.apply {
                    contentDescription = "Открыть профессию: ${profession.name}"
                })
            })
        }
    }

    private fun routePage(page: LinearLayout, focusResult: Boolean) {
        val state = snapshot.route
        val busy = pending != null
        page.addView(action("← К профессиям", appearance = "secondary") { goTo(Screen.CATALOG) })
        page.addView(stack(8).apply {
            frame(ink, 24, 19)
            addView(label("Мой маршрут", 30, Color.WHITE, true))
            addView(label("Спроси про профессию или добавь мини-пробу в план.", 16, Color.rgb(227, 241, 228)))
        })
        page.addView(routePlan(state.plan))
        page.addView(routeForm(state.proposal != null, busy))
        showStatus(page, pending == Screen.ROUTE, state.error, "Обращаемся к помощнику…")
        if (state.error != null) {
            page.addView(action("Проверить сохранённый план", appearance = "secondary", onClick = ::restoreRoute))
        }

        state.turns.dropLast(1).forEach { turn -> page.addView(routeTurn(turn, showDetails = false)) }
        state.turns.lastOrNull()?.let { latest ->
            val result = routeTurn(latest, showDetails = true)
            page.addView(result)
            state.proposal?.let { page.addView(proposalCard(it, busy)) }
            if (latest.sources.isNotEmpty()) page.addView(sourceCard(latest.sources))
            if (latest.trace.isNotEmpty()) page.addView(traceCard(latest.trace))
            if (focusResult && state.error == null) {
                scroll.post { scroll.scrollTo(0, (result.top - dp(14)).coerceAtLeast(0)) }
            }
        }
    }

    private fun routePlan(plan: List<PlanItem>): LinearLayout = stack(10).apply {
        frame(sand, 22, 17)
        addView(label("Сохранённый план", 20, sandInk, true))
        if (plan.isEmpty()) {
            addView(label("Пока пусто", 16, sandInk))
        }
        val byId = snapshot.state.catalog?.professions.orEmpty().associateBy(Profession::id)
        plan.forEach { item ->
            val title = byId[item.professionId]?.name ?: item.title
            val status = if (item.status == PlanStatus.DONE) "Пройдено" else "Хочу попробовать"
            addView(label("$title · $status", 16, sandInk))
        }
    }

    private fun routeForm(needsDecision: Boolean, busy: Boolean): LinearLayout = stack(12).apply {
        frame(white, 24, 19, line)
        val afterClarification = snapshot.route.turns.lastOrNull()?.kind == AssistantKind.CLARIFICATION
        addView(label(if (afterClarification) "Уточни свой ответ" else "Вопрос помощнику", 22, ink, true))
        addView(EditText(this@MainActivity).apply {
            frame(canvasColor, 12, 12, line)
            textSize = 16f
            setTextColor(ink)
            setHintTextColor(muted)
            hint = if (afterClarification) "Расскажи подробнее" else "Например, хочу проверить размеры подставки"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES or
                InputType.TYPE_TEXT_FLAG_MULTI_LINE
            minLines = 2
            maxLines = 5
            setText(snapshot.question)
            isEnabled = !busy && !needsDecision
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(text: CharSequence?, start: Int, count: Int, after: Int) {}
                override fun onTextChanged(text: CharSequence?, start: Int, before: Int, count: Int) {
                    snapshot = snapshot.copy(question = text?.toString().orEmpty())
                }
                override fun afterTextChanged(text: Editable?) {}
            })
        })
        addView(action("Отправить вопрос", onClick = ::askAssistant).apply { isEnabled = !busy && !needsDecision })
        if (needsDecision) {
            addView(label("Сначала подтверди или отмени предложение.", 15, muted))
        }
    }

    private fun routeTurn(turn: AssistantTurn, showDetails: Boolean): LinearLayout = stack(8).apply {
        frame(if (turn.kind == AssistantKind.TOOL_ERROR) rose else moss, 21, 17)
        turn.question?.let { question -> addView(label("Ты: $question", 15, muted)) }
        val heading = when (turn.kind) {
            AssistantKind.ANSWER -> "Помощник"
            AssistantKind.CLARIFICATION -> "Помощник уточняет"
            AssistantKind.CONFIRMATION -> "Предложение помощника"
            AssistantKind.TOOL_ERROR -> "Ошибка инструмента"
        }
        addView(label(heading, 18, ink, true))
        addView(label(turn.message, 16, ink))
        if (showDetails) {
            val byId = snapshot.state.catalog?.professions.orEmpty().associateBy(Profession::id)
            turn.professionIds.mapNotNull(byId::get).distinct().forEach { profession ->
                addView(action(profession.name) { open(profession) })
            }
        }
    }

    private fun proposalCard(proposal: AssistantProposal, busy: Boolean): LinearLayout = stack(8).apply {
        frame(sand, 20, 16)
        addView(label("Нужно подтверждение", 20, sandInk, true))
        addView(label(proposal.title, 16, sandInk))
        val confirmLabel = if (proposal.operation == PlanOperation.SAVE) "Сохранить маршрут" else "Обновить маршрут"
        addView(action(confirmLabel) { decide(AssistantDecision.CONFIRM) }.apply { isEnabled = !busy })
        addView(action("Отменить", appearance = "secondary") { decide(AssistantDecision.CANCEL) }.apply {
            isEnabled = !busy
        })
    }

    private fun sourceCard(sources: List<AssistantSource>): LinearLayout = stack(8).apply {
        frame(white, 20, 17, line)
        addView(label("Источники", 19, ink, true))
        sources.forEach { source ->
            addView(label(source.title, 16, ink, true))
            addView(label(source.excerpt, 15, muted))
        }
    }

    private fun traceCard(trace: List<AssistantTrace>): LinearLayout = stack(7).apply {
        frame(white, 20, 17, line)
        addView(label("Что сделал помощник", 19, ink, true))
        trace.forEach { entry ->
            val status = when (entry.status) {
                TraceStatus.OK -> "выполнено"
                TraceStatus.ERROR -> "ошибка"
                TraceStatus.PENDING -> "ждёт решения"
            }
            addView(label("${entry.tool} · $status", 15, muted))
        }
    }

    private fun detailPage(page: LinearLayout) {
        val profession = requireNotNull(snapshot.profession)
        val back = if (snapshot.previous == Screen.ROUTE) "← К маршруту" else "← К профессиям"
        page.addView(action(back, appearance = "secondary") { goTo(snapshot.previous) })
        page.addView(stack(10).apply {
            frame(ink, 24, 19)
            addView(label(profession.name, 29, Color.WHITE, true))
            addView(label(profession.tagline, 16, Color.rgb(227, 241, 228)))
        })
        page.addView(stack(9).apply {
            frame(white, 20, 17, line)
            addView(label("Чем занимается", 19, ink, true))
            addView(label(profession.description, 16, muted))
            profession.activities.forEach { addView(label("• $it", 16, ink)) }
        })
        page.addView(stack(9).apply {
            frame(sand, 20, 17)
            addView(label("Что может пригодиться", 19, sandInk, true))
            addView(label(profession.interests.joinToString(" · "), 16, sandInk))
            addView(label(profession.question, 16, sandInk))
        })
        page.addView(action("Открыть мини-пробу") {
            logEvent("trial_opened")
            goTo(Screen.TRIAL)
        })
    }

    private fun trialPage(page: LinearLayout) {
        val profession = requireNotNull(snapshot.profession)
        val trial = profession.trial
        page.addView(action("← К профессии", appearance = "secondary") { goTo(Screen.DETAIL) })
        page.addView(stack(11).apply {
            frame(ink, 24, 19)
            addView(label("Мини-проба", 28, Color.WHITE, true))
            addView(label(profession.name, 17, Color.rgb(227, 241, 228)))
        })
        page.addView(stack(10).apply {
            frame(white, 20, 17, line)
            addView(label(trial.prompt, 20, ink, true))
            trial.options.forEachIndexed { index, option ->
                val selected = snapshot.option == index
                addView(action(option, appearance = if (selected) "primary" else "secondary") {
                    snapshot = snapshot.copy(option = index)
                    logEvent("trial_answered")
                    render()
                }.apply { isSelected = selected })
            }
        })
        snapshot.option?.let(trial::choose)?.let { feedback ->
            page.addView(stack(6).apply {
                accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
                val color = if (feedback.correct) ink else roseInk
                frame(if (feedback.correct) moss else rose, 20, 17)
                addView(label(if (feedback.correct) "Верно" else "Попробуй ещё раз", 20, color, true))
                addView(label(feedback.explanation, 16, color))
            })
        }
    }

    private fun showStatus(
        page: LinearLayout,
        isWorking: Boolean,
        error: CareerError?,
        working: String,
        retry: String? = null,
        onRetry: (() -> Unit)? = null,
    ) {
        if (isWorking) {
            page.addView(label(working, 16, muted).apply {
                accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            })
            return
        }
        error ?: return
        page.addView(stack(8).apply {
            frame(rose, 20, 16)
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            val message = when (error) {
                CareerError.EmptyQuestion -> "Напиши, что тебе интересно."
                CareerError.QuestionTooLong -> "Сократи вопрос до 400 символов."
                CareerError.DecisionRequired -> "Сначала подтверди или отмени предложение."
                CareerError.ExpiredSession -> "Сессия завершилась. Отправь вопрос ещё раз, чтобы начать новый маршрут."
                CareerError.ExpiredProposal -> "Предложение уже закрыто или устарело. Проверь сохранённый план."
                CareerError.Network -> "Сервер недоступен. Проверь подключение и попробуй ещё раз."
                CareerError.Timeout -> "Сервер долго отвечает. Попробуй ещё раз."
                CareerError.Protocol -> "Сервер прислал ответ в неожиданном формате."
                is CareerError.Server -> "Сервер вернул ошибку ${error.status}."
            }
            addView(label(message, 16, roseInk, true))
            if (retry != null && onRetry != null) {
                addView(action(retry, appearance = "secondary", onClick = onRetry))
            }
        })
    }

    private fun stack(gap: Int): LinearLayout = object : LinearLayout(this) {
        override fun addView(child: View?, index: Int, params: android.view.ViewGroup.LayoutParams?) {
            val layout = (params as? LayoutParams)
                ?: LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
            if (childCount > 0) layout.topMargin = dp(gap)
            super.addView(child, index, layout)
        }
    }.apply {
        orientation = LinearLayout.VERTICAL
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        )
    }

    private fun label(content: String, size: Int, color: Int, bold: Boolean = false) = TextView(this).apply {
        text = content
        textSize = size.toFloat()
        setTextColor(color)
        setLineSpacing(dp(2).toFloat(), 1f)
        if (bold) typeface = Typeface.create("sans-serif", Typeface.BOLD)
    }

    private fun action(text: String, appearance: String = "primary", onClick: () -> Unit) = Button(this).apply {
        val primary = appearance == "primary"
        isAllCaps = false
        this.text = text
        textSize = 16f
        setTextColor(if (primary) Color.WHITE else ink)
        setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL))
        gravity = Gravity.CENTER
        minHeight = dp(48)
        minimumHeight = dp(48)
        minWidth = 0
        minimumWidth = 0
        elevation = 0f
        stateListAnimator = null
        setPadding(dp(14), dp(11), dp(14), dp(11))
        background = RippleDrawable(
            ColorStateList.valueOf(Color.rgb(128, 159, 137)),
            shape(if (primary) green else moss, 14),
            null,
        )
        setOnClickListener { onClick() }
    }

    private fun View.frame(fill: Int, radius: Int, inset: Int, stroke: Int? = null) {
        background = shape(fill, radius, stroke)
        setPadding(dp(inset), dp(inset), dp(inset), dp(inset))
    }

    private fun shape(fill: Int, radius: Int, stroke: Int? = null) = GradientDrawable().apply {
        setColor(fill)
        cornerRadius = dp(radius).toFloat()
        if (stroke != null) setStroke(dp(1), stroke)
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density).roundToInt()
}
