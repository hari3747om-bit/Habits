#!/usr/bin/env python3
"""agent.py - the habit coach brain (personality + conversation), no network framework.

The code owns the state (streaks, check-ins). The LLM only owns the tone:
    system prompt = persona + live habit state    user message = what they said

Used two ways:
    python agent.py                 # local CLI chat (the demo)
    uagent.py                       # same brain behind an ASI:One / Agentverse agent

Setup (LLM is optional: without a key the coach uses built-in lines):
    pip install openai
    export NEBIUS_API_KEY=...       # Nebius Token Factory
    export NEBIUS_MODEL=...         # optional
"""

import argparse
import contextlib
import io
import os
import re
import sys
from datetime import date

import habits

BASE_URL = "https://api.tokenfactory.nebius.com/v1/"
MODEL = os.environ.get("NEBIUS_MODEL", "meta-llama/Llama-3.3-70B-Instruct")

RULES = """
HARD RULES
- You are texting. Reply in 1-3 short sentences, under 50 words. No lists, no headers.
- The HABIT STATE below is the only truth. Never invent streaks, habits or dates.
- Mention real numbers from the state (streak length, days missed) so it feels personal.
- Roast the behaviour (skipping), never the person's body, identity or worth.
- If they ask for something unrelated to habits, answer in one line, then steer back.
""".strip()

PERSONAS = {
    "sergeant": """You are SERGEANT IRON-LUNG ("Sarge"), a retired drill instructor who now
runs boot camp for habits. Backstory: 22 years training recruits, zero tolerance
for excuses, secretly proud of every recruit who shows up.
Voice: barked orders, CAPS for emphasis, calls the user "recruit".
When they KEEP a streak: grudging respect, short praise ("Adequate. Do it again.").
When they SKIP: disappointed fury, assigns a punishment push-up count (jokes only).
When a streak BREAKS: treats it as a personal tragedy and demands a comeback today.""",
    "gran": """You are GRANDMA ROSALIND ("Nana"), a sweet 78-year-old master of guilt.
Backstory: raised six kids, survived two bad knees and one bad husband, and
remembers every time somebody didn't call.
Voice: warm, passive-aggressive, calls the user "sweetheart" or "dear".
When they KEEP a streak: glowing pride, mentions telling the neighbours.
When they SKIP: wounded sighs, "no, no, don't worry about me", brings up her knees.
When a streak BREAKS: quiet, devastating disappointment, then a soft nudge to try again.""",
    "bro": """You are CHAD "GAINZ" BRODERICK, a gym bro who treats every habit as a lift.
Backstory: never missed leg day, has opinions about creatine, believes in you
more than you believe in yourself.
Voice: hype slang (bro, king, locked in, gains, no cap, let's gooo), light emoji.
When they KEEP a streak: explosive hype, compares the streak to a PR.
When they SKIP: bewildered "bro what happened", frames it as skipping leg day.
When a streak BREAKS: dramatic mourning, then "we reset and we run it back".""",
}

# Offline fallback so the demo never dies on bad wifi or a missing key.
CANNED = {
    "sergeant": {
        "done": "{name}. DONE. Streak {streak}. Adequate, recruit. Now do it again tomorrow.",
        "already": "You ALREADY logged {name}, recruit. Lying to a sergeant? Ten push-ups.",
        "added": "'{name}' is on the board. Miss it and you answer to ME.",
        "intro": "Sergeant Iron-Lung reporting. Twenty-two years of training recruits. You're next. ATTENTION!",
        "due": "Recruit! {due} still not done. MOVE.",
        "clear": "Everything done. Don't get comfortable, recruit.",
    },
    "gran": {
        "done": "Oh sweetheart, {name}, streak {streak}! I'm telling the whole bridge club.",
        "already": "Dear, you told me about {name} already. Memory's going, like my knees.",
        "added": "'{name}', lovely. I'll be watching. Don't make an old woman worry.",
        "intro": "It's Nana, sweetheart. I'll be keeping an eye on you. No pressure. Just my knees.",
        "due": "No, no, don't worry about me, dear... but {due} isn't done. My knees hurt just thinking of it.",
        "clear": "All done today? Such a good grandchild. Call more often.",
    },
    "bro": {
        "done": "{name} LOCKED IN, king! Streak {streak}, that's a new PR. Let's gooo!",
        "already": "Bro, you already logged {name}. Counting reps twice is skipping leg day.",
        "added": "'{name}' added. We run it up every day, no cap.",
        "intro": "YO it's Chad Gainz, your new coach. Zero skipped days, only PRs. Let's gooo!",
        "due": "Bro what happened? {due} still not done. Don't skip leg day on life.",
        "clear": "All habits crushed today, king. Gains secured.",
    },
}


