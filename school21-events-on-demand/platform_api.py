"""Read campus events and print only fields required by the Figma calendar."""
import json
from datetime import datetime, time, timedelta, timezone
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

AUTH = "https://auth.21-school.ru/auth/realms/EduPowerKeycloak/protocol/openid-connect/token"
EVENTS = "https://platform.21-school.ru/services/21-school/api/v1/events"
LOCAL = ZoneInfo("Europe/Moscow")
PAGE_SIZE = 100


def fetch(url, *, form=None, token=None):
    headers = {"Accept": "application/json"}
    if form is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None if form is None else urlencode(form).encode()
    try:
        with urlopen(Request(url, data=data, headers=headers), timeout=20) as response:
            return json.load(response)
    except HTTPError as error:
        stage = "Вход на платформу" if url == AUTH else "Загрузка календаря"
        hint = ""
        if error.code == 401:
            hint = (
                ". Проверьте логин и пароль платформы." if url == AUTH
                else ". Платформа отклонила доступ к событиям."
            )
        error.close()
        raise RuntimeError(f"{stage} — HTTP {error.code}{hint}") from None


def load_events(first, last, username, password):
    token = fetch(AUTH, form={
        "client_id": "s21-open-api", "grant_type": "password",
        "username": username, "password": password,
    })["access_token"]
    start = datetime.combine(first, time.min, LOCAL)
    end = datetime.combine(last + timedelta(days=1), time.min, LOCAL)
    query = {
        "from": start.astimezone(timezone.utc).isoformat(),
        "to": (end - timedelta(seconds=1)).astimezone(timezone.utc).isoformat(),
        "limit": PAGE_SIZE,
    }
    events = {}
    seen_pages = set()
    offset = 0
    while True:
        query["offset"] = offset
        page = fetch(f"{EVENTS}?{urlencode(query)}", token=token)["events"]
        ids = tuple(event["id"] for event in page)
        if ids and ids in seen_pages:
            raise ValueError("API вернул повторяющуюся страницу событий")
        seen_pages.add(ids)
        for event in page:
            begins = datetime.fromisoformat(event["startDateTime"].replace("Z", "+00:00")).astimezone(LOCAL)
            if not start <= begins < end:
                continue
            ends = datetime.fromisoformat(event["endDateTime"].replace("Z", "+00:00")).astimezone(LOCAL)
            events[event["id"]] = {
                "id": event["id"], "date": begins.date().isoformat(),
                "start": begins.strftime("%H:%M"),
                "end": ends.strftime("%H:%M"),
                "endDate": ends.date().isoformat(),
                "name": " ".join(event["name"].split()),
                "location": " ".join((event.get("location") or "").split()),
            }
        if len(page) < PAGE_SIZE:
            break
        offset += len(page)
    return sorted(events.values(), key=lambda event: (event["date"], event["start"], event["id"]))

