# Modular Telegram Userbot

Telegram-userbot на Python и Pyrofork. Команды хранятся в отдельных файлах `modules/*.py` и загружаются при запуске.

[Руководство по созданию модулей](MODULES_GUIDE.md)

## Риски

- Telegram может ограничить или заблокировать аккаунт за автоматизированные действия и использование стороннего клиента.
- Не публикуйте `config.py`, `*.session` и токены. Эти файлы дают доступ к аккаунту и внешним сервисам.
- `.ai` отправляет в Antigravity запрос, историю чата, системный промпт и вложения из сообщения, на которое вы отвечаете. Не передавайте секреты и чужую переписку без разрешения. Защитите `ai.sqlite3`, каталог CLI и тома Docker.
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

Город для `.weather` задаёт `DEFAULT_CITY` в `config.py`. Параметры Antigravity меняются командой `.ai settings` в Telegram.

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
| `.ai [вопрос]` | Спросить Antigravity или ответить на текст, фото, документ или другое медиа. |
| `.ai /imagine <описание>` | Сгенерировать и отправить фото. |
| `.ai settings` | Посмотреть доступные модели, настройки и состояние входа. |
| `.ai auth` / `.ai callback <URL или код>` | Войти в Google через Избранное. |
| `.ai clear` / `.ai reset` | Удалить историю текущего чата из памяти модуля. |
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

## Antigravity

В Docker Compose сервис `antigravity` запускается вместе с `userbot`. Образ содержит Google Antigravity CLI 1.6.1 для Linux amd64 и arm64. Оба контейнера используют том `antigravity_data` для Unix-сокета и временных файлов. Только сервис CLI получает том `antigravity_home` для входа и данных Antigravity. Публиковать порты или подключать сокет Docker не требуется. Команда `docker compose down -v` удалит тома и потребует повторного входа.

Для локального запуска установите [Google Antigravity CLI](https://antigravity.google/docs/install/?tab=cli) и проверьте `agy --version`. Для systemd добавьте каталог с `agy` в `PATH` службы. Модуль запускает CLI от пользователя службы с отдельным `HOME` в `~/.local/share/telegram-userbot`. Для изоляции CLI от файлов хоста используйте Compose.

### Вход в Google

1. В **Избранном** отправьте `.ai auth`. Откройте ссылку и войдите в Google.
2. Ответьте на сообщение в течение 10 минут командой `.ai callback <код>` или `.ai callback <полный URL>`. Вставьте значение без угловых скобок. Подходит полный адрес с параметром `code`, включая `localhost:порт/?code=…`. Команда заменяется сообщением о проверке. Не публикуйте код или ссылку в других чатах.
3. Проверьте `.ai settings`. Если время истекло или сервис перезапустился, повторите `.ai auth`.

Модуль сохраняет процесс [`agy login --no-browser`](https://antigravity.google/docs/cli/reference/) до получения кода. Состояние входа проверяет `agy login --status`, список моделей выдаёт `agy models`.

### Запросы и настройки

Отправьте `.ai Объясни рекурсию` или ответьте на сообщение командой `.ai`. Для анализа фото ответьте на него, например, `.ai Что написано на вывеске?`. Для генерации начните запрос с `/imagine`, `draw`, `нарисуй`, `сгенерируй`, `generate image` или `image:`. Пример — `.ai нарисуй маяк зимой`. Доступность анализа файлов и генерации зависит от модели, инструментов и квоты аккаунта. Модуль удаляет рабочий каталог после запроса.

Чтобы продолжить диалог, ответьте текстом прямо на ответ Gemini без префикса. Модуль проверяет идентификаторы чата и сообщения в SQLite. Обычные ответы другим людям остаются в Telegram. Для чужого сообщения используйте ответ с `.ai` — в запрос попадут текст и вложение. Если ответ Gemini ссылается на исходное фото, при уточнении модуль загружает его повторно.

В `.ai settings` выбирайте пункт ответом на сообщение меню. Например, ответьте `2` для перехода в «Чат и память», затем `1` и новым значением лимита. Для возврата ответьте `назад`. Меню работает без токена бота. Настройки общие для всех чатов. Главное меню показывает начало системного промпта в текущем чате.

Во время обработки отображается «Думаю…». В подписи ответа указаны модель, выбранный уровень рассуждения и, если CLI сообщил расход, общее количество токенов за запрос. Это значение включает служебный контекст CLI.

| Команда | Действие |
| :--- | :--- |
| `.ai model <имя>` | Выбрать модель по названию, например `.ai model Gemini Helium`, или вернуть выбор CLI через `.ai model auto`. |
| `.ai memory 40000` | Задать бюджет истории от 1 до 200000 токенов. |
| `.ai pause 1.5` | Начинать новый диалог после 90 минут бездействия. Значение `0` отключает таймер. |
| `.ai mode high` | Уровень рассуждения `agy --effort` — `none`, `low`, `medium` (по умолчанию), `high`, `xhigh`, `max`. Поддержка зависит от модели. |
| `.ai system <текст>` | Задать инструкции для каждого запроса. Для удаления выполните `.ai system clear`. |

Модель и уровень рассуждения выбираются отдельно. Например, для `.ai model Gemini Helium` и `.ai mode high` модуль ищет в списке CLI вариант `gemini-helium-high`. В меню семейство показывается один раз. Если список содержит только базовый идентификатор, уровень передаётся через `--effort`.

Успешный вход в Google не гарантирует доступ к моделям. Команда `.ai settings` заново проверяет список моделей и показывает ошибки доступа. Для проверки в контейнере выполните `docker compose exec antigravity agy models`.

В `ai.sqlite3` в корне проекта хранятся настройки, время и текст диалогов отдельно для каждого чата. При следующем запросе модуль проверяет таймер и передаёт свежие полные пары вопрос–ответ через [стандартный ввод CLI](https://antigravity.google/docs/cli/headless/). По умолчанию бюджет истории составляет 40000 токенов. Для оценки используется `tiktoken` с `cl100k_base`, поэтому подсчёт конкретной модели может отличаться. При первом локальном использовании загружается словарь токенизатора. Сброс диалога очищает контекст модуля в этом чате. История Telegram, собственные журналы и данные Antigravity при этом сохраняются.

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
