package io.proftrial.android

import android.app.Activity
import android.app.Instrumentation
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Rect
import android.os.Bundle
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.ScrollView
import android.widget.TextView
import java.io.File

/** Checks the Android screen and its real HTTP client against the local API. */
class CareerSmoke : Instrumentation() {
    private var scenario = "route"

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        scenario = arguments?.getString("scenario") ?: "route"
        start()
    }

    override fun onStart() {
        val outcome = runCatching {
            val activity = launch()
            when (scenario) {
                "offline" -> checkUnavailableBackend(activity)
                "restore" -> checkRestoredPlan(activity)
                else -> checkCareerFlow(activity)
            }
        }
        val message = outcome.fold({ "\nПроверка Android завершена.\n$it\n" }, { "\n${it.stackTraceToString()}\n" })
        finish(
            if (outcome.isSuccess) Activity.RESULT_OK else Activity.RESULT_CANCELED,
            Bundle().apply { putString(Instrumentation.REPORT_KEY_STREAMRESULT, message) },
        )
    }

    private fun launch(): Activity = startActivitySync(
        Intent(Intent.ACTION_MAIN)
            .setClassName(targetContext.packageName, MainActivity::class.java.name)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
    )

    private fun checkCareerFlow(activity: Activity): String {
        await(activity, "Заказ для учебной оранжереи")
        await(activity, "Бухгалтер")
        capture("day32_android_catalog")

        click(activity, "Мой маршрут")
        await(activity, "Пока пусто")
        ask(activity, "Что выбрать?")
        await(activity, "Помощник уточняет")
        capture("day32_android_clarification")

        ask(activity, "Хочу проверить ширину подставки. Найди профессию и открой её экранную пробу.")
        await(activity, "find_professions · выполнено")
        await(activity, "get_trial · выполнено")
        await(activity, "Источники")
        await(activity, "Помощник уточняет")
        capture("day32_android_sources", activity, "Источники")
        capture("day32_android_trace", activity, "Что сделал помощник")

        click(activity, "Контролёр качества")
        await(activity, "Чем занимается")
        click(activity, "Открыть мини-пробу")
        click(activity, "Подставку А")
        await(activity, "Попробуй ещё раз")
        click(activity, "Подставку Б")
        await(activity, "Верно")
        await(activity, "У подставки Б ширина 252 мм.")
        click(activity, "← К профессии")
        click(activity, "← К маршруту")

        ask(activity, "Хочу проверить ширину подставки. Найди пробу и предложи сохранить её в мой план.")
        await(activity, "Нужно подтверждение")
        await(activity, "propose_save_trial · ждёт решения")
        await(activity, "Пока пусто")
        capture("day32_android_proposal", activity, "Нужно подтверждение")
        click(activity, "Сохранить маршрут")
        await(activity, "План обновлён.")
        await(activity, "Контролёр качества · Хочу попробовать")
        capture("day32_android_plan", activity, "Сохранённый план")

        ask(activity, "Отметь пробу контролёра качества выполненной.")
        await(activity, "propose_update_trial · ждёт решения")
        click(activity, "Отменить")
        await(activity, "Предложение отменено.")
        await(activity, "Контролёр качества · Хочу попробовать")
        capture("day32_android_cancel", activity, "Предложение отменено.")

        main { activity.finish() }
        waitForIdleSync()
        checkRestoredPlan(launch())
        return "Уточнение, источники и два реальных инструмента. Мини-проба, сохранение, отмена обновления и восстановление плана."
    }

    private fun ask(activity: Activity, question: String) {
        awaitEnabled(activity, "Отправить вопрос")
        main {
            val input = views(activity.window.decorView).filterIsInstance<EditText>().first()
            input.setText(question)
        }
        click(activity, "Отправить вопрос")
    }

    private fun checkRestoredPlan(activity: Activity): String {
        await(activity, "Заказ для учебной оранжереи")
        click(activity, "Мой маршрут")
        await(activity, "Контролёр качества · Хочу попробовать")
        capture("day32_android_restored", activity, "Сохранённый план")
        return "После нового запуска загружен сохранённый план с анонимной сессией."
    }

    private fun awaitEnabled(activity: Activity, label: String) {
        val deadline = SystemClock.elapsedRealtime() + 50_000
        while (SystemClock.elapsedRealtime() < deadline) {
            val enabled = main {
                views(activity.window.decorView).filterIsInstance<Button>().any {
                    it.text.toString() == label && it.isEnabled
                }
            }
            if (enabled) return
            SystemClock.sleep(200)
        }
        error("Кнопка не стала доступна: $label")
    }

    private fun checkUnavailableBackend(activity: Activity): String {
        await(activity, "Сервер недоступен.")
        await(activity, "Повторить загрузку")
        capture("android_network")
        return "При недоступности сети клиент показал ошибку и кнопку повторной загрузки."
    }

    private fun click(activity: Activity, target: String) {
        main {
            val button = views(activity.window.decorView).filterIsInstance<Button>().firstOrNull {
                it.text.toString() == target || it.contentDescription?.toString() == target
            } ?: error("Кнопка не найдена: $target")
            check(button.performClick()) { "Кнопка недоступна: $target" }
        }
    }

    private fun await(activity: Activity, vararg labels: String): String {
        val deadline = SystemClock.elapsedRealtime() + 50_000
        while (SystemClock.elapsedRealtime() < deadline) {
            val match = main {
                views(activity.window.decorView).filterIsInstance<TextView>()
                    .map { it.text.toString() }
                    .firstOrNull { content -> labels.any(content::startsWith) }
            }
            if (match != null) return match
            SystemClock.sleep(200)
        }
        error("Нет текста: ${labels.joinToString(" или ")}")
    }

    private fun capture(name: String, activity: Activity? = null, heading: String? = null) {
        if (activity != null && heading != null) {
            main {
                val nodes = views(activity.window.decorView).toList()
                val scroll = nodes.filterIsInstance<ScrollView>().first()
                val target = nodes.filterIsInstance<TextView>().first { it.text.toString() == heading }
                val rect = Rect()
                target.getDrawingRect(rect)
                scroll.offsetDescendantRectToMyCoords(target, rect)
                scroll.scrollTo(0, (rect.top - 40).coerceAtLeast(0))
            }
        }
        waitForIdleSync()
        // The compositor can still be displaying the preceding frame after the UI queue becomes idle.
        SystemClock.sleep(350)
        val screenshot = checkNotNull(uiAutomation.takeScreenshot()) { "Нет кадра эмулятора" }
        try {
            File(targetContext.filesDir, "$name.png").outputStream().use {
                check(screenshot.compress(Bitmap.CompressFormat.PNG, 100, it))
            }
        } finally {
            screenshot.recycle()
        }
    }

    private fun <T> main(action: () -> T): T {
        var result: Result<T>? = null
        runOnMainSync { result = runCatching(action) }
        return checkNotNull(result).getOrThrow()
    }

    private fun views(view: View): Sequence<View> = sequence {
        yield(view)
        if (view is ViewGroup) {
            for (index in 0 until view.childCount) yieldAll(views(view.getChildAt(index)))
        }
    }
}
