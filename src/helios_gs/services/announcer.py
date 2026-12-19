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

Lines are queued and spoken one at a time. Countdown calls are dropped if
they would be late (``max_late_s``), other lines once they are older than
``max_age_s``, so the voice never falls behind the flight.

Commands: ``say`` (text, may use ``*word*`` and ``|``), ``mute``, ``unmute``,
``test``, ``set_voice`` (voice), ``set_excitement`` (value), ``voices``
(republish the list of installed voices).
"""

from __future__ import annotations

import os
import platform
import queue
import re
import shutil
import subprocess
import time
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


def say_markup(text: str, energy: float) -> str:
    """``*punch*`` / ``|`` + energy -> macOS ``say`` embedded commands.

    Measured on the built-in voices: relative ``pbas`` (pitch) and ``rate`` work,
    as do ``emph`` and ``slnc``; ``pmod`` does not, so inflection comes from
    lifting the punch words above the line."""
    e = max(0.0, min(2.0, energy))
    if e <= 0 and "*" not in text and "|" not in text:
        return text
    lift = round(3 + 4 * e)
    body = _PUNCH.sub(lambda m: f"[[pbas +{lift}]] [[emph +]] {m.group(1)} [[emph -]] [[pbas -{lift}]]",
                      text)
    body = body.replace("|", f"[[slnc {round(120 + 160 * e)}]]")
    pre = f"[[rate +{round(45 * e)}]] [[pbas +{round(3 * e)}]] " if e > 0 else ""
    return re.sub(r"\s+", " ", pre + body).strip()


def ssml_markup(text: str, energy: float, lang: str = "en-US") -> str:
    """The same delivery as SSML (espeak-ng ``-m``, Windows ``SpeakSsml``)."""
    e = max(0.0, min(2.0, energy))
    parts = []
    for i, chunk in enumerate(_PUNCH.split(text)):
        chunk = xml_escape(chunk)
        if i % 2:
            parts.append(f'<emphasis level="strong"><prosody pitch="+{round(15 + 20 * e)}%">'
                         f"{chunk}</prosody></emphasis>")
        else:
            parts.append(chunk.replace("|", f'<break time="{round(120 + 160 * e)}ms"/>'))
    body = "".join(parts)
    return (f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="{lang}">'
            f'<prosody rate="+{round(25 * e)}%" pitch="+{round(8 * e)}%">{body}</prosody></speak>')


def _marked(text: str, energy: float) -> bool:
    return energy > 0 or "*" in text or "|" in text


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


def _espeak(engine: str, text: str, voice: str, rate: int, energy: float) -> list[str]:
    head = [engine, *(["-v", voice] if voice else []), *(["-s", str(rate)] if rate else [])]
    if _marked(text, energy):
        return [*head, "-m", ssml_markup(text, energy)]
    return [*head, text]


def _powershell(text: str, voice: str, rate: int, energy: float, path: str | None) -> list[str]:
    def q(x: str) -> str:
        return x.replace("'", "''")

    sel = f"$s.SelectVoice('{q(voice)}');" if voice else ""
    r = f"$s.Rate={max(-10, min(10, (rate - 175) // 20))};" if rate else ""
    out = f"$s.SetOutputToWaveFile('{q(path)}');" if path else ""
    if _marked(text, energy):
        speak = f"$s.SpeakSsml('{q(ssml_markup(text, energy))}');"
    else:
        speak = f"$s.Speak('{q(text)}');"
    return ["powershell", "-NoProfile", "-Command",
            "Add-Type -AssemblyName System.Speech;"
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            f"{sel}{r}{out}{speak}$s.Dispose()"]


def render_command(engine: str, text: str, path: str, voice: str = "", rate: int = 0,
                   custom: list[str] | None = None, energy: float = 0.0) -> list[str] | None:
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
                "--file-format=WAVE", "--data-format=LEI16@22050", "-o", path, say_markup(text, energy)]
    if engine in ("espeak", "espeak-ng"):
        argv = _espeak(engine, text, voice, rate, energy)
        return [*argv[:-1], "-w", path, argv[-1]]
    if engine == "powershell":
        return _powershell(text, voice, rate, energy, path)
    return None


def engine_command(engine: str, text: str, voice: str = "", rate: int = 0,
                   custom: list[str] | None = None, energy: float = 0.0) -> list[str] | None:
    """The argv that speaks ``text`` (blocking until done), or None if unavailable."""
    if engine == "none":
        return None
    if engine == "command":
        return [a.replace("{text}", plain(text)) for a in (custom or [])] or None
    engine = _resolve(engine)
    if engine == "say":
        return ["say", *(["-v", voice] if voice else []), *(["-r", str(rate)] if rate else []),
                say_markup(text, energy)]
    if engine == "spd-say":
        return ["spd-say", "-w", *(["-o", voice] if voice else []),
                *(["-r", str(max(-100, min(100, rate - 175)))] if rate else []), plain(text)]
    if engine in ("espeak", "espeak-ng"):
        return _espeak(engine, text, voice, rate, energy)
    if engine == "powershell":
        return _powershell(text, voice, rate, energy, None)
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
    max_late_s: float = 0.8
    max_age_s: float = 12.0
    muted: bool = False


@register_plugin("announcer")
class Announcer(Plugin):
    """Speaks the countdown, flight events and milestones; publishes ``event.announce`` captions."""

    Options = AnnouncerOptions
    publishes = ("event.announce", "announcer.<name>")

    def on_start(self) -> None:
        self.q: queue.Queue[tuple[float, str, str, float]] = queue.Queue(maxsize=50)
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
                    self.announce(f"{v} {_lower_first(d['label'])}!" if v else f"*{d['label']}*!",
                                  "milestone")
            elif m.topic == "event.alert":
                if self.opts.alerts and d.get("text"):
                    self.announce(("Warning. " if d.get("level") == "crit" else "") + str(d["text"]), "alert")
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

    def _on_event(self, ev: dict[str, Any]) -> None:
        name, v = str(ev.get("event", "")), str(ev.get("vehicle", ""))
        if name == "liftoff":
            self._flying.add(v)
        elif name == "landing":
            self._flying.discard(v)
            self._lost.discard(v)
            self._stale_since.pop(v, None)
        if not self.opts.events or name not in self.opts.event_lines:
            return
        once = name in ("liftoff", "separation", "ignition", "burnout2")
        key = (name, "" if once else v)
        if key in self._said_events or (not once and v not in self.opts.vehicles):
            return
        self._said_events.add(key)
        u = self.opts.units
        text = self.opts.event_lines[name].format(
            vehicle=v, Vehicle=v.title() or "Rocket", label=ev.get("label", name), mission=self._mission(),
            alt=spoken_alt(ev.get("alt_agl"), u), speed=spoken_speed(ev.get("speed"), u))
        self.announce(text, "event", energy=EVENT_ENERGY.get(name, 0.5))

    def _on_mission(self, d: dict[str, Any]) -> None:
        mode, t = d.get("mode"), d.get("t_plus")
        if mode != self._mode:
            if self.opts.holds and self._mode == "countdown" and mode == "hold":
                self.announce("Hold, hold, hold.", "hold")
            elif self.opts.holds and self._mode == "hold" and mode == "countdown":
                self.announce("Count resumed.", "hold")
            if mode == "idle" and not d.get("events"):
                self._said_events.clear()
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
    def announce(self, text: str, kind: str = "manual", energy: float | None = None) -> None:
        """Speak + caption ``text`` (``*punch*`` and ``|`` allowed; captions get it plain)."""
        text = text.strip()
        shown = plain(text)
        if not shown:
            return
        now = time.time()
        self.spoken.append(shown)
        del self.spoken[:-100]
        self.bus.publish("event.announce", {"text": shown, "kind": kind, "t_wall": now}, source=self.name)
        self._publish_status(shown, kind)
        self.mark_data()
        self.count("lines")
        if self.voiced and not self.muted:
            e = KIND_ENERGY.get(kind, 0.5) if energy is None else energy
            try:
                self.q.put_nowait((now, kind, text, e))
            except queue.Full:
                self.count("dropped")

    def run(self) -> None:
        while not self.stopping:
            try:
                t, kind, text, energy = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            late = time.time() - t
            if late > (self.opts.max_late_s if kind == "countdown" else self.opts.max_age_s):
                self.count("dropped")
                continue
            o = self.opts
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            try:
                # Laptop speakers start first; the stream copy renders meanwhile.
                e = energy * self.excitement
                argv = (engine_command(o.engine, text, self.voice, o.rate, o.command, e)
                        if self.speakers else None)
                if argv:
                    self._proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL,
                                                  stderr=subprocess.DEVNULL, creationflags=flags)
                if self.streams:
                    self._render(text, kind, t, flags, e)
                while self._proc is not None and self._proc.poll() is None:
                    if self.sleep(0.05):
                        self._proc.kill()
                        return
            except OSError as e:
                self.log.warning("speech failed: %s", e)
                self.count("errors")
            finally:
                self._proc = None

    def _render(self, text: str, kind: str, t_wall: float, flags: int, energy: float = 0.0) -> None:
        """Speech -> WAV in the session folder, then ``event.announce_audio`` for the stream."""
        o = self.opts
        self.audio_dir.mkdir(parents=True, exist_ok=True)
        self._n_audio += 1
        path = self.audio_dir / f"{self._n_audio:04d}.wav"
        argv = render_command(o.engine, text, str(path), self.voice, o.rate, o.render or o.command, energy)
        if not argv:
            return
        try:
            subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=flags, timeout=20, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            self.log.warning("rendering speech for the stream failed: %s", e)
            self.count("errors")
            return
        if not path.is_file() or path.stat().st_size < 100:
            self.count("errors")
            return
        self.count("stream_lines")
        self.bus.publish("event.announce_audio", {"id": self._n_audio, "file": str(path), "text": plain(text),
                                                  "kind": kind, "t_wall": t_wall}, source=self.name)


def _lower_first(s: str) -> str:
    """'Higher than Mt. Everest' -> 'is now higher than Mt. Everest' style joining."""
    head = s[:1].lower() + s[1:]
    if head.startswith(("higher", "faster", "above")):
        return f"is now *{head}*"
    return f"passes *{s}*"
