# Скрейпер пошуку TikTok (Playwright, перехоплення API)

[English version](README.md)

Скрипт відкриває tiktok.com, шукає ключове слово через поле пошуку, переходить
на вкладку **Videos** і збирає перші 5 відео разом з їхніми першими коментарями.

**Усі дані беруться лише з перехоплених відповідей веб-API TikTok.** DOM
використовується тільки для навігації: ввести запит, клікнути вкладку «Videos»,
відкрити сторінку відео та вкладку «Comments», закрити спливаючі вікна.

| Що | Ендпоінт API (перехоплюється) |
|---|---|
| Відео з вкладки «Videos» | `GET /api/search/item/full/` |
| Коментарі до відео | `GET /api/comment/list/?aweme_id=…` |

Результат лежить у [`output/result.json`](output/result.json) (нормалізований), а всі
сирі відповіді API, які використав скрипт, — у [`output/result_raw_api.json`](output/result_raw_api.json).

## Запуск

Потрібні Python 3.11+ і встановлений **Google Chrome**. Якщо Chrome немає, скрипт
переходить на Chromium від Playwright. Чому саме Chrome — див. розділ «Обхід захисту та капча».

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium        # потрібно лише для запасного варіанта

python -m tiktok_scraper "python programming"            # без вікна (за замовчуванням)
python -m tiktok_scraper "python programming" --headed   # з видимим вікном
```

Параметри:
- `--limit 5` — кількість відео;
- `--min-comments 20` — гортати список коментарів, доки не завантажиться стільки (якщо вони є у відео);
- `--out output/result.json` — куди зберегти результат;
- `--profile .browser-profile-chrome` — профіль Chrome, зберігає cookies між запусками.

З коду:

```python
import asyncio
from tiktok_scraper import run

result = asyncio.run(run("python programming", limit=5, headless=True))
```

Тести (офлайн, на записаних відповідях API, браузер не потрібен) і лінтер:

```bash
pip install -r requirements-dev.txt     # або: pip install -e ".[dev]"
pytest
ruff check .
```

Запуск на чистому профілі триває близько 2 хвилин. Більшу частину часу займають
вікна, які TikTok показує при першому візиті, і короткі «людські» паузи між кліками.

## Як це працює

1. Chrome запускається з окремим профілем (`.browser-profile-chrome/`), Playwright підключається до нього через CDP.
2. Скрипт підписується на всі мережеві відповіді контексту браузера (`context.on("response")`).
   `ApiCapture` зберігає JSON-відповіді ендпоінтів пошуку та коментарів.
3. `https://www.tiktok.com` → закриття вікон для гостя → відкриття поля пошуку в боковій
   панелі, введення ключового слова, Enter.
4. Клік по вкладці **Videos**. Безпосередньо перед кліком список результатів очищується,
   тому використовуються лише відповіді `/api/search/item/full/`, які зробила вкладка Videos.
   Відповіді вкладки «Top» (`/api/search/general/full/`) ігноруються.
5. Прокрутка, доки API не поверне щонайменше 5 відео; беруться перші 5 у порядку API.
6. Для кожного відео відкривається його сторінка і натискається **Comments**: сторінка
   викликає `/api/comment/list/`, і цю відповідь перехоплюємо. Список коментарів прокручується,
   щоб підвантажити наступні сторінки, доки не набереться `--min-comments` або не буде `has_more = false`.
7. Нормалізація і запис JSON.

**Очікування за подіями.** Скрипт ніде не спить «про всяк випадок», чекаючи даних:
після кліку він чекає саме потрібної відповіді API —
`ApiCapture.wait_until(lambda: video_id in cap.comments, timeout=10)` прокидається через
`asyncio.Condition`, щойно відповідь розібрано. Обробники відповідей працюють як
відстежувані задачі, і перед записом JSON `ApiCapture.drain()` дочікується тих, що ще
виконуються. Випадкові паузи лишилися тільки між «людськими» діями (проти антибота).

**Запасні варіанти.** Якщо поле пошуку або вкладку Videos не вдається клікнути після
кількох спроб (наприклад, TikTok змінив верстку), скрипт відкриває ту саму сторінку за
URL (`/search?q=…`, `/search/video?q=…`) і пише попередження в лог. Дані однаково
беруться тільки з API. У прогоні, результат якого лежить в `output/`, обидва кроки
пройдено кліками.

## Структура результату

```jsonc
{
  "keyword": "python programming",
  "collected_at": "2026-12-02T13:56:04+00:00",
  "source": "TikTok web API responses intercepted with Playwright",
  "videos": [
    {
      "video_id": "7670171700356680983",
      "url": "https://www.tiktok.com/@zece_la_info/video/7670171700356680983",
      "description": "…",
      "created_at": "2026-08-04T13:43:44+00:00",
      "create_time_unix": 1785851024,
      "author": { "id", "username", "nickname", "verified", "avatar", "signature", "sec_uid" },
      "author_stats": { "followerCount", "heartCount", "videoCount", … },
      "stats": { "plays", "likes", "comments", "shares", "saves", "reposts" },
      "media": { "cover", "origin_cover", "dynamic_cover", "play_url", "download_url",
                 "duration_sec", "width", "height", "ratio", "image_post" },
      "music": { "id", "title", "author", "original", "play_url" },
      "hashtags": ["python", …], "challenges": […], "location": null,
      "is_ad": false, "duet_enabled": true, "stitch_enabled": true,
      "comments_meta": { "total": 53, "has_more": true },   // з API коментарів
      "comments": [                                          // коментарі САМЕ цього відео
        {
          "comment_id": "7670619201258160898",
          "text": "…",
          "created_at": "2026-08-05T18:40:20+00:00",
          "create_time_unix": 1785955220,
          "likes": 2, "reply_count": 3, "is_author_liked": true, "language": "ro",
          "author": { "id", "username", "nickname", "avatar" }
        }
      ]
    }
  ]
}
```

