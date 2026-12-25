"""Telegram bot for on-demand School 21 campus events."""
from datetime import date, datetime, timedelta
from hmac import compare_digest
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from platform_api import LOCAL, load_events

WEEKDAYS = ("Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье")
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня",
          "июля", "августа", "сентября", "октября", "ноября", "декабря")


def telegram(token, method, **fields):
    request = Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(fields, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=25) as response:
            payload = json.load(response)
    except HTTPError as error:
        with error:
            code = error.code
        hint = {401: "Проверьте токен BotFather.", 403: "Проверьте, что бот не заблокирован.",
                409: "Для настройки нужен бот без активного webhook или другого получателя обновлений."}
        raise RuntimeError(f"Telegram {method} — HTTP {code}. {hint.get(code, '')}".strip()) from None
    except (URLError, OSError, ValueError):
        raise RuntimeError(f"Telegram {method} — не удалось получить ответ.") from None
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram {method} — запрос отклонён.")
    return payload["result"]


def day_label(day):
    return f"{day.day} {MONTHS[day.month - 1]}"




def announcement(first, last, events):
    period = day_label(first) if first == last else f"{day_label(first)} — {day_label(last)}"
    lines = ["События Казанского кампуса «Школы 21»", f"{period} · время Казани"]
    if not events:
        lines.extend(["", "На эти даты в расписании пока нет мероприятий."])
    previous_day = None
    for event in events:
        day = date.fromisoformat(event["date"])
        if day != previous_day:
            lines.extend(["", f"{WEEKDAYS[day.weekday()]}, {day_label(day)}"])
            previous_day = day
        end = event["end"]
        if event["endDate"] != event["date"]:
            end += f" ({day_label(date.fromisoformat(event['endDate']))})"
        location = re.sub(r"^(?:локация\s*:\s*)+", "", event.get("location", ""),
                          flags=re.IGNORECASE).strip()
        lines.append(f"• {event['start']}–{end} — {event['name']}. "
                     f"{location or 'Место пока не указано.'}")
    return "\n".join(lines)


def message_parts(text):
    limit = 1900  # Also fits Telegram's limit for text with non-BMP characters.
    parts = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut <= 0:
            cut = limit
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        parts.append(text)
    return parts



PERIODS = {
    "На завтра": "/tomorrow",
    "На следующую неделю": "/week",
    "На следующие две недели": "/two_weeks",
}

KEYBOARD = {
    "keyboard": [[{"text": label}] for label in PERIODS],
    "resize_keyboard": True,
}


def dates_for(command, today):
    if command == "/tomorrow":
        tomorrow = today + timedelta(days=1)
        return tomorrow, tomorrow
    monday = today + timedelta(days=7 - today.weekday())
    return monday, monday + timedelta(days=6 if command == "/week" else 13)


def required(name):
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Заполните переменную окружения {name}.")
    return value


def reply(token, chat_id, text, *, menu=False):
    for part in message_parts(text):
        fields = {"reply_markup": KEYBOARD} if menu else {}
        telegram(token, "sendMessage", chat_id=chat_id, text=part,
                 link_preview_options={"is_disabled": True}, **fields)


def handle(message, config, state):
    chat = message.get("chat", {})
    incoming = message.get("text", "").strip()
    if chat.get("type") != "private" or not incoming:
        return

    chat_id = chat["id"]
    token = config["token"]
    command = PERIODS.get(incoming, incoming)
    owner_file = state / "on-demand-owner"
    access_file = state / f"on-demand-chat-{chat_id}"
    is_owner = owner_file.is_file() and owner_file.read_text(encoding="utf-8").strip() == str(chat_id)
    if not is_owner and not access_file.is_file():
        if compare_digest(incoming.encode(), f"/start {config['pair_code']}".encode()):
            access_file.touch(mode=0o600)
            reply(token, chat_id, "Чат подключён. Выбери период.", menu=True)
        elif incoming.partition(" ")[0] == "/start":
            reply(token, chat_id, "Для подключения отправь /start и код доступа от администратора через пробел.")
        return

    if command not in PERIODS.values():
        reply(token, chat_id, "Выбери период, чтобы посмотреть события кампуса.", menu=True)
        return

    first, last = dates_for(command, datetime.now(LOCAL).date())
    try:
        events = load_events(first, last, config["login"], config["password"])
    except (RuntimeError, ValueError, KeyError, TypeError, OSError) as error:
        print(f"Ошибка загрузки расписания: {type(error).__name__}.", file=sys.stderr, flush=True)
        reply(token, chat_id, "Не удалось загрузить расписание. Попробуй ещё раз.", menu=True)
        return
    reply(token, chat_id, announcement(first, last, events), menu=True)


def main():
    os.umask(0o077)
    config = dict(token=required("BOT_TOKEN").strip(), login=required("SCHOOL21_LOGIN").strip(),
                  password=required("SCHOOL21_PASSWORD"), pair_code=required("SCHOOL21_PAIR_CODE"))
    if not re.fullmatch(r"[0-9]+:[a-zA-Z0-9_-]+", config["token"]):
        raise RuntimeError("Проверьте поле Bot Token.")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{16,64}", config["pair_code"]):
        raise RuntimeError("Код привязки должен содержать 16–64 латинских буквы, цифры, дефисы или подчёркивания.")
    state = Path(os.environ.get("SCHOOL21_BOT_STATE_DIR", "/app/data"))
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    bot = telegram(config["token"], "getMe")
    print(f"Бот @{bot['username']} запущен.", flush=True)
    offset = 0
    while True:
        try:
            updates = telegram(config["token"], "getUpdates", offset=offset, timeout=15,
                               allowed_updates=["message"])
            for update in updates:
                handle(update.get("message", {}), config, state)
                offset = update["update_id"] + 1
        except (RuntimeError, OSError) as error:
            print(str(error) if isinstance(error, RuntimeError) else type(error).__name__,
                  file=sys.stderr, flush=True)
            time.sleep(5)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError) as error:
        print(str(error) if isinstance(error, RuntimeError) else type(error).__name__,
              file=sys.stderr, flush=True)
        sys.exit(1)