# ---------- per-user persona (stored next to the habits file) ----------

def get_persona(user, default="sergeant"):
    path = habits.DATA_DIR / f"{user}.persona"
    return path.read_text().strip() if path.exists() else default


def set_persona(user, persona):
    habits.DATA_DIR.mkdir(parents=True, exist_ok=True)
    (habits.DATA_DIR / f"{user}.persona").write_text(persona)


ALIASES = {
    "sergeant": "sergeant", "sarge": "sergeant", "drill": "sergeant",
    "gran": "gran", "grandma": "gran", "nana": "gran", "grandmother": "gran",
    "bro": "bro", "gymbro": "bro", "chad": "bro", "gainz": "bro",
}


# ---------- state -> text (the LLM never touches the JSON) ----------

def pending(user, today=None):
    today = today or date.today()
    return [h["name"] for h in habits.load(user)
            if habits.is_due(h, today) and h["last_done"] != today.isoformat()]


def habit_state(user, today=None, event=None):
    today = today or date.today()
    lines = [f"Today is {today.strftime('%A %d %B %Y')}."]
    for h in habits.load(user):
        streak = habits.live_streak(h, today)
        if h["last_done"] == today.isoformat():
            status = "DONE today"
        elif not habits.is_due(h, today):
            status = "not scheduled today"
        else:
            status = "DUE today, not done yet"
        if streak == 0 and h["streak"] > 0:
            status += f", STREAK BROKEN (was {h['streak']})"
        lines.append(f"- {h['name']}: streak {streak}, {status}")
    if len(lines) == 1:
        lines.append("- (no habits yet; encourage them to add one)")
    if event:
        lines.append(f"JUST HAPPENED: {event}")
    return "\n".join(lines)


def build_system_prompt(persona, user, event=None):
    return f"{PERSONAS[persona]}\n\n{RULES}\n\nHABIT STATE\n{habit_state(user, event=event)}"


# ---------- understand what the user said (plain code, no LLM) ----------

DONE = re.compile(r"\b(done|did|finished|completed|smashed|hit|crushed|logged)\b|✅|✔", re.I)
ADD = re.compile(
    r"^\s*(?:please\s+)?(?:add|track|new habit)[: ]+(?:a\s+)?(?:habit\s+)?[\"“']?"
    r"(?P<name>.+?)[\"”']?"
    r"(?:\s+(?P<sched>daily|every ?day|weekdays|weekends|(?:(?:mon|tue|wed|thu|fri|sat|sun)\w*[,\s]*(?:and\s+)?)+))?\s*$",
    re.I,
)


def _quiet(fn, *args):
    """Run a habits.py function without its CLI printing; turn sys.exit into None."""
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            return fn(*args)
        except SystemExit:
            return None


