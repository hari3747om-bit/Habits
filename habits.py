#!/usr/bin/env python3
"""habits.py - a tiny habit tracker with streaks and nudges.

Usage:
    python habits.py add "Read 20 pages" --schedule weekdays
    python habits.py add "Gym" --schedule mon,wed,fri --user nischal
    python habits.py done "gym"
    python habits.py nudge
    python habits.py list

State lives in one JSON file per user: ~/.habits/<user>.json
(override the folder with the HABITS_DIR environment variable).
"""

import argparse
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DATA_DIR = Path(os.environ.get("HABITS_DIR", Path.home() / ".habits"))


# ---------- storage ----------

def load(user):
    """Return the user's habits: [{name, streak, last_done, schedule}]."""
    path = DATA_DIR / f"{user}.json"
    return json.loads(path.read_text()) if path.exists() else []


def save(user, habits):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = DATA_DIR / f"{user}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(habits, indent=2))
    tmp.replace(path)  # atomic: never leaves a half-written file


# ---------- schedule helpers ----------

def parse_schedule(text):
    """'daily' | 'weekdays' | 'weekends' | 'mon,wed,fri' -> sorted weekday numbers."""
    text = text.lower().strip()
    presets = {
        "daily": range(7),
        "weekdays": range(5),
        "weekends": range(5, 7),
    }
    if text in presets:
        return list(presets[text])
    try:
        return sorted({DAY_NAMES.index(d.strip()[:3]) for d in text.split(",")})
    except ValueError:
        sys.exit(f"Bad schedule '{text}'. Try: daily, weekdays, weekends, mon,wed,fri")


def is_due(habit, day):
    return day.weekday() in habit["schedule"]


def previous_due(habit, today):
    """The most recent scheduled day strictly before `today`."""
    for i in range(1, 8):
        day = today - timedelta(days=i)
        if is_due(habit, day):
            return day


def live_streak(habit, today):
    """Stored streak, or 0 if a scheduled day has been missed since last check-in."""
    if not habit["last_done"]:
        return 0
    last = date.fromisoformat(habit["last_done"])
    return habit["streak"] if last >= previous_due(habit, today) else 0


def find(habits, name):
    for h in habits:
        if h["name"].lower() == name.lower():
            return h
    sys.exit(f"No habit called '{name}'. Run `list` to see yours.")


# ---------- core functions ----------

def add_habit(user, name, schedule="daily"):
    habits = load(user)
    if any(h["name"].lower() == name.lower() for h in habits):
        sys.exit(f"'{name}' already exists.")
    habits.append({
        "name": name,
        "streak": 0,
        "last_done": None,
        "schedule": parse_schedule(schedule),
    })
    save(user, habits)
    print(f"Added '{name}' ({schedule}).")


def check_in(user, name, today=None):
    today = today or date.today()
    habits = load(user)
    habit = find(habits, name)

    if habit["last_done"] == today.isoformat():
        print(f"Already checked in '{habit['name']}' today. Streak: {habit['streak']}")
        return habit, True

    habit["streak"] = live_streak(habit, today) + 1
    habit["last_done"] = today.isoformat()
    save(user, habits)
    print(f"Done: {habit['name']}. Streak: {habit['streak']}")
    return habit, False


def nudge(user, today=None):
    today = today or date.today()
    pending = [h for h in load(user)
               if is_due(h, today) and h["last_done"] != today.isoformat()]

    if not pending:
        print("All caught up for today.")
        return
    for h in pending:
        streak = live_streak(h, today)
        risk = f" (keep your {streak}-streak alive!)" if streak else ""
        print(f"- {h['name']}{risk}")


def show(user, today=None):
    today = today or date.today()
    habits = load(user)
    if not habits:
        print("No habits yet. Add one with `add`.")
        return
    for h in habits:
        days = ",".join(DAY_NAMES[d] for d in h["schedule"])
        done = "x" if h["last_done"] == today.isoformat() else " "
        print(f"[{done}] {h['name']:<24} streak {live_streak(h, today):>3}   {days}")


# ---------- CLI ----------

def main():
    parser = argparse.ArgumentParser(description="Tiny habit tracker.")
    parser.add_argument("--user", default="me", help="whose habits (default: me)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("add", help="add a habit")
    p.add_argument("name")
    p.add_argument("--schedule", default="daily")

    p = sub.add_parser("done", help="check in a habit for today")
    p.add_argument("name")

    sub.add_parser("nudge", help="what's still due today")
    sub.add_parser("list", help="all habits with streaks")

    args = parser.parse_args()
    if args.cmd == "add":
        add_habit(args.user, args.name, args.schedule)
    elif args.cmd == "done":
        check_in(args.user, args.name)
    elif args.cmd == "nudge":
        nudge(args.user)
    else:
        show(args.user)


if __name__ == "__main__":
    main()
