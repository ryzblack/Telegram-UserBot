# Modular Telegram Userbot

Telegram-userbot на Python и Pyrofork. Команды хранятся в отдельных файлах `modules/*.py` и загружаются при запуске.

[Руководство по созданию модулей](MODULES_GUIDE.md)

## Риски

- Telegram может ограничить или заблокировать аккаунт за автоматизированные действия и использование стороннего клиента.
- Не публикуйте `config.py`, `*.session` и токены. Эти файлы дают доступ к аккаунту и внешним сервисам.
- `.ai` и `.aimage` работают через неофициальные провайдеры `g4f`. Провайдер получает ваш запрос и может хранить его. Не отправляйте пароли, токены, личные данные и закрытые документы.
- `g4f` объединяет сторонних провайдеров и может перестать работать после изменений на их сайтах. В проекте зафиксирована проверенная версия пакета без дополнительных extras.
- `.ipi` передаёт публичные IP сервисам RIPEstat и RDAP. При настроенных ключах также используются IPinfo и ipregistry. Доменные имена сначала разрешаются системным DNS. `.cqr` создаёт QR-код локально и ничего не отправляет QR-сервисам.

Разработчик не отвечает за блокировку аккаунта, потерю данных или последствия работы сторонних сервисов.

## Возможности

- Два префикса команд: `.` и `!`.
- Обработчики принимают только ваши сообщения через `filters.me`.
- Менеджер проверяет имя файла, помещает новый модуль в карантин и показывает SHA256 перед установкой.
- Поддерживаются ручной запуск, systemd и Docker Compose.

## Установка

