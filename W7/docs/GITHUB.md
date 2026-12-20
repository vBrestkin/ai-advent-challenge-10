# Доступы для деплоя

Репозиторий уже использует SSH, `git@github.com:vBrestkin/ai-advent-challenge-10.git`. Права на push обычно достаточны, чтобы добавить workflow. Если текущий SSH-доступ продолжит работать, отдельный GitHub-токен от владельца не понадобится.

## Что можно сообщить в чате

- Публичный IPv4, SSH-порт и имя пользователя для первой настройки.
- Домен или поддомен сервиса. Укажите, сможете ли вы добавить DNS-запись, если её ещё нет.
- Подтверждение, что можно использовать `main` в текущем репозитории для автодеплоя. Если настройки репозитория ограничивают Actions, уточните какие.

## Как передать доступы

Для первичной настройки я подготовлю публичный SSH-ключ. Отпечаток ключа самого VPS можно посмотреть в его консоли командой `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`. Его можно добавить через консоль AdminVPS в `authorized_keys` пользователя, которому вы разрешаете настроить Docker и приложение. После подключения согласуем отдельный доступ для CI. Пароль от VPS и приватные ключи оставьте у себя.

| Значение | Куда добавить при настройке |
|---|---|
| `VPS_HOST`, `VPS_PORT`, `VPS_USER`, `APP_URL` | GitHub → Settings → Secrets and variables → Actions → Variables |
| `VPS_SSH_PRIVATE_KEY` | GitHub Actions Secret. Приватная часть отдельного ключа CI, публичная часть устанавливается на VPS |
| `VPS_KNOWN_HOSTS` | GitHub Actions Variable. Строка открытого ключа сервера, сверенная по отпечатку из консоли VPS |
| `POLZA_API_KEY` | Файл окружения бэкенда на VPS, доступный пользователю развёртывания |

[Как добавлять GitHub Actions Secrets](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets)

## Что сделаю после получения доступа

1. Установлю Docker и Compose, включу Docker при загрузке и подключу HTTPS через Caddy.
2. Добавлю в `.github/workflows/` проверку приложения, сборку устанавливаемого debug APK с HTTPS-адресом сервиса и деплой после успешных тестов при push в `main`.
3. Проверю опубликованную версию на `/healthz`, отправлю одинаковый запрос из веба и с Android, затем проверю восстановление сервиса после перезагрузки VPS.
4. Оставлю воспроизводимую команду запуска релиза и ссылку на APK из GitHub Actions.

[Синтаксис GitHub Actions](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax) · [Автозапуск контейнеров Docker](https://docs.docker.com/engine/containers/start-containers-automatically/)

Настройки Compose для VPS будут отличаться от локальных адресом сайта и портами публикации. Пример файла окружения для домена `prof.example.ru`:

```dotenv
CAREER_SITE_ADDRESS=prof.example.ru
CAREER_HTTP_BIND=0.0.0.0:80
CAREER_HTTPS_BIND=0.0.0.0:443
POLZA_MODEL=mistralai/mistral-small-2603
```

Версию приложения workflow передаст через `APP_VERSION` из Git SHA. Это позволит сверять `/healthz` с коммитом и APK в Actions.
