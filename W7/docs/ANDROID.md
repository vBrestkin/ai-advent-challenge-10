# Android на Mac

Приложение написано на Kotlin. Оно показывает тот же заказ, профессии, мини-задания и рекомендации, что и веб. При запуске нужен доступ к API.

## Установка эмулятора

1. Скачайте Android Studio для своего Mac. На Mac с процессором M-серии выберите **Mac with Apple chip**.
2. Запустите Android Studio и пройдите стандартную установку. В **Tools → SDK Manager** установите **Android SDK Platform 35**. На вкладке **SDK Tools** проверьте, что установлены **Android SDK Build-Tools 35.0.0**, **Android SDK Platform-Tools** и **Android Emulator**.
3. В **Tools → Device Manager → Create Virtual Device** выберите, например, Pixel 7. У образа Android 15 API 35 выберите архитектуру **ARM64** для Apple Silicon или **x86_64** для Intel Mac.
4. Нажмите кнопку запуска рядом с устройством и дождитесь рабочего стола Android.

[Установка Android Studio](https://developer.android.com/studio/install) · [Создание виртуального устройства](https://developer.android.com/studio/run/managing-avds.html)

## Запуск приложения

Поднимите API одним из способов в [README](../README.md).

Если API запущен из исходников на порту 8000, готовый debug APK можно перетащить из Finder в окно эмулятора. После установки откройте **«Попробуй профессию»** в списке приложений.

Для сборки из исходников откройте `W7/apps/android` через **File → Open** в Android Studio. В **Settings → Build, Execution, Deployment → Build Tools → Gradle** выберите JDK 21. В верхней панели выберите конфигурацию **app**, запущенный Pixel и нажмите **Run**.

При сборке из терминала с установленными SDK и JDK 21:

```sh
cd W7/apps/android
export ANDROID_HOME="$HOME/Library/Android/sdk"
export JAVA_HOME=$(/usr/libexec/java_home -v 21)
./gradlew :core:test :app:assembleDebug
"$ANDROID_HOME/platform-tools/adb" install -r app/build/outputs/apk/debug/app-debug.apk
```

Для API, запущенного через Compose, порт по умолчанию 8080. В таком случае добавьте при сборке:

```sh
./gradlew :app:assembleDebug -PcareerDebugBackend=http://10.0.2.2:8080
```

Адрес `10.0.2.2` внутри эмулятора указывает на `127.0.0.1` Mac. Если видите сообщение о недоступности сервера, откройте в браузере на Mac `http://127.0.0.1:8000/healthz` или `http://127.0.0.1:8080/healthz`, сверив порт со сборкой. Для будущего APK на физический телефон нужно собрать клиент с публичным HTTPS-адресом сервиса. [Сеть Android Emulator](https://developer.android.com/studio/run/emulator-networking-address) · [Сборка APK из терминала](https://developer.android.com/build/building-cmdline)