Для первой установки склонируйте репозиторий и создайте конфигурацию. Если у вас уже есть копия проекта, перейдите к [обновлению](#обновление).

```bash
git clone https://github.com/ryzblack/Telegram-UserBot.git
cd Telegram-UserBot
cp config.example.py config.py
```

Заполните `api_id` и `api_hash` в `config.py`. Получить их можно на [my.telegram.org](https://my.telegram.org/apps).

Для запуска в контейнере перейдите к [Docker Compose](#docker-compose). Python и pip на хосте для этого не нужны.

### Локальный запуск и systemd

Нужен Python 3.10 или новее. В Debian и Ubuntu следующие пакеты добавят поддержку виртуальных окружений и инструменты для сборки TgCrypto.

```bash
sudo apt update
sudo apt install python3 python3-venv python3-dev gcc libc6-dev
```

Создайте окружение в корне проекта и установите зависимости в него.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

При первом запуске авторизуйтесь в Telegram через установочный скрипт.

```bash
.venv/bin/python install.py
```

Скрипт предложит создать unit-файл systemd с путём к Python из `.venv`. Если запускаете бота вручную, используйте тот же интерпретатор.

```bash
.venv/bin/python main.py
```

## Конфигурация

Параметры погоды и AI:

```python
DEFAULT_CITY = "Moscow"
AI_MODEL = "standard"
AI_IMAGE_MODEL = "flux"
AI_ROLE = "user"
AI_STREAM_DELAY = 1.2
```

Существующий `config.py` продолжит работать без AI-параметров: модуль использует значения выше по умолчанию.

Для `AI_MODEL` доступны `standard`, `online`, `gemma-4`, `gemini-2.5-flash-lite` и `deepseek-v3.2`. Текст обрабатывает сетевой провайдер DeepAI без запуска браузера. Изображения создаёт Pollinations.

Для Spotify заполните `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET` и `SPOTIFY_REFRESH_TOKEN`. `SONGLINK_API_KEY` остаётся необязательным.

Для Last.fm укажите `LASTFM_API_KEY` ([получить ключ](https://www.last.fm/api/account/create)) и `LASTFM_USERNAME` в `config.py`. Spotify для этого не нужен.

Для публичного профиля Libre.fm достаточно указать `LIBREFM_USERNAME` в `config.py`.

Для треков из Last.fm и Libre.fm бот ищет прямую ссылку в Spotify по исполнителю и названию. Если Spotify не настроен или трек не найден, ссылка «найти» открывает поиск в Spotify.

Если в ответе Libre.fm или Last.fm нет обложки, бот ищет её по исполнителю и названию трека сначала в iTunes, затем в Deezer. Если обложку получить не удалось, бот отправляет текст со ссылками.

По умолчанию `.np` проверяет Spotify, Last.fm и Libre.fm в этом порядке. Если сервис не настроен, недоступен или музыка не играет, команда проверяет следующий. Если в `config.py` уже задан `NOW_PLAYING_PROVIDERS`, добавьте в него `"librefm"`, например `NOW_PLAYING_PROVIDERS = ("librefm", "spotify", "lastfm")`. Для одного сервиса укажите `NOW_PLAYING_PROVIDERS = ("librefm",)`. Команды `.spotify`, `.lastfm` и `.librefm` работают независимо от порядка.

Для расширенных данных `.ipi` можно задать `IPINFO_TOKEN` и `IPREGISTRY_KEY`. Локальные базы GeoLite2 подключаются через `MAXMIND_CITY_DB` и `MAXMIND_ASN_DB`; без этих параметров используются бесплатные RIPEstat и RDAP.

## Команды

| Команда | Действие |
| :--- | :--- |
| `.help` | Показать список загруженных модулей и команд. |
| `.ai <вопрос>` | Получить потоковый ответ через `g4f`. |
| `.aimage <описание>` | Создать изображение через `g4f`. |
| `.cqr <текст или ссылка>` | Создать QR-код локально. |
| `.ipi <IP или домен>` | Показать сведения о публичных IPv4/IPv6 адресах. |
| `.cbase64 <текст>` | Кодировать UTF-8 текст в Base64. |
| `.dbase64 <Base64>` | Декодировать Base64 в UTF-8 текст. |
| `.weather [город]` | Показать прогноз. Без аргумента используется `DEFAULT_CITY`. |
| `.tt <ссылка>` | Скачать видео или слайд-шоу из TikTok. |
| `.x <ссылка>` | Скачать фото, видео и GIF из публичного поста X/Twitter. Можно ответить на сообщение со ссылкой. ID поста передаётся FxTwitter. |
| `.usd` / `.ton` | Показать курсы валют. |
| `.ping` / `.tcp` / `.udp` / `.http` / `.dns` | Проверить хост через Check-Host. |
| `.spotify` | Показать текущий трек Spotify и ссылки на площадки. |
| `.lastfm` | Показать текущий трек Last.fm. |
| `.librefm` | Показать текущий трек Libre.fm. |
| `.np` | Показать текущий трек первого активного сервиса. |
| `.rand_anec` / `.poland` | Показать развлекательный текст. |
| `.restart` | Перезапустить userbot. |

Все команды также работают с префиксом `!`.

## Модули из Telegram

1. Отправьте `.py`-файл в Telegram.
2. Ответьте на него командой `.dlmod`.
3. Прочитайте код и сверьте показанный SHA256.
4. Выполните `.dlmod confirm <sha256>` для установки.

Удаление: `.delmod <имя без .py>`.

Модуль выполняется с правами процесса userbot. SHA256 подтверждает неизменность файла после просмотра, но не доказывает безопасность кода.

## Обновление

Выполняйте команды из корня проекта. Сохраните существующие `config.py` и `my_userbot.session`. Для контейнера используйте [обновление через Docker Compose](#обновление-через-docker-compose).

### Локальный запуск и служба systemd

Ошибка `/usr/bin/python3: No module named pip` означает, что у системного Python нет модуля pip. Используйте Python проекта. Если `.venv` ещё нет, один раз установите пакеты из [инструкции для локального запуска](#локальный-запуск-и-systemd) и выполните `python3 -m venv .venv`. Активировать окружение не требуется.

```bash
git pull --ff-only
.venv/bin/python -m pip install -U -r requirements.txt
```

При ручном запуске выполните `.restart`. Если впервые переходите на `.venv`, остановите старый процесс и запустите `.venv/bin/python main.py`.

Для systemd проверьте `ExecStart` командой `systemctl cat userbot`. При переходе на `.venv` замените путь к интерпретатору в unit-файле на абсолютный путь к `.venv/bin/python` и выполните `sudo systemctl daemon-reload`. После обновления перезапустите службу командой `sudo systemctl restart userbot`.

## Docker Compose

### Первый запуск

Установите Docker с поддержкой `docker compose` и заполните `config.py` по [инструкции выше](#установка). Остановите другие экземпляры бота с этой сессией. Если уже есть рабочая сессия `my_userbot.session`, пропустите команду с `install.py`.

```bash
docker compose build
docker compose run --rm userbot python install.py
```

На вопрос о systemd ответьте `n`. Затем запустите контейнер и проверьте журнал.

```bash
docker compose up -d userbot
docker compose ps
docker compose logs -f userbot
```

### Обновление через Docker Compose

```bash
git pull --ff-only
docker compose up -d --build --force-recreate userbot
docker compose logs --tail=50 userbot
```

Зависимости устанавливаются при сборке образа. Флаг `--force-recreate` перезапускает бота, даже если изменились только файлы в смонтированной папке `/app`. Конфигурация, сессия и установленные модули остаются на хосте.

После правки только `config.py` достаточно `docker compose restart userbot`. Для остановки и удаления контейнера выполните `docker compose down`.

## Spotify Refresh Token

1. Создайте приложение в [Spotify Developer Dashboard](https://developer.spotify.com/dashboard).
2. Добавьте Redirect URI `https://www.google.com/`.
3. Откройте ссылку, заменив `ВАШ_CLIENT_ID`:

```text
https://accounts.spotify.com/authorize?client_id=ВАШ_CLIENT_ID&response_type=code&redirect_uri=https://www.google.com/&scope=user-read-currently-playing%20user-read-playback-state
```

4. После подтверждения скопируйте параметр `code` из адресной строки.
5. Обменяйте код на refresh token:

```python
import base64
import requests

CLIENT_ID = "ВАШ_CLIENT_ID"
CLIENT_SECRET = "ВАШ_CLIENT_SECRET"
CODE = "КОД_ИЗ_АДРЕСНОЙ_СТРОКИ"

authorization = base64.b64encode(
    f"{CLIENT_ID}:{CLIENT_SECRET}".encode()
).decode()

response = requests.post(
    "https://accounts.spotify.com/api/token",
    headers={"Authorization": f"Basic {authorization}"},
    data={
        "grant_type": "authorization_code",
        "code": CODE,
        "redirect_uri": "https://www.google.com/",
    },
    timeout=15,
)
response.raise_for_status()
print(response.json()["refresh_token"])
```

Код авторизации действует около 10 минут. Запишите результат в `SPOTIFY_REFRESH_TOKEN`.

<br>

**AI-generated.**<br>
*Использовались модели: Claude 4.6 Sonnet и Gemini 3.1 Pro.*
