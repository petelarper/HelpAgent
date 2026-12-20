"""Scheduled fixes and messages: which entries are due now, and checking new ones.

Times are the VM's local time. weekday is 0 (Monday) to 6 (Sunday), or -1 for every day.
"""
import secrets, time

ACTIONS = ("restart", "install_updates", "clean_disk", "message")
MAX_SCHEDULES = 20


def due(entries, now_struct, last_runs, uptime_days_by_device):
    """Entries that should fire at this minute. last_runs maps id -> epoch seconds."""
    now_min = int(time.mktime(now_struct)) // 60
    out = []
    for e in entries:
        if e["weekday"] not in (-1, now_struct.tm_wday):
            continue
        if e["hour"] != now_struct.tm_hour or e["minute"] != now_struct.tm_min:
            continue
        last = last_runs.get(e["id"])
        if last is not None and int(last) // 60 == now_min:
            continue
        need = e.get("min_uptime_days", 0)
        if need > 0:
            up = uptime_days_by_device.get(e["device"])
            if up is None or up < need:
                continue
        out.append(e)
    return out


def _number(body, key, low, high, label, default=None):
    """Read a whole number from the form, or raise a plain-English error."""
    value = body.get(key, default)
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a whole number.")
    if not low <= number <= high:
        raise ValueError(f"{label} must be between {low} and {high}.")
    return number


def validate(body, existing=()):
    """Return a clean schedule entry from a request body, or raise ValueError.

    existing is the list of schedules already saved, used for the limit.
    """
    if len(existing) >= MAX_SCHEDULES:
        raise ValueError(f"You can have at most {MAX_SCHEDULES} schedules.")
    action = body.get("action")
    if action not in ACTIONS:
        raise ValueError("Pick one of the actions in the list.")
    device = str(body.get("device") or "").strip()
    if not device:
        raise ValueError("Pick a computer for this schedule.")
    text = ""
    if action == "message":
        text = str(body.get("text") or "").strip()
        if not 1 <= len(text) <= 500:
            raise ValueError("The message must be between 1 and 500 characters.")
    return {
        "id": secrets.token_hex(6),
        "device": device,
        "do": action,
        "text": text,
        "weekday": _number(body, "weekday", -1, 6, "The day"),
        "hour": _number(body, "hour", 0, 23, "The hour"),
        "minute": _number(body, "minute", 0, 59, "The minute"),
        "min_uptime_days": _number(body, "min_uptime_days", 0, 365, "The uptime", default=0),
    }