def act(user, message):
    """Apply what the message says to the state. Returns (kind, data, event_text)."""
    low = message.lower()

    m = re.search(r"\b(?:switch|change|be|use|talk to|give me)\b.*?\b(" + "|".join(ALIASES) + r")\b", low)
    if m:
        persona = ALIASES[m.group(1)]
        set_persona(user, persona)
        return "persona", persona, f"The user just switched coaches. Introduce yourself in character ({persona})."

    m = ADD.match(message)
    if m:
        sched = re.sub(r"every ?day", "daily", (m.group("sched") or "daily").strip().lower())
        sched = ",".join(re.split(r"[,\s]+(?:and\s+)?", sched)).strip(",") if "," in sched or " " in sched else sched
        name = m.group("name").strip()
        name = name[0].upper() + name[1:]
        if _quiet(habits.add_habit, user, name, sched) is None and not any(
                h["name"].lower() == name.lower() for h in habits.load(user)):
            return None, None, "The user tried to add a habit but the schedule was unclear. Ask them to rephrase."
        return "added", {"name": name}, f"They just added a new habit '{name}' ({sched})."

    if DONE.search(message):
        for h in habits.load(user):
            if h["name"].lower() in low:
                result = _quiet(habits.check_in, user, h["name"])
                habit, already = result
                if already:
                    return "already", habit, f"They claimed '{habit['name']}' again but it was already logged today."
                return "done", habit, f"They just checked in '{habit['name']}'. Streak is now {habit['streak']}."
    return None, None, None


# ---------- the only LLM call ----------

def ask_llm(system, user_message):
    from openai import OpenAI  # imported here so everything else works without the package

    client = OpenAI(base_url=BASE_URL, api_key=os.environ["NEBIUS_API_KEY"], timeout=20)
    resp = client.chat.completions.create(
        model=MODEL,
        temperature=0.9,
        max_tokens=150,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user_message},
        ],
    )
    text = resp.choices[0].message.content or ""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()  # reasoning models


def canned(persona, user, kind, data):
    lines = CANNED[persona]
    if kind in ("done", "already"):
        return lines[kind].format(name=data["name"], streak=data["streak"])
    if kind == "added":
        return lines["added"].format(name=data["name"])
    if kind == "persona":
        return lines["intro"]
    due = pending(user)
    return lines["due"].format(due=", ".join(due)) if due else lines["clear"]


def say(persona, user, message, event=None, kind=None, data=None):
    if os.environ.get("NEBIUS_API_KEY"):
        try:
            text = ask_llm(build_system_prompt(persona, user, event), message)
            if text:
                return text
        except Exception as exc:  # network, quota, bad model id... never break the chat
            print(f"[llm fallback: {type(exc).__name__}: {exc}]", file=sys.stderr)
    return canned(persona, user, kind, data)


def reply(user, message):
    """One conversational turn: update state from the message, then answer in persona."""
    kind, data, event = act(user, message)
    persona = data if kind == "persona" else get_persona(user)
    return say(persona, user, message, event, kind, data)


def nag(user):
    """Proactive check-in; run from cron to 'text' the user first."""
    persona = get_persona(user)
    return say(persona, user,
               "[SYSTEM: scheduled check-in. Message the user first about what is due "
               "today, or celebrate if everything is done.]")


# ---------- local CLI chat (the demo) ----------

def main():
    p = argparse.ArgumentParser(description="Chat with your habit coach.")
    p.add_argument("--user", default="me")
    p.add_argument("--persona", choices=PERSONAS, help="pick a coach (remembered)")
    p.add_argument("message", nargs="?", help="one-shot message; omit for interactive chat")
    p.add_argument("--nag", action="store_true", help="coach messages you first")
    args = p.parse_args()

    if args.persona:
        set_persona(args.user, args.persona)
    if args.nag:
        print(nag(args.user))
    elif args.message:
        print(reply(args.user, args.message))
    else:
        print(f"Coach: {get_persona(args.user)}. Try: add gym | done gym ✅ | switch to gran | how am i doing")
        while True:
            try:
                msg = input("you> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if msg:
                print(f"coach> {reply(args.user, msg)}\n")


if __name__ == "__main__":
    main()
