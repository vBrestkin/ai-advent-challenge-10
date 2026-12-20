package io.proftrial.android

import android.app.Activity
import android.app.Instrumentation
import android.content.Intent
import android.graphics.Bitmap
import android.os.Bundle
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import java.io.File

/** Checks the Android screen and its real HTTP client against the local API. */
class CareerSmoke : Instrumentation() {
    private var offline = false

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        offline = arguments?.getString("scenario") == "offline"
        start()
    }

    override fun onStart() {
        val outcome = runCatching {
            val activity = startActivitySync(
                Intent(Intent.ACTION_MAIN)
                    .setClassName(targetContext.packageName, MainActivity::class.java.name)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
            if (offline) checkUnavailableBackend(activity) else checkCareerFlow(activity)
        }
        val message = outcome.fold({ "\nПроверка Android завершена.\n$it\n" }, { "\n${it.stackTraceToString()}\n" })
        finish(
            if (outcome.isSuccess) Activity.RESULT_OK else Activity.RESULT_CANCELED,
            Bundle().apply { putString(Instrumentation.REPORT_KEY_STREAMRESULT, message) },
        )
    }

    private fun checkCareerFlow(activity: Activity): String {
        await(activity, "Заказ для учебной оранжереи")
        await(activity, "Бухгалтер")
        capture("android_catalog")

        click(activity, "Подобрать по интересам")
        main {
            val input = views(activity.window.decorView).filterIsInstance<EditText>().first()
            input.setText("Мне нравится проверять детали по чертежу и замечать расхождения.")
        }
        click(activity, "Подобрать профессию")
        val adviceMode = await(activity, "Совет · ИИ", "Совет · Демо-режим")
        capture("android_recommendation")

        click(activity, "Контролёр качества")
        await(activity, "Чем занимается")
        await(activity, "Контролёр качества")
        click(activity, "Открыть мини-пробу")
        click(activity, "Подставку А")
        await(activity, "Попробуй ещё раз")
        capture("android_trial_retry")
        click(activity, "Подставку Б")
        await(activity, "Верно")
        await(activity, "У подставки Б ширина 252 мм.")
        capture("android_trial")
        return "Каталог, совет ($adviceMode), переход к контролёру качества, неверный и верный ответ мини-пробы."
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

    private fun capture(name: String) {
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
