"""Поиск технических событий через локальный шлюз только для чтения."""

import argparse
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection, HTTPException
import json
import os
import sys
from urllib.parse import urlencode
from uuid import UUID


SERVICES = ("api", "worker", "codex-runner")
ID_FIELDS = ("correlation_id", "request_correlation_id", "run_id", "operation_id", "stage_id", "attempt_id")
MAX_REPLY = 10 * 1024 * 1024


def ranged_int(minimum, maximum):
    def parse(value):
        number = int(value)
        if not minimum <= number <= maximum:
            raise argparse.ArgumentTypeError(f"Укажите число от {minimum} до {maximum}.")
        return number
    return parse


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is not None:
            return parsed.astimezone(timezone.utc)
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("Укажите дату и время ISO 8601 с часовым поясом.")


def nanoseconds(value):
    return (value - datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(microseconds=1) * 1000


def query_logs(port, service, identifiers, start, end, limit):
    selector = '{app="foundary"' + (f',service="{service}"' if service else "") + "}"
    query = selector + " | json" + "".join(f' | {key}="{value}"' for key, value in identifiers.items() if value)
    params = urlencode({
        "query": query, "start": nanoseconds(start), "end": nanoseconds(end),
        "limit": limit, "direction": "backward",
    })
    connection = HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        connection.request("GET", "/loki/api/v1/query_range?" + params)
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"Шлюз журналов вернул HTTP {response.status}.")
        body = response.read(MAX_REPLY + 1)
        if len(body) > MAX_REPLY:
            raise ValueError("Ответ слишком велик. Уменьшите интервал или лимит.")
        data = json.loads(body)
        if data.get("status") != "success" or data["data"]["resultType"] != "streams":
            raise ValueError("Шлюз вернул неожиданный тип ответа.")
        entries = [(int(t), json.loads(line)) for stream in data["data"]["result"] for t, line in stream["values"]]
        entries.sort(key=lambda entry: entry[0])
        return [event for _, event in entries]
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=ranged_int(1, 65535), default=os.environ.get("ADMIN_LOG_QUERY_PORT", "11184"))
    parser.add_argument("--service", choices=SERVICES)
    parser.add_argument("--start", type=timestamp, help="Начало интервала ISO 8601 с часовым поясом.")
    parser.add_argument("--end", type=timestamp, help="Конец интервала ISO 8601 с часовым поясом.")
    parser.add_argument("--limit", type=ranged_int(1, 1000), default=100)
    for field in ID_FIELDS:
        parser.add_argument("--" + field.replace("_", "-"), type=UUID)
    args = parser.parse_args()
    end = args.end or datetime.now(timezone.utc)
    start = args.start or end - timedelta(hours=1)
    if start >= end or end - start > timedelta(days=14):
        parser.error("Укажите интервал положительной длительности в пределах 14 дней.")
    identifiers = {field: getattr(args, field) for field in ID_FIELDS}
    try:
        events = query_logs(args.port, args.service, identifiers, start, end, args.limit)
    except (OSError, HTTPException):
        print("Шлюз журналов недоступен. Проверьте локальный профиль runtime-logs и порт.", file=sys.stderr)
        return 1
    except (KeyError, TypeError, AttributeError, json.JSONDecodeError):
        print("Шлюз журналов вернул ответ неизвестного формата.", file=sys.stderr)
        return 1
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    for event in events:
        print(json.dumps(event, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
