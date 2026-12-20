# Подготовка GitHub Actions для VPS

Приложение использует два Docker-образа. GitHub Actions будет собирать их для `linux/amd64`, проверять веб, API и Android и передавать готовые образы по SSH. На VPS работают Docker Engine и Compose. На сервере с 2 ГБ памяти сборка остаётся на runner.

## 1. Доступ к репозиторию

Репозиторий проекта — `vBrestkin/ai-advent-challenge-10`. Для добавления workflow используем существующее подключение Git по SSH. Если через этот ключ доступен push, дополнительных действий с ключами GitHub не требуется.

1. Откройте [репозиторий на GitHub](https://github.com/vBrestkin/ai-advent-challenge-10).
2. Перейдите в **Settings → Actions → General**. В **Actions permissions** разрешите использование официальных actions GitHub, применяемых в workflow. В **Workflow permissions** достаточно режима **Read repository contents and packages permissions**.
3. Проверьте правила для `main`. Если ветка защищена и требует pull request, workflow попадёт в неё после merge, а деплой запустится при обновлении `main`.
4. Если подключение по SSH нужно выдать другому аккаунту, откройте **Settings → Collaborators → Add people** и пригласите его по GitHub-логину. После принятия приглашения у аккаунта появится право записывать код. Для собственного аккаунта публичный ключ Mac добавляется в **настройках аккаунта → SSH and GPG keys**.
5. Для checkout в job достаточно встроенного `GITHUB_TOKEN` с доступом `contents: read`. Вход GitHub Actions на VPS использует отдельный SSH-ключ из следующего раздела.

[Доступ к репозиторию](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/repository-access-and-collaboration/inviting-collaborators-to-a-personal-repository) · [Настройки Actions](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository)

## 2. Секрет и переменные

Откройте **Settings → Secrets and variables → Actions** именно в репозитории проекта.

1. Вкладка **Secrets → New repository secret**. В поле **Name** введите `VPS_SSH_PRIVATE_KEY`.
2. В терминале Mac скопируйте приватный ключ деплоя в буфер обмена. Команда оставляет терминал без вывода ключа.

   ```sh
   pbcopy < "$HOME/.ssh/ai-advent-vps-actions_ed25519"
   ```

3. Вставьте содержимое в **Secret** целиком и нажмите **Add secret**. Сразу после сохранения можно очистить буфер командой `printf '' | pbcopy`.
4. Откройте **Variables → New repository variable**. Добавьте каждую строку таблицы отдельной переменной.

| Имя | Значение |
|---|---|
| `VPS_HOST` | Публичный IPv4, полученный от AdminVPS |
| `VPS_PORT` | `22` |
| `VPS_USER` | `career-deploy` |
| `VPS_KNOWN_HOSTS` | Полная строка из файла `~/.ssh/ai-advent-vps_known_hosts` |
| `APP_URL` | Сначала `http://<IPv4>` для веб-проверки. Перед сборкой APK для удалённого API укажите рабочий `https://…` |

Для копирования `VPS_KNOWN_HOSTS` используйте `pbcopy < "$HOME/.ssh/ai-advent-vps_known_hosts"`. Это строка открытого ключа **сервера**, которую SSH проверит перед соединением. Отпечаток можно увидеть командой `ssh-keygen -lf "$HOME/.ssh/ai-advent-vps_known_hosts"`.

[Создание repository secret](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets) · [Создание repository variables](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-variables)

## 3. Что настроено на VPS

- `career-admin` входит по отдельному SSH-ключу Mac и выполняет администрирование через `sudo` с паролем. Пароль sudo сохранён в macOS Keychain под именем `profession-trial-vps-admin-sudo`.
- `career-deploy` принимает ключ Actions. Ему доступны только `check` и `deploy <Git SHA>` через серверный обработчик релизов.
- Docker запускается при старте VPS. Серверный Compose использует готовые образы. Caddy публикует сервис, а FastAPI работает внутри Docker-сети.
- Конфигурация лежит в `/opt/profession-trial/`. Серверный `.env` доступен root. Для живых рекомендаций добавьте туда `POLZA_API_KEY` через `sudoedit /opt/profession-trial/.env`. Ключ Polza нужен только бэкенду.
- Когда появится домен, добавьте A-запись на IPv4 VPS. Затем выставьте на сервере `CAREER_SITE_ADDRESS` равным домену и `CAREER_HTTPS_BIND=0.0.0.0:443`. Когда HTTPS заработает, замените `APP_URL` в GitHub на новый адрес. Сборка Android для удалённого API будет использовать этот адрес.

Вход администратором с Mac:

```sh
ssh -i "$HOME/.ssh/ai-advent-vps-admin_ed25519" \
  -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes \
  -o UserKnownHostsFile="$HOME/.ssh/ai-advent-vps_known_hosts" \
  career-admin@<IPv4>
```

Если нужен пароль для `sudo`, выполните **на Mac** `security find-generic-password -a career-admin -s profession-trial-vps-admin-sudo -w | pbcopy` и вставьте его в запрос пароля на VPS.

## 4. Проверка первого деплоя

После добавления секрета и переменных workflow должен проверить код, собрать образы и передать релиз на VPS. Обработчик принимает архив образов, запускает Compose и сохраняет SHA успешного релиза. После первого прогона сверим SHA на `/healthz`, одинаковый запрос из веба и Android и восстановление сервиса после перезагрузки. До готовности HTTPS можно проверить веб по IP и использовать существующий локальный Android APK.

[Синтаксис GitHub Actions](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax) · [Автозапуск контейнеров Docker](https://docs.docker.com/engine/containers/start-containers-automatically/) · [Автоматический HTTPS Caddy](https://caddyserver.com/docs/automatic-https)
