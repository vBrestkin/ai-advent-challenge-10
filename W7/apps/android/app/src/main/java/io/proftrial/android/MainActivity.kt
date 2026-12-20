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
    private enum class Screen { CATALOG, ADVICE, DETAIL, TRIAL }

    private data class Snapshot(
        val state: CareerState = CareerState(),
        val screen: Screen = Screen.CATALOG,
        val previous: Screen = Screen.CATALOG,
        val question: String = "",
        val profession: Profession? = null,
        val option: Int? = null,
    )

    private val executor = Executors.newSingleThreadExecutor()
    private val session = CareerSession(CareerApi(UrlTransport(ApiEndpoint(BuildConfig.BACKEND_ORIGIN, BuildConfig.DEBUG))))
    private var snapshot = Snapshot()
    private var pending = false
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
            Screen.ADVICE -> goTo(Screen.CATALOG)
            Screen.CATALOG -> super.onBackPressed()
        }
    }

    private fun logEvent(name: String) {
        val time = LocalDateTime.now().format(DateTimeFormatter.ISO_LOCAL_DATE_TIME)
        runCatching { log.appendText("$time $name\n") }
    }

    private fun loadCatalog() = runRequest("catalog", session::load)

    private fun requestAdvice() {
        val question = snapshot.question
        (getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager)
            .hideSoftInputFromWindow(currentFocus?.windowToken, 0)
        runRequest("recommendation") { state -> session.ask(state, question) }
    }

    private fun runRequest(event: String, action: (CareerState) -> CareerState) {
        if (pending) return
        val previous = snapshot.state.copy(error = null)
        snapshot = snapshot.copy(state = previous)
        pending = true
        logEvent("${event}_requested")
        render()
        executor.submit {
            val updated = action(previous)
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                pending = false
                snapshot = snapshot.copy(state = updated)
                val outcome = when (val error = updated.error) {
                    null -> "success"
                    is CareerError.Server -> "server_${error.status}"
                    else -> error.javaClass.simpleName
                }
                logEvent("${event}_$outcome")
                render()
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

    private fun render() {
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
            Screen.ADVICE -> advicePage(column)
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
        page.addView(action("Подобрать по интересам") { goTo(Screen.ADVICE) })
        showStatus(page, "Загружаем заказ и каталог…", "Повторить загрузку", ::loadCatalog)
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

    private fun advicePage(page: LinearLayout) {
        page.addView(action("← К профессиям", appearance = "secondary") { goTo(Screen.CATALOG) })
        page.addView(stack(12).apply {
            frame(white, 24, 19, line)
            addView(label("Подбор по интересам", 28, ink, true))
            addView(label("Что тебе нравится делать? Опиши интересы своими словами.", 16, muted))
            addView(EditText(this@MainActivity).apply {
                frame(canvasColor, 12, 12, line)
                textSize = 16f
                setTextColor(ink)
                setHintTextColor(muted)
                hint = "Например, люблю чертить и считать"
                inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES or
                    InputType.TYPE_TEXT_FLAG_MULTI_LINE
                minLines = 3
                maxLines = 6
                setText(snapshot.question)
                isEnabled = !pending
                addTextChangedListener(object : TextWatcher {
                    override fun beforeTextChanged(text: CharSequence?, start: Int, count: Int, after: Int) {}
                    override fun onTextChanged(text: CharSequence?, start: Int, before: Int, count: Int) {
                        snapshot = snapshot.copy(question = text?.toString().orEmpty())
                    }
                    override fun afterTextChanged(text: Editable?) {}
                })
            })
            addView(action("Подобрать профессию") { requestAdvice() }.apply { isEnabled = !pending })
        })
        showStatus(page, "Подбираем профессию…", "Повторить запрос", ::requestAdvice)
        snapshot.state.recommendation?.let { recommendation ->
            page.addView(stack(10).apply {
                frame(moss, 21, 17)
                val mode = if (recommendation.mode == "demo") "Совет · Демо-режим" else "Совет · ИИ"
                addView(label(mode, 17, ink, true))
                addView(label(recommendation.answer, 16, ink))
                val byId = snapshot.state.catalog?.professions.orEmpty().associateBy(Profession::id)
                recommendation.professionIds.mapNotNull(byId::get).distinct().forEach { profession ->
                    addView(action(profession.name) { open(profession) })
                }
            })
        }
    }

    private fun detailPage(page: LinearLayout) {
        val profession = requireNotNull(snapshot.profession)
        val back = if (snapshot.previous == Screen.ADVICE) "← К подбору" else "← К профессиям"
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

    private fun showStatus(page: LinearLayout, working: String, retry: String, onRetry: () -> Unit) {
        if (pending) {
            page.addView(label(working, 16, muted).apply {
                accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            })
            return
        }
        val error = snapshot.state.error ?: return
        page.addView(stack(8).apply {
            frame(rose, 20, 16)
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            val message = when (error) {
                CareerError.EmptyQuestion -> "Напиши, что тебе интересно."
                CareerError.QuestionTooLong -> "Сократи вопрос до 400 символов."
                CareerError.Network -> "Сервер недоступен. Проверь подключение и попробуй ещё раз."
                CareerError.Timeout -> "Сервер долго отвечает. Попробуй ещё раз."
                CareerError.Protocol -> "Сервер прислал ответ в неожиданном формате."
                is CareerError.Server -> "Сервер вернул ошибку ${error.status}."
            }
            addView(label(message, 16, roseInk, true))
            if (error != CareerError.EmptyQuestion && error != CareerError.QuestionTooLong) {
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