Коментарі вкладені у своє відео, тож зв'язок «відео ↔ коментар» видно одразу.
Лічильники беруться зі `statsV2` (рядки, без переповнення), а якщо його немає — зі `stats`.
Поля, які не потрапили в нормалізований файл, доступні в `result_raw_api.json`.

## Обхід захисту та капча

* **Справжній Chrome через CDP замість браузера, запущеного Playwright.** Якщо браузер
  запускає Playwright, TikTok відповідає на запит пошуку `200` з **порожнім тілом** і
  заголовком `bdturing-verify` (запит капчі-повзунка «whirl»), а сторінка показує лише
  «Something went wrong». Тому скрипт запускає встановлений Google Chrome як звичайний
  процес (без прапорів автоматизації, з постійним профілем) і підключає до нього Playwright
  через `connect_over_cdp`. З таким налаштуванням у моїх запусках капча не з'являлася.
* Без вікна Chrome надсилає `HeadlessChrome` в User-Agent; скрипт замінює його на
  звичайний UA тієї ж версії Chrome.
* Випадкові паузи між діями та введення тексту по одному символу.
* **Капча автоматично не розв'язується.** Вона розпізнається і в DOM
  (`#captcha-verify-container-main-page`, …), і за заголовком відповіді `bdturing-verify`.
  З `--headed` скрипт чекає до 5 хвилин, поки людина пройде капчу, і продовжує роботу;
  без вікна він зупиняється з підказкою перезапустити з `--headed`. Cookies лишаються
  в профілі, тому після одного ручного проходження наступні запуски зазвичай проходять.
* Щоб кліки спрацьовували, закриваються вікна, які TikTok показує гостю: банер cookies,
  підказка «Got it», вікно «Log in to TikTok» (Skip), запит віку (вводиться дата
  народження повнолітнього), вибір інтересів «What would you like to watch» і заглушка
  «Log in to see more search results». Під своїми модалками TikTok ставить на `#app`
  атрибут `inert` — скрипт його знімає. Усе це не впливає на зібрані дані: вони беруться лише з API.

## Як би я масштабував це для продакшну

Це рішення зроблене за ТЗ: один браузер, навігація через інтерфейс. Для продукту
з даними я б змінив таке:

* **Менше браузерів, більше HTTP.** Браузер потрібен лише щоб отримати валідну сесію
  (cookies `msToken`, `ttwid`, `s_v_web_id`, device id) і обчислювати підписи запитів
  (`X-Bogus` / `X-Gnarly`, наприклад викликаючи власну функцію підпису TikTok у відкритій
  сторінці). Далі `/api/search/item/full/` і `/api/comment/list/` викликаються напряму
  асинхронним HTTP-клієнтом (`httpx`/`curl_cffi` з TLS-відбитком Chrome). Це приблизно
  в 10–50 разів дешевше, ніж рендерити сторінки.
* **Пул сесій.** Багато профілів/сесій, кожна прив'язана до свого резидентного або
  мобільного проксі з відповідними часовим поясом і мовою; перевірка стану, пауза після
  відповіді з `bdturing-verify`, виведення «спалених» сесій з обігу.
* **Капча як сигнал.** Рахувати `bdturing-verify` на кожен проксі/сесію, автоматично
  зменшувати темп, а сервіс розв'язування капч підключати лише тоді, коли це виправдано
  для бізнесу.
* **Черга і воркери.** Ключові слова та id відео йдуть у чергу (Redis/SQS); воркери без
  стану, результати ідемпотентні за `video_id`/`comment_id`, повтори з експоненційною затримкою.
* **Пагінація.** Пошук — через `offset`/`cursor`, коментарі — через `cursor` + `has_more`;
  відповіді на коментарі — з `/api/comment/list/reply/`.
* **Зберігання і моніторинг.** Сирі відповіді — в об'єктне сховище (можна перепарсити без
  повторного скрейпінгу), нормалізовані рядки — в БД; метрики: частка успішних запитів,
  частка капч, затримки, кількість елементів на запит; алерти на зміну схеми
  (моделі `pydantic` для сирих відповідей API).

## Структура проєкту

```
tiktok_scraper/
  __main__.py     CLI (python -m tiktok_scraper)
  scraper.py      весь процес: пошук → вкладка Videos → відео → коментарі → JSON
  browser.py      запуск Google Chrome і підключення Playwright через CDP
  capture.py      ApiCapture: перехоплює та групує відповіді API
  normalize.py    сирі об'єкти API → формат вихідного JSON
  navigation.py   спливаючі вікна, поле пошуку, вкладки, панель коментарів, очікування капчі (лише DOM)
  config.py       базовий URL і шляхи ендпоінтів API
tests/
  fixtures/       урізані реальні відповіді /api/search/item/full/ і /api/comment/list/
  test_normalize.py, test_capture.py
pyproject.toml    метадані пакета, налаштування ruff і pytest
output/
  result.json          результат запуску для «python programming» (5 відео, 77 коментарів)
  result_raw_api.json  сирі перехоплені відповіді API цього запуску
```
