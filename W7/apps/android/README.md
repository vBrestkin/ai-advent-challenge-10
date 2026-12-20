# Попробуй профессию · Android

Нативный клиент открывает учебный заказ на 24 подставки для растений и роли участников. Школьник может выбрать профессию из каталога, попросить совет по интересам и выполнить мини-пробу с объяснением ответа.

## Сборка

Нужны JDK 21, Android SDK Platform 35, Build Tools 35.0.0 и Platform Tools. Первый запуск Gradle Wrapper загружает Gradle 8.11.1 и зависимости сборки. Минимальная версия устройства — Android 8.0 (API 26).

```sh
export JAVA_HOME="$(/usr/libexec/java_home -v 21)"
export ANDROID_HOME=/путь/к/android-sdk
./gradlew :core:test :app:assembleDebug
```

На Windows используйте `gradlew.bat`. В Android Studio откройте эту папку как Gradle-проект и выберите JDK 21. APK находится в `app/build/outputs/apk/debug/app-debug.apk`.

## Запуск

1. Запустите общий API из `W7/apps/api` на порту 8000.
2. Запустите Android Emulator. Клиент обращается к компьютеру через `http://10.0.2.2:8000`.
3. Установите и запустите APK.

```sh
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb shell am start -n io.proftrial.android/.MainActivity
```

Для устройства по USB доступны обратная переадресация и debug-сборка на loopback.

```sh
adb reverse tcp:8000 tcp:8000
./gradlew :app:assembleDebug -PcareerDebugBackend=http://127.0.0.1:8000
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

HTTP разрешён только для локальных адресов в debug. Release требует действительный HTTPS origin. TLS использует проверку сертификатов Android. Подписанный выпуск и размещение API на внешнем сервере в этот локальный запуск не входят.

```sh
./gradlew :app:assembleRelease -PcareerReleaseBackend=https://example.org
```

## Проверка

- Откройте приложение. Проверьте, что видны учебный заказ и пять профессий.
- Откройте «Подобрать по интересам». Введите «Мне нравится проверять детали по чертежу и замечать расхождения.».
- Проверьте текст совета, пометку «ИИ» или «Демо-режим» и переход к рекомендованной профессии.
- Откройте мини-пробу, выберите неверный, затем верный вариант. Проверьте пояснение в обоих случаях.
- Остановите API и снова запустите клиент. Проверьте сообщение о недоступности и кнопку повтора. После запуска API повторная загрузка должна вернуть заказ.

В `core/src/test/resources/features/career.feature` записаны пользовательские сценарии. `:core:test` проверяет контракт API, запрос совета, правильный и неправильный варианты мини-пробы, пустой запрос, границу 400 Unicode-символов, отказ соединения, таймаут, HTTP 503, повреждённый JSON, режим рекомендации и допустимые адреса.

Журнал сеанса сохраняется в закрытой папке приложения под именем `android_ГГГГ-ММ-ДД_ЧЧ-ММ-СС.log`. В debug-файле можно проверить последовательность действий через `adb shell run-as io.proftrial.android ls files`. В журнал попадают события и коды ошибок без текста вопросов и ответов.

### Проверка на эмуляторе

На запущенном Android Emulator с доступом к локальному API можно повторить проверку интерфейса. Тест вводит тот же вопрос об интересах, что и в ручном сценарии, и проверяет оба варианта мини-пробы.

```sh
./gradlew :app:assembleDebug :app:assembleDebugAndroidTest
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb install -r app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
adb shell am instrument -w -r io.proftrial.android.test/io.proftrial.android.CareerSmoke
```

Для проверки недоступности API соберите временный debug APK с адресом `http://127.0.0.1:1`, установите его и запустите проверку с аргументом `-e scenario offline` после параметров `-w -r`. Затем верните обычный debug APK. Общий API может продолжать работать во время этой проверки.

### Результат локального прогона

Сборки debug и unsigned release собраны с JDK 21 и SDK 35. Android-клиент проверен на AOSP ARM64 API 35. BDD-проверки JVM прошли 12 из 12. На эмуляторе отдельно проверены живой ответ локального API и сообщение об отказе соединения с предложением повторить загрузку.
