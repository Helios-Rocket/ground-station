"""Announcer: a voice for the range, and captions for the stream.

Speaks the countdown ("T minus ten seconds", "five, four, three..."), flight
events ("Liftoff!", "Sustainer apogee, seventy-nine thousand nine hundred
feet") and milestones ("The sustainer is now higher than Mt. Everest") using
the operating system's own text-to-speech, so nothing needs installing:

========  =================================================================
macOS     ``say``
Linux     ``spd-say`` (speech-dispatcher), else ``espeak-ng`` / ``espeak``
Windows   PowerShell + ``System.Speech``
========  =================================================================

Every line is also published on ``event.announce`` (``{"text", "kind",
"t_wall"}``): the livestream overlay shows it as a caption (element
``captions``), so ``engine: none`` gives you captions without a voice.

**Voice on the livestream** (``output: stream`` or ``both``, the default):
each line is also rendered to a WAV file (``announcer/NNNN.wav`` in the
session folder, so every call is recorded too) and published on
``event.announce_audio``. The overlay page plays it, so with the OBS Browser
Source's *Control audio via OBS* (set by Setup scene) the voice is part of
the stream, without capturing the laptop's audio. ``speakers`` / ``both``
also speak through the laptop speakers for the range.

**Delivery.** Lines can mark a *punch word* (``*liftoff*``: higher pitch +
emphasis) and a dramatic pause (``|``). Each kind of line has an energy (the
liftoff call is all-out, alerts stay calm, the countdown builds from ten to
one); ``excitement`` scales all of it (0 = flat, 1 = default, 2 = hype). On
macOS this becomes ``say``'s embedded commands (``[[pbas]]``, ``[[rate]]``,
``[[emph]]``, ``[[slnc]]``); espeak and Windows get SSML. Captions show the
plain text.

**Voice.** ``voice`` is a voice name (``Karen``) or a locale (``en_AU``: the
best installed voice for it, Premium/Enhanced first). Change it live with the
``set_voice`` command (the Stream panel's voice picker).

**Never behind the flight.** Lines wait in a priority queue, not a FIFO.
The countdown, liftoff, separation, ignition, apogee and critical alerts
jump ahead, and each kind of line has a freshness limit (:data:`LINE_RULES`:
a milestone is worth saying for 3 s, a liftoff call for 4 s, an alert for 30 s).
While more lines are waiting, the voice speaks faster. Until stage separation
the stack is one rocket, so a milestone or burnout is called once ("Helios is
now faster than a rifle bullet!"), not for both stages. The stream voice is
rendered by its own worker, so it never waits for the laptop speakers, and
the overlay page applies the same priorities and limits when it plays it.

Commands: ``say`` (text, may use ``*word*`` and ``|``), ``mute``, ``unmute``,
``test``, ``set_voice`` (voice), ``set_excitement`` (value), ``voices``
(republish the list of installed voices).
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal
from xml.sax.saxutils import escape as xml_escape

from pydantic import BaseModel

from ..core.messages import Message
from ..core.plugin import Plugin, State, register_plugin

#: Spoken lines per flight event. Fields: {vehicle} {Vehicle} {alt} {speed} {label} {mission}.
#: ``*word*`` = punch word (pitch up + emphasis), ``|`` = dramatic pause.
DEFAULT_LINES: dict[str, str] = {
    "liftoff": "And | *liftoff*! | We have liftoff of {mission}!",
    "mach1": "{Vehicle} is *supersonic*!",
    "max_q": "{Vehicle} through *max Q*.",
    "burnout": "{Vehicle} burnout.",
    "separation": "*Stage separation* confirmed!",
    "ignition": "Sustainer *ignition*! | The second stage is lit!",
    "burnout2": "Sustainer burnout. | Coasting to apogee.",
    "apogee": "{Vehicle} apogee! | *{alt}*!",
    "main": "{Vehicle} *main parachute* is out.",
    "landing": "{Vehicle} has *landed*. | Welcome home!",
}

#: How fired up each flight event is called (0 = calm .. 1 = all-out), before ``excitement``.
EVENT_ENERGY: dict[str, float] = {
    "liftoff": 1.0, "mach1": 0.8, "max_q": 0.5, "burnout": 0.4, "separation": 0.8,
    "ignition": 0.9, "burnout2": 0.5, "apogee": 0.9, "main": 0.5, "landing": 0.6,
}
#: (priority, freshness limit in s) per kind of line; flight events use EVENT_RULES.
#: Higher priority is spoken first; a line older than its limit is dropped, not said late.
LINE_RULES: dict[str, tuple[int, float]] = {
    "countdown": (100, 0.8), "hold": (95, 5.0), "alert_crit": (88, 30.0), "link": (75, 5.0),
    "poll": (70, 15.0), "manual": (65, 15.0), "alert": (60, 30.0), "milestone": (30, 3.0),
}
EVENT_RULES: dict[str, tuple[int, float]] = {
    "liftoff": (98, 4.0), "separation": (90, 5.0), "ignition": (90, 5.0), "apogee": (85, 8.0),
    "landing": (80, 15.0), "main": (80, 10.0), "burnout2": (60, 5.0), "burnout": (55, 4.0),
    "mach1": (50, 4.0), "max_q": (45, 4.0),
}
#: Events that belong to the whole stack until stage separation (called once, not per stage).
STACK_EVENTS = ("burnout", "mach1", "max_q")


@dataclass
class Line:
    """One queued announcement."""

    t: float  # when it was announced (epoch s)
    kind: str
    text: str  # may contain *punch* and |
    energy: float
    priority: int = 50
    max_age: float = 10.0


class LineQueue:
    """Priority queue with freshness limits: :meth:`get` returns the most important line
    that is still fresh (oldest first among equals) and silently drops stale ones."""

    def __init__(self, maxsize: int = 50):
        self.maxsize = maxsize
        self.items: list[Line] = []
        self.dropped = 0
        self._cv = threading.Condition()

    def put(self, line: Line) -> None:
        with self._cv:
            self.items.append(line)
            if len(self.items) > self.maxsize:  # full: lose the least important, oldest
                self.items.remove(min(self.items, key=lambda x: (x.priority, -x.t)))
                self.dropped += 1
            self._cv.notify()

    def get(self, timeout: float = 0.2, now: float | None = None) -> tuple[Line | None, int]:
        """(next line or None, how many lines are still waiting after it)."""
        with self._cv:
            if not self.items:
                self._cv.wait(timeout)
            now = time.time() if now is None else now
            fresh = [x for x in self.items if now - x.t <= x.max_age]
            self.dropped += len(self.items) - len(fresh)
            if not fresh:
                self.items = []
                return None, 0
            best = max(fresh, key=lambda x: (x.priority, -x.t))
            fresh.remove(best)
            self.items = fresh
            return best, len(fresh)

    def clear(self) -> int:
        """Forget every waiting line; returns how many."""
        with self._cv:
            n, self.items = len(self.items), []
            return n

    def __len__(self) -> int:
        return len(self.items)


#: Energy for other kinds of line.
KIND_ENERGY: dict[str, float] = {
    "milestone": 0.7, "manual": 0.5, "hold": 0.3, "poll": 0.25, "alert": 0.0, "link": 0.3,
    "countdown": 0.3,
}
#: Countdown calls: seconds before T-0 -> line ("{n}" is the number in words).
DEFAULT_COUNTDOWN: dict[int, str] = {
    600: "T minus ten minutes.", 300: "T minus five minutes.", 120: "T minus two minutes.",
    60: "T minus *one minute*.", 30: "T minus *thirty seconds*.", 10: "T minus *ten*.",
    9: "*nine*", 8: "*eight*", 7: "*seven*", 6: "*six*", 5: "*five*", 4: "*four*",
    3: "*three*", 2: "*two*", 1: "*one*",
}


def countdown_energy(seconds: int) -> float:
    """The count builds: calm minutes, rising through the last ten seconds."""
    if seconds > 10:
        return 0.2 if seconds > 60 else 0.4
    return 0.45 + 0.055 * (10 - seconds)


# ------------------------------------------------------------------ delivery
_PUNCH = re.compile(r"\*([^*]+)\*")


def plain(text: str) -> str:
    """Caption text: delivery marks removed."""
    return re.sub(r"\s+", " ", _PUNCH.sub(r"\1", text).replace("|", " ")).strip()


def say_markup(text: str, energy: float, rush: bool = False) -> str:
    """``*punch*`` / ``|`` + energy -> macOS ``say`` embedded commands.

    Measured on the built-in voices: relative ``pbas`` (pitch) and ``rate`` work,
    as do ``emph`` and ``slnc``; ``pmod`` does not, so inflection comes from
    lifting the punch words above the line."""
    e = max(0.0, min(2.0, energy))
    if e <= 0 and not rush and "*" not in text and "|" not in text:
        return text
    lift = round(3 + 4 * e)
    body = _PUNCH.sub(lambda m: f"[[pbas +{lift}]] [[emph +]] {m.group(1)} [[emph -]] [[pbas -{lift}]]",
                      text)
    body = body.replace("|", f"[[slnc {round(60 if rush else 120 + 160 * e)}]]")
    rate = round(45 * e) + (50 if rush else 0)
    pre = (f"[[rate +{rate}]] " if rate else "") + (f"[[pbas +{round(3 * e)}]] " if e > 0 else "")
    return re.sub(r"\s+", " ", pre + body).strip()


def ssml_markup(text: str, energy: float, lang: str = "en-US", rush: bool = False) -> str:
    """The same delivery as SSML (espeak-ng ``-m``, Windows ``SpeakSsml``)."""
    e = max(0.0, min(2.0, energy))
    parts = []
    for i, chunk in enumerate(_PUNCH.split(text)):
        chunk = xml_escape(chunk)
        if i % 2:
            parts.append(f'<emphasis level="strong"><prosody pitch="+{round(15 + 20 * e)}%">'
                         f"{chunk}</prosody></emphasis>")
        else:
            parts.append(chunk.replace("|", f'<break time="{round(60 if rush else 120 + 160 * e)}ms"/>'))
    body = "".join(parts)
    return (f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="{lang}">'
            f'<prosody rate="+{round(25 * e) + (30 if rush else 0)}%" pitch="+{round(8 * e)}%">'
            f"{body}</prosody></speak>")


def _marked(text: str, energy: float, rush: bool = False) -> bool:
    return energy > 0 or rush or "*" in text or "|" in text


# --------------------------------------------------------------------- voices
@lru_cache(maxsize=8)
def list_voices(engine: str = "auto") -> tuple[tuple[str, str], ...]:
    """Installed voices as (name, locale), e.g. ("Karen", "en_AU"); empty if unknown."""
    engine = _resolve(engine)
    try:
        if engine == "say":
            out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=10).stdout
            rows = (re.match(r"^(.+?)\s+([a-z]{2,3}_[A-Z0-9]{2,3})\s+#", ln) for ln in out.splitlines())
            return tuple((m.group(1).strip(), m.group(2)) for m in rows if m)
        if engine in ("espeak", "espeak-ng"):
            out = subprocess.run([engine, "--voices"], capture_output=True, text=True, timeout=10).stdout
            vs = []
            for ln in out.splitlines()[1:]:
                f = ln.split()
                if len(f) >= 4:
                    vs.append((f[1], f[1].replace("-", "_")))
            return tuple(vs)
        if engine == "powershell":
            cmd = ("Add-Type -AssemblyName System.Speech;"
                   "(New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices()|"
                   "%{$_.VoiceInfo.Name+'|'+$_.VoiceInfo.Culture.Name}")
            out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True,
                                 text=True, timeout=20).stdout
            return tuple((a, b.replace("-", "_")) for a, _, b in
                         (ln.strip().partition("|") for ln in out.splitlines()) if a)
    except (OSError, subprocess.SubprocessError):
        pass
    return ()


#: Novelty macOS voices: never picked for a locale.
_NOVELTY = {"Albert", "Bad News", "Bahh", "Bells", "Boing", "Bubbles", "Cellos", "Wobble", "Good News",
            "Jester", "Organ", "Superstar", "Trinoids", "Whisper", "Zarvox", "Fred", "Junior",
            "Ralph", "Kathy"}


def pick_voice(want: str, voices: tuple[tuple[str, str], ...] | list[tuple[str, str]]) -> str:
    """A voice name for ``want``: an installed name as is, or the best voice for a
    locale (``en_AU``, ``en-au``): Premium, then Enhanced, then the rest. "" = default."""
    if not want:
        return ""
    names = [n for n, _ in voices]
    if want in names:
        return want
    loc = want.replace("-", "_").lower()
    if not re.fullmatch(r"[a-z]{2,3}_[a-z0-9]{2,3}", loc):
        return want  # a name we could not list: let the engine try it
    cands = [n for n, lc in voices if lc.lower() == loc and n.split(" (")[0] not in _NOVELTY]

    def rank(n: str) -> tuple[int, str]:
        return (0 if "Premium" in n else 1 if "Enhanced" in n else 2, n)

    return sorted(cands, key=rank)[0] if cands else ""

_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
         "fourteen fifteen sixteen seventeen eighteen nineteen").split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def words(n: int) -> str:
    """Integer to English words (0..999,999); TTS engines read digits unevenly."""
    n = int(n)
    if n < 0:
        return "minus " + words(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else "-" + _ONES[n % 10])
    if n < 1000:
        return _ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " " + words(n % 100))
    if n < 1_000_000:
        return words(n // 1000) + " thousand" + ("" if n % 1000 == 0 else " " + words(n % 1000))
    return str(n)


def spoken_alt(m: float | None, units: str) -> str:
    """Altitude as a speakable phrase, rounded the way a person would say it."""
    if m is None:
        return "altitude unknown"
    if units == "metric":
        v = round(m / 10) * 10 if m < 10_000 else round(m / 100) * 100
        return f"{words(v)} metres"
    ft = m / 0.3048
    v = round(ft / 10) * 10 if ft < 10_000 else round(ft / 100) * 100
    return f"{words(v)} feet"


def spoken_speed(mps: float | None, units: str) -> str:
    if mps is None:
        return "speed unknown"
    if units == "metric":
        return f"{words(round(mps))} metres per second"
    return f"{words(round(mps * 2.236936 / 10) * 10)} miles per hour"


#: Set (by the test suite) to keep the real OS voices quiet; ``command`` engines still run.
SILENT = bool(os.environ.get("HELIOS_SILENT"))


def _resolve(engine: str) -> str:
    if engine != "auto":
        return engine
    system = platform.system()
    if system == "Darwin":
        return "say"
    if system == "Windows":
        return "powershell"
    return next((e for e in ("spd-say", "espeak-ng", "espeak") if shutil.which(e)), "none")


def _espeak(engine: str, text: str, voice: str, rate: int, energy: float, rush: bool = False) -> list[str]:
    head = [engine, *(["-v", voice] if voice else []), *(["-s", str(rate)] if rate else [])]
    if _marked(text, energy, rush):
        return [*head, "-m", ssml_markup(text, energy, rush=rush)]
    return [*head, text]


def _powershell(text: str, voice: str, rate: int, energy: float, path: str | None,
                rush: bool = False) -> list[str]:
    def q(x: str) -> str:
        return x.replace("'", "''")

    sel = f"$s.SelectVoice('{q(voice)}');" if voice else ""
    r = f"$s.Rate={max(-10, min(10, (rate - 175) // 20))};" if rate else ""
    out = f"$s.SetOutputToWaveFile('{q(path)}');" if path else ""
    if _marked(text, energy, rush):
        speak = f"$s.SpeakSsml('{q(ssml_markup(text, energy, rush=rush))}');"
    else:
        speak = f"$s.Speak('{q(text)}');"
    return ["powershell", "-NoProfile", "-Command",
            "Add-Type -AssemblyName System.Speech;"
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            f"{sel}{r}{out}{speak}$s.Dispose()"]


def render_command(engine: str, text: str, path: str, voice: str = "", rate: int = 0,
                   custom: list[str] | None = None, energy: float = 0.0,
                   rush: bool = False) -> list[str] | None:
    """The argv that writes ``text`` as speech to the WAV file ``path``, or None if unavailable.

    ``text`` may use ``*punch*`` and ``|`` (see :func:`say_markup`). ``custom`` (engine
    ``command``) may use ``{text}`` (plain text) and ``{file}``."""
    if engine == "none":
        return None
    if engine == "command":
        if not custom or not any("{file}" in a for a in custom):
            return None
        return [a.replace("{text}", plain(text)).replace("{file}", path) for a in custom]
    engine = _resolve(engine)
    if engine == "spd-say":  # speech-dispatcher cannot write files: use espeak if present
        engine = next((e for e in ("espeak-ng", "espeak") if shutil.which(e)), "none")
    if engine == "say":
        return ["say", *(["-v", voice] if voice else []), *(["-r", str(rate)] if rate else []),
                "--file-format=WAVE", "--data-format=LEI16@22050", "-o", path,
                say_markup(text, energy, rush)]
    if engine in ("espeak", "espeak-ng"):
        argv = _espeak(engine, text, voice, rate, energy, rush)
        return [*argv[:-1], "-w", path, argv[-1]]
    if engine == "powershell":
        return _powershell(text, voice, rate, energy, path, rush)
    return None


def engine_command(engine: str, text: str, voice: str = "", rate: int = 0,
                   custom: list[str] | None = None, energy: float = 0.0,
                   rush: bool = False) -> list[str] | None:
    """The argv that speaks ``text`` (blocking until done), or None if unavailable."""
    if engine == "none":
        return None
    if engine == "command":
        return [a.replace("{text}", plain(text)) for a in (custom or [])] or None
    engine = _resolve(engine)
    if engine == "say":
        return ["say", *(["-v", voice] if voice else []), *(["-r", str(rate)] if rate else []),
                say_markup(text, energy, rush)]
    if engine == "spd-say":
        return ["spd-say", "-w", *(["-o", voice] if voice else []),
                *(["-r", str(max(-100, min(100, rate - 175)))] if rate else []), plain(text)]
    if engine in ("espeak", "espeak-ng"):
        return _espeak(engine, text, voice, rate, energy, rush)
    if engine == "powershell":
        return _powershell(text, voice, rate, energy, None, rush)
    return None


class AnnouncerOptions(BaseModel):
    #: auto (OS default), say, spd-say, espeak, espeak-ng, powershell, command, none (captions only).
    engine: Literal["auto", "say", "spd-say", "espeak", "espeak-ng", "powershell", "command", "none"] = "auto"
    #: For engine: command, e.g. ["piper-say", "{text}"].
    command: list[str] = []
    #: For engine: command, writing a WAV for the stream, e.g.
    #: ["piper", "--output_file", "{file}", "--text", "{text}"].
    render: list[str] = []
    #: Where the voice goes: the laptop ``speakers``, the livestream (``stream``, played
    #: by the overlay page into OBS), or ``both``.
    output: Literal["speakers", "stream", "both"] = "both"
    #: Voice name (``Karen``) or locale (``en_AU``: best installed voice for it). "" = default.
    voice: str = ""
    #: How fired up the delivery is: 0 = flat, 1 = default, 2 = hype.
    excitement: float = 1.0
    #: Words per minute (0 = engine default).
    rate: int = 0
    units: Literal["imperial", "metric"] = "imperial"
    countdown: bool = True
    countdown_lines: dict[int, str] = DEFAULT_COUNTDOWN
    #: Speak countdown calls this early, to cover the engine's start-up delay.
    lead_s: float = 0.25
    events: bool = True
    event_lines: dict[str, str] = DEFAULT_LINES
    #: Which stage's events to speak (separation is spoken once whatever this says).
    vehicles: list[str] = ["sustainer", "booster"]
    milestones: bool = True
    holds: bool = True
    #: Voice the Go/No-Go poll (``gonogo`` plugin).
    polls: bool = True
    #: Speak ``event.alert`` messages (e.g. disk space, battery from the ``system`` plugin).
    alerts: bool = True
    #: In flight, say "<stage> signal lost" when its telemetry goes stale, and "signal back".
    link_alerts: bool = True
    #: How long the altitude must stay stale before "signal lost" is said.
    link_lost_s: float = 2.0
    #: Freshness limit for countdown calls (s): a call this late is skipped.
    max_late_s: float = 0.8
    #: Freshness limit for lines of a kind not in LINE_RULES (s).
    max_age_s: float = 12.0
    #: Speak faster while more lines are waiting.
    rush: bool = True
    muted: bool = False


@register_plugin("announcer")
class Announcer(Plugin):
    """Speaks the countdown, flight events and milestones; publishes ``event.announce`` captions."""

    Options = AnnouncerOptions
    publishes = ("event.announce", "announcer.<name>")

    def on_start(self) -> None:
        self.q = LineQueue()  # laptop speakers
        self.rq = LineQueue()  # stream renders (own worker: never waits for the speakers)
        self._separated = False
        self._stack_said: set[str] = set()
        self.spoken: list[str] = []  # history, for tests and the status panel
        self.muted = self.opts.muted
        self._mode: str | None = None
        self._last_t: float | None = None
        self._said_events: set[tuple[str, str]] = set()
        self._flying: set[str] = set()
        self._stale_since: dict[str, float] = {}
        self._lost: set[str] = set()
        self._proc: subprocess.Popen[bytes] | None = None
        o = self.opts
        real = o.engine != "command"
        probe = engine_command(o.engine, "x", custom=o.command)
        self.speakers = (o.output in ("speakers", "both") and bool(probe)
                         and shutil.which(probe[0]) is not None and not (SILENT and real))
        rprobe = render_command(o.engine, "x", "x.wav", custom=o.render or o.command)
        self.streams = (o.output in ("stream", "both") and bool(rprobe)
                        and shutil.which(rprobe[0]) is not None and not (SILENT and real))
        self.voiced = self.speakers or self.streams
        self.excitement = o.excitement
        self.voices: list[tuple[str, str]] = list(list_voices(o.engine)) if self.voiced else []
        self.voice = pick_voice(o.voice, self.voices)
        if o.voice and not self.voice and self.voiced:
            self.log.warning("no installed voice for %r: using the default voice", o.voice)
        self.audio_dir = self.ctx.session_dir / "announcer"
        self._n_audio = 0
        if o.engine not in ("none", "auto") and not self.voiced and not SILENT:
            self.log.warning("speech engine %r not found: captions only", o.engine)
        self.subscribe("event.flight", "event.milestone", "event.poll", "event.alert", "mission.*",
                       "vehicle.*", handler=self._on_msgs, maxsize=20_000)
        self.accept_commands()
        where = " + ".join(w for w, on in (("speakers", self.speakers), ("stream", self.streams)) if on)
        self.set_state(State.OK, f"voice ({where}) + captions" if self.voiced else "captions only")
        self._publish_status()
        self._render_thr: threading.Thread | None = None
        if self.streams:
            self._render_thr = threading.Thread(target=self._render_loop, name=f"{self.name}-render",
                                                daemon=True)
            self._render_thr.start()

    def on_stop(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.kill()

    # --------------------------------------------------------------- commands
    def _publish_status(self, last: str | None = None, kind: str | None = None) -> None:
        self.publish("announcer", {"last": last, "kind": kind, "muted": self.muted, "voiced": self.voiced,
                                   "voice": self.voice, "voices": [list(v) for v in self.voices],
                                   "excitement": self.excitement})

    def handle_command(self, cmd: dict[str, Any]) -> None:
        c = cmd.get("cmd")
        if c == "say":
            self.announce(str(cmd.get("text", "")), "manual")
        elif c == "mute":
            self.muted = True
        elif c == "unmute":
            self.muted = False
        elif c == "test":
            self.announce(f"This is the {self._mission()} ground station. | Stand by for *liftoff*!",
                          "manual", energy=0.9)
        elif c == "set_voice":
            want = str(cmd.get("voice") or "")
            self.voice = pick_voice(want, self.voices)
            self.log.info("announcer voice: %s", self.voice or "default")
        elif c == "set_excitement":
            self.excitement = max(0.0, min(2.0, float(cmd.get("value", 1.0))))
        elif c == "voices":
            pass
        else:
            raise ValueError(f"unknown command {c!r}")
        self._publish_status()

    # ----------------------------------------------------------------- inputs
    def _mission(self) -> str:
        return str(getattr(self.ctx.station, "mission_name", "") or "the rocket").title()

    def _on_msgs(self, msgs: list[Message]) -> None:
        for m in msgs:
            d = m.data if isinstance(m.data, dict) else {}
            if m.topic == "event.flight":
                self._on_event(d)
            elif m.topic == "event.milestone":
                if self.opts.milestones and d.get("label"):
                    v = str(d.get("vehicle") or "").title()
                    if v and self._stacked():  # one rocket until separation: say it once
                        if d["label"] in self._stack_said:
                            continue
                        self._stack_said.add(d["label"])
                        v = self._mission()
                    self.announce(f"{v} {_lower_first(d['label'])}!" if v else f"*{d['label']}*!",
                                  "milestone")
            elif m.topic == "event.alert":
                if self.opts.alerts and d.get("text"):
                    crit = d.get("level") == "crit"
                    self.announce(("Warning. " if crit else "") + str(d["text"]),
                                  "alert_crit" if crit else "alert")
            elif m.topic == "event.poll":
                if self.opts.polls and d.get("say"):
                    go = d.get("kind") == "result" and d.get("status") == "go"
                    self.announce(str(d["say"]), "poll", energy=0.8 if go else None)
            elif m.topic.startswith("mission."):
                self._on_mission(d)
            elif m.topic.startswith("vehicle."):
                self._on_vehicle(m.topic.partition(".")[2], d)

    def _on_vehicle(self, v: str, d: dict[str, Any], now: float | None = None) -> None:
        """Link alerts: a flying stage whose altitude went stale has lost its signal."""
        if not self.opts.link_alerts or v not in self._flying or v not in self.opts.vehicles:
            return
        now = time.time() if now is None else now
        stale = "alt_agl" in (d.get("stale") or ()) or d.get("alt_agl") is None
        if stale:
            since = self._stale_since.setdefault(v, now)
            if v not in self._lost and now - since >= self.opts.link_lost_s:
                self._lost.add(v)
                self.announce(f"{v.title()} signal lost.", "link")
        else:
            self._stale_since.pop(v, None)
            if v in self._lost:
                self._lost.discard(v)
                self.announce(f"{v.title()} signal *back*.", "link", energy=0.5)

    def _stacked(self) -> bool:
        """Flying and not yet separated: both stages are one rocket."""
        return bool(self._flying) and not self._separated

    def _on_event(self, ev: dict[str, Any]) -> None:
        name, v = str(ev.get("event", "")), str(ev.get("vehicle", ""))
        stack = name in STACK_EVENTS and self._stacked()
        if name == "separation":
            self._separated = True
        if name == "liftoff":
            self._flying.add(v)
        elif name == "landing":
            self._flying.discard(v)
            self._lost.discard(v)
            self._stale_since.pop(v, None)
        if not self.opts.events or name not in self.opts.event_lines:
            return
        once = name in ("liftoff", "separation", "ignition", "burnout2") or stack
        key = (name, "" if once else v)
        if key in self._said_events or (not once and v not in self.opts.vehicles):
            return
        self._said_events.add(key)
        u = self.opts.units
        who = self._mission() if stack else (v.title() or "Rocket")
        text = self.opts.event_lines[name].format(
            vehicle=v, Vehicle=who, label=ev.get("label", name), mission=self._mission(),
            alt=spoken_alt(ev.get("alt_agl"), u), speed=spoken_speed(ev.get("speed"), u))
        self.announce(text, "event", energy=EVENT_ENERGY.get(name, 0.5),
                      rule=EVENT_RULES.get(name))

    def _on_mission(self, d: dict[str, Any]) -> None:
        mode, t = d.get("mode"), d.get("t_plus")
        if mode != self._mode:
            if self.opts.holds and self._mode == "countdown" and mode == "hold":
                self.announce("Hold, hold, hold.", "hold")
            elif self.opts.holds and self._mode == "hold" and mode == "countdown":
                self.announce("Count resumed.", "hold")
            if mode == "idle" and not d.get("events"):
                self.flush()
                self._said_events.clear()
                self._stack_said.clear()
                self._separated = False
                self._flying.clear()
                self._lost.clear()
                self._stale_since.clear()
            self._mode = mode
        if mode == "countdown" and self.opts.countdown and isinstance(t, (int, float)):
            t_eff = t + self.opts.lead_s
            if self._last_t is not None and self._last_t < t_eff:
                for s, line in sorted(self.opts.countdown_lines.items(), reverse=True):
                    if self._last_t < -s <= t_eff:
                        self.announce(line, "countdown", energy=countdown_energy(s))
            self._last_t = t_eff
        else:
            self._last_t = None

    # ----------------------------------------------------------------- output
    def announce(self, text: str, kind: str = "manual", energy: float | None = None,
                 rule: tuple[int, float] | None = None) -> None:
        """Speak + caption ``text`` (``*punch*`` and ``|`` allowed; captions get it plain).

        ``rule`` = (priority, freshness limit s); default from :data:`LINE_RULES`."""
        text = text.strip()
        shown = plain(text)
        if not shown:
            return
        now = time.time()
        self.spoken.append(shown)
        del self.spoken[:-100]
        caption_kind = "alert" if kind == "alert_crit" else kind
        self.bus.publish("event.announce", {"text": shown, "kind": caption_kind, "t_wall": now},
                         source=self.name)
        self._publish_status(shown, caption_kind)
        self.mark_data()
        self.count("lines")
        if self.voiced and not self.muted:
            prio, age = rule or LINE_RULES.get(kind, (50, self.opts.max_age_s))
            if kind == "countdown":
                age = self.opts.max_late_s
            e = KIND_ENERGY.get(caption_kind, 0.5) if energy is None else energy
            for q, on in ((self.q, self.speakers), (self.rq, self.streams)):
                if on:
                    q.put(Line(now, caption_kind, text, e, prio, age))

    def flush(self) -> None:
        """The flight was recycled (restart, sim jump, scrub): stop talking about the old one.

        Drops waiting lines, cuts off the line being spoken, and tells the overlay page
        (``event.announce_flush``) to drop its clips too."""
        n = self.q.clear() + self.rq.clear()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.kill()
            n += 1
        self._flushed_at = time.time()
        self.bus.publish("event.announce_flush", {"t_wall": self._flushed_at}, source=self.name)
        if n:
            self.count("flushed", n)

    def _flags(self) -> int:
        return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

    def run(self) -> None:
        """Laptop speakers: one line at a time, most important fresh line first."""
        o = self.opts
        while not self.stopping:
            line, waiting = self.q.get(timeout=0.2)
            self.status.counters["dropped"] = self.q.dropped + self.rq.dropped
            if line is None:
                continue
            argv = engine_command(o.engine, line.text, self.voice, o.rate, o.command,
                                  line.energy * self.excitement, rush=o.rush and waiting > 0)
            if not argv:
                continue
            try:
                self._proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                              creationflags=self._flags())
                while self._proc.poll() is None:
                    if self.sleep(0.05):
                        self._proc.kill()
                        return
            except OSError as e:
                self.log.warning("speech failed: %s", e)
                self.count("errors")
            finally:
                self._proc = None

    def _render_loop(self) -> None:
        """Stream voice: render each line as soon as it is announced (own worker)."""
        while not self.stopping:
            line, waiting = self.rq.get(timeout=0.2)
            if line is not None:
                self._render(line, rush=self.opts.rush and waiting > 0)

    def _render(self, line: Line, rush: bool = False) -> None:
        """Speech -> WAV in the session folder, then ``event.announce_audio`` for the stream."""
        o = self.opts
        self.audio_dir.mkdir(parents=True, exist_ok=True)
        self._n_audio += 1
        path = self.audio_dir / f"{self._n_audio:04d}.wav"
        argv = render_command(o.engine, line.text, str(path), self.voice, o.rate, o.render or o.command,
                              line.energy * self.excitement, rush=rush)
        if not argv:
            return
        try:
            subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=self._flags(), timeout=20, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            self.log.warning("rendering speech for the stream failed: %s", e)
            self.count("errors")
            return
        if not path.is_file() or path.stat().st_size < 100:
            self.count("errors")
            return
        if line.t < getattr(self, "_flushed_at", 0.0):
            return  # recycled while rendering
        self.count("stream_lines")
        self.bus.publish("event.announce_audio", {
            "id": self._n_audio, "file": str(path), "text": plain(line.text), "kind": line.kind,
            "t_wall": line.t, "priority": line.priority, "max_age": line.max_age}, source=self.name)


def _lower_first(s: str) -> str:
    """'Higher than Mt. Everest' -> 'is now higher than Mt. Everest' style joining."""
    head = s[:1].lower() + s[1:]
    if head.startswith(("higher", "faster", "above")):
        return f"is now *{head}*"
    return f"passes *{s}*"
