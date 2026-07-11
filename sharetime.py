#!/usr/bin/env python3
"""ShareTime - Countdown timer TUI with TTS rotation reminders."""

import argparse
import importlib.metadata
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Iterable

import yaml

try:
    import tomllib
except ImportError:
    import tomli as tomllib  # type: ignore[no-redef]

from textual.app import App, ComposeResult, SystemCommand
from textual.containers import HorizontalGroup, VerticalGroup, VerticalScroll
from textual.events import Resize
from textual.reactive import reactive
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Static

# ── Project metadata ─────────────────────────────────────────────────────────

_PYPROJECT_PATH = Path(__file__).resolve().parent / "pyproject.toml"


def _load_project_meta() -> dict[str, str]:
    """Load name, description, version, license, and copyright from pyproject.toml.

    Falls back to ``importlib.metadata`` for name/version/description when the
    file is unavailable (e.g. installed via pip without source).
    """
    meta: dict[str, str] = {}
    try:
        data = tomllib.loads(_PYPROJECT_PATH.read_text())
        proj = data.get("project", {})
        meta["name"] = proj.get("name", "")
        meta["version"] = proj.get("version", "")
        meta["description"] = proj.get("description", "")
        meta["license"] = proj.get("license", "")
        meta["copyright"] = data.get("tool", {}).get("sharetime", {}).get("copyright", "")
    except (FileNotFoundError, KeyError, OSError):
        # Fallback for installed packages
        try:
            meta["name"] = importlib.metadata.metadata("sharetime")["Name"] or "sharetime"
            meta["version"] = importlib.metadata.version("sharetime")
            meta["description"] = importlib.metadata.metadata("sharetime")["Summary"] or ""
        except importlib.metadata.PackageNotFoundError:
            pass
    return meta


# ── Big-digit patterns (5 wide × 5 tall) ─────────────────────────────────────

DIGITS: dict[str, list[str]] = {
    # 5 wide × 9 tall — preserves aspect ratio with thick strokes
    "0": [
        "█████",
        "█████",
        "█   █",
        "█   █",
        "█   █",
        "█   █",
        "█   █",
        "█████",
        "█████",
    ],
    "1": [
        "  █  ",
        " ██  ",
        "  █  ",
        "  █  ",
        "  █  ",
        "  █  ",
        "  █  ",
        "█████",
        "█████",
    ],
    "2": [
        "█████",
        "█████",
        "    █",
        "    █",
        "█████",
        "█    ",
        "█    ",
        "█████",
        "█████",
    ],
    "3": [
        "█████",
        "█████",
        "    █",
        "    █",
        " ████",
        "    █",
        "    █",
        "█████",
        "█████",
    ],
    "4": [
        "█   █",
        "█   █",
        "█   █",
        "█   █",
        "█████",
        "█████",
        "    █",
        "    █",
        "    █",
    ],
    "5": [
        "█████",
        "█████",
        "█    ",
        "█    ",
        "█████",
        "    █",
        "    █",
        "█████",
        "█████",
    ],
    "6": [
        "█████",
        "█████",
        "█    ",
        "█    ",
        "█████",
        "█   █",
        "█   █",
        "█████",
        "█████",
    ],
    "7": [
        "█████",
        "█████",
        "    █",
        "   █ ",
        "  █  ",
        "  █  ",
        "  █  ",
        "  █  ",
        "  █  ",
    ],
    "8": [
        "█████",
        "█████",
        "█   █",
        "█   █",
        "█████",
        "█████",
        "█   █",
        "█████",
        "█████",
    ],
    "9": [
        "█████",
        "█████",
        "█   █",
        "█   █",
        "█████",
        "█████",
        "    █",
        "    █",
        "█████",
    ],
    ":": [
        "     ",
        "     ",
        "  █  ",
        "  █  ",
        "     ",
        "  █  ",
        "  █  ",
        "     ",
        "     ",
    ],
    ".": [
        "     ",
        "     ",
        "     ",
        "     ",
        "     ",
        "  █  ",
        "  █  ",
        "  █  ",
        "  █  ",
    ],
}


def render_big(text: str, scale: int = 1) -> str:
    """Render *text* using the block-digit patterns.

    *scale* controls how many terminal rows/columns each pattern row/column
    occupies.  ``scale=1`` gives the native 5-wide × 9-tall patterns;
    ``scale=2`` doubles every row and column, etc.
    """
    pattern_height = 9
    rows: list[list[str]] = [[] for _ in range(pattern_height)]
    for idx, ch in enumerate(text):
        pattern = DIGITS.get(ch, [" " * 5] * pattern_height)
        for r, row in enumerate(rows):
            row.append(pattern[r])
        if idx < len(text) - 1:
            for row in rows:
                row.append("  ")
    joined = ["".join(r) for r in rows]

    if scale <= 1:
        return "\n".join(joined)

    # Scale vertically by repeating each row *scale* times
    expanded: list[str] = []
    for row in joined:
        for _ in range(scale):
            expanded.append(row)

    # Scale horizontally by doubling each character in each row
    if scale >= 2:
        doubled: list[str] = []
        for row in expanded:
            doubled.append("".join(ch * scale for ch in row))
        return "\n".join(doubled)

    return "\n".join(expanded)


def fmt_time(seconds: float) -> str:
    """Format *seconds* as ``M:SS.T`` for the big-digit renderer."""
    seconds = round(seconds, 1)
    total = int(seconds)
    m = total // 60
    s = total % 60
    t = int(round((seconds - total) * 10))
    return f"{m}:{s:02d}.{t}"


# ── Config persistence ───────────────────────────────────────────────────────

CONFIG_DIR = Path.home() / ".sharetime"
CONFIG_FILE = CONFIG_DIR / "sharetime.yml"

DEFAULT_CONFIG: dict = {
    "phrase": "its time to rotate",
    "duration": 10.0,
    "voice": "F1",
    "device": "",
    "stations": [],
    "people": [],
    "assignments": {},
    "timer_state": "stopped",
    "countdown_remaining": None,
}


def load_config() -> dict:
    """Load settings from ``~/.sharetime/sharetime.yml``.

    Returns a dict with all config keys.
    Missing or invalid keys fall back to ``DEFAULT_CONFIG`` values.
    If the file doesn't exist or can't be parsed, returns defaults.
    """
    config = dict(DEFAULT_CONFIG)
    if CONFIG_FILE.is_file():
        try:
            with open(CONFIG_FILE) as f:
                data = yaml.safe_load(f)
            if isinstance(data, dict):
                for key in DEFAULT_CONFIG:
                    if key in data:
                        value = data[key]
                        if key in ("phrase", "voice", "device") and isinstance(value, str):
                            config[key] = value
                        elif key == "duration" and isinstance(value, (int, float)):
                            config[key] = float(value)
                        elif key == "stations" and isinstance(value, list):
                            config[key] = [str(s) for s in value]
                        elif key == "people" and isinstance(value, list):
                            config[key] = [str(p) for p in value]
                        elif key == "assignments" and isinstance(value, dict):
                            config[key] = {str(k): str(v) for k, v in value.items()}
                        elif key == "timer_state" and isinstance(value, str) and value in ("stopped", "running", "paused"):
                            config[key] = value
                        elif key == "countdown_remaining" and (value is None or isinstance(value, (int, float))):
                            config[key] = float(value) if isinstance(value, (int, float)) else None
        except (yaml.YAMLError, OSError):
            pass  # fall back to defaults
    return config


def save_config(**kwargs: object) -> None:
    """Persist settings to ``~/.sharetime/sharetime.yml``.

    Creates ``~/.sharetime/`` if it doesn't exist.
    """
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    data: dict = {}
    for key, default_val in DEFAULT_CONFIG.items():
        val = kwargs.get(key, default_val)
        # Always write stations, people, and assignments (even if empty/default)
        if key in ("stations", "people", "assignments"):
            data[key] = val
        # Always write duration so the file is a complete reference
        elif key == "duration":
            data[key] = val
        # Always persist timer state so the app can restore on restart
        elif key in ("timer_state", "countdown_remaining"):
            data[key] = val
        # Only store non-default values for other keys
        elif val != default_val:
            data[key] = val
    try:
        with open(CONFIG_FILE, "w") as f:
            yaml.dump(data, f, default_flow_style=False, sort_keys=True)
    except OSError:
        pass  # silently fail — config is best-effort


# ── Audio device enumeration ────────────────────────────────────────────────


def list_audio_devices() -> list[tuple[str, str]]:
    """Return available audio output devices as ``(display_name, sink_name)`` pairs.

    The first entry is always the system default (empty sink name).
    Uses PulseAudio/PipeWire ``pactl`` to discover sinks.
    """
    devices: list[tuple[str, str]] = [("(Default)", "")]
    try:
        result = subprocess.run(
            ["pactl", "list", "sinks"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        name: str | None = None
        desc: str | None = None
        for line in result.stdout.splitlines():
            stripped = line.strip()
            if stripped.startswith("Name:"):
                name = stripped.split(":", 1)[1].strip()
            elif stripped.startswith("Description:"):
                desc = stripped.split(":", 1)[1].strip()
                if name and desc:
                    devices.append((f"{desc}", name))
                    name = desc = None
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass
    return devices


# ── TTS ──────────────────────────────────────────────────────────────────────

_TTS_ENGINE = None
_TTS_LOCK = threading.Lock()


def _get_tts():
    """Lazily initialise and cache the Supertonic TTS engine."""
    global _TTS_ENGINE
    if _TTS_ENGINE is not None:
        return _TTS_ENGINE
    with _TTS_LOCK:
        if _TTS_ENGINE is not None:
            return _TTS_ENGINE
        try:
            from supertonic import TTS

            _TTS_ENGINE = TTS(auto_download=True)
        except Exception:
            _TTS_ENGINE = None
    return _TTS_ENGINE


def speak(text: str, voice: str = "F1", device: str = "") -> None:
    """Speak *text* aloud using Supertonic TTS (non-blocking).

    *device* is a PulseAudio sink name; empty string means system default.
    """

    def _speak() -> None:
        tts = _get_tts()
        if tts is None:
            return
        try:
            style = tts.get_voice_style(voice_name=voice)
            wav, _ = tts.synthesize(
                text=text,
                voice_style=style,
                total_steps=8,
                lang="en",
            )
            import soundfile as sf

            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
                path = f.name
                sf.write(path, wav.T, 44100)
            try:
                cmd = ["paplay"]
                if device:
                    cmd.extend(["--device", device])
                cmd.append(path)
                result = subprocess.run(cmd, check=True, capture_output=True, timeout=10)
            except (FileNotFoundError, subprocess.CalledProcessError):
                # Try aplay as fallback (ALSA — no device selection)
                try:
                    subprocess.run(["aplay", path], check=True, capture_output=True, timeout=10)
                except (FileNotFoundError, subprocess.CalledProcessError):
                    pass
            finally:
                Path(path).unlink(missing_ok=True)
        except Exception:
            pass

    threading.Thread(target=_speak, daemon=True).start()


# ── Settings Screen ──────────────────────────────────────────────────────────


class SettingsScreen(ModalScreen[dict]):
    """Modal dialog to configure phrase, duration, voice, and audio device."""

    CSS = """
    SettingsScreen {
        align: center middle;
    }

    #settings-dialog {
        width: 64;
        max-height: 80%;
        border: round $primary;
        background: $surface;
        padding: 1 2;
    }

    #settings-scroll {
        width: 100%;
        height: 1fr;
    }

    .field-label {
        width: 100%;
        text-style: bold;
        margin-top: 1;
        margin-bottom: 0;
    }

    #phrase-input,
    #voice-select,
    #device-select {
        width: 100%;
        margin-bottom: 1;
    }

    #duration-row {
        width: 100%;
        height: auto;
        align: center middle;
        margin-bottom: 1;
    }

    #duration-row Label {
        height: 3;
    }

    #minutes-input {
        width: 10;
    }

    #seconds-input {
        width: 10;
    }

    #duration-sep {
        width: 3;
        text-align: center;
        text-style: bold;
        padding: 0 1;
    }

    #settings-buttons {
        width: 100%;
        height: auto;
        align: center middle;
        margin-top: 1;
    }

    #settings-buttons Button {
        margin: 0 1;
        min-width: 14;
    }
    """

    VOICES = ["F1", "F2", "F3", "F4", "F5", "M1", "M2", "M3", "M4", "M5"]

    def __init__(
        self,
        phrase: str = "its time to rotate",
        duration: float = 10.0,
        voice: str = "F1",
        device: str = "",
    ) -> None:
        super().__init__()
        self._phrase = phrase
        self._duration = duration
        self._voice = voice
        self._device = device
        # Enumerate audio devices at init time
        self._audio_devices = list_audio_devices()

    def compose(self) -> ComposeResult:
        total_seconds = int(self._duration)
        mins = total_seconds // 60
        secs = total_seconds % 60

        # Build voice options — ensure value is in list
        voice_options = [(v, v) for v in self.VOICES]
        current_voice = self._voice if self._voice in self.VOICES else self.VOICES[0]

        # Build audio device options — use "" as default option value,
        # but Select needs the value to be present in options
        device_options = [(label, sink) for label, sink in self._audio_devices]
        all_sinks = [sink for _, sink in device_options]
        current_device = self._device if self._device in all_sinks else ""

        with VerticalGroup(id="settings-dialog"):
            with VerticalScroll(id="settings-scroll"):
                yield Label("⚙  Settings")
                yield Label("Announcement phrase", classes="field-label")
                yield Input(
                    value=self._phrase,
                    id="phrase-input",
                    placeholder="Phrase spoken when timer expires",
                )
                yield Label("Duration", classes="field-label")
                with HorizontalGroup(id="duration-row"):
                    yield Label("Min")
                    yield Input(
                        value=str(mins),
                        id="minutes-input",
                        placeholder="0",
                        type="integer",
                        max_length=3,
                    )
                    yield Label(":", id="duration-sep")
                    yield Label("Sec")
                    yield Input(
                        value=str(secs),
                        id="seconds-input",
                        placeholder="0",
                        type="integer",
                        max_length=2,
                    )
                yield Label("Voice", classes="field-label")
                yield Select(
                    voice_options,
                    value=current_voice,
                    id="voice-select",
                    allow_blank=False,
                )
                yield Label("Audio output device", classes="field-label")
                yield Select(
                    device_options,
                    value=current_device,
                    id="device-select",
                    allow_blank=True,
                    prompt="(Default)",
                )
            with HorizontalGroup(id="settings-buttons"):
                yield Button("Save", id="save", variant="success")
                yield Button("Cancel", id="cancel", variant="default")

    def on_mount(self) -> None:
        self.query_one("#phrase-input", Input).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        match event.button.id:
            case "save":
                phrase = self.query_one("#phrase-input", Input).value.strip()
                if not phrase:
                    return
                try:
                    mins = int(self.query_one("#minutes-input", Input).value or "0")
                    secs = int(self.query_one("#seconds-input", Input).value or "0")
                except ValueError:
                    return
                duration = mins * 60 + secs
                if duration <= 0:
                    return
                voice_val = self.query_one("#voice-select", Select).value
                if voice_val not in self.VOICES:
                    voice_val = "F1"
                device_val = self.query_one("#device-select", Select).value
                # Select.NULL means default (empty string)
                if device_val is Select.NULL or not device_val:
                    device_val = ""
                self.dismiss({
                    "phrase": phrase,
                    "duration": float(duration),
                    "voice": voice_val,
                    "device": device_val,
                })
            case "cancel":
                self.dismiss({})

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "seconds-input":
            self.on_button_pressed(Button.Pressed(button=self.query_one("#save", Button)))
        elif event.input.id == "minutes-input":
            self.query_one("#seconds-input", Input).focus()
        elif event.input.id == "phrase-input":
            self.query_one("#minutes-input", Input).focus()

    def key_escape(self) -> None:
        self.dismiss({})


# ── Manage Stations & People Screen ──────────────────────────────────────────


class _ItemRow(HorizontalGroup):
    """A row showing an item name with a remove button."""

    def __init__(self, name: str, category: str, **kwargs) -> None:
        super().__init__(classes="item-row", **kwargs)
        self.item_name = name
        self.item_category = category

    def compose(self) -> ComposeResult:
        yield Label(f"  {self.item_name}", classes="item-name")
        btn = Button("✕", variant="error")
        btn.item_name = self.item_name  # type: ignore[attr-defined]
        btn.item_category = self.item_category  # type: ignore[attr-defined]
        yield btn


class _AssignmentRow(HorizontalGroup):
    """A row with a person label and a station Select dropdown."""

    def __init__(
        self,
        person: str,
        station_options: list[tuple[str, str]],
        value: str | object,
        select_id: str,
        **kwargs,
    ) -> None:
        super().__init__(classes="assignment-row", **kwargs)
        self._person = person
        self._station_options = station_options
        self._value = value
        self._select_id = select_id

    def compose(self) -> ComposeResult:
        yield Label(self._person, classes="person-label")
        yield Select(
            self._station_options,
            value=self._value,
            id=self._select_id,
            allow_blank=True,
            prompt="(none)",
        )


class ManageScreen(ModalScreen[dict]):
    """Modal dialog to configure stations, people, and starting positions."""

    CSS = """
    ManageScreen {
        align: center middle;
    }

    #manage-dialog {
        width: 64;
        max-height: 80%;
        border: round $primary;
        background: $surface;
        padding: 1 2;
    }

    #manage-scroll {
        width: 100%;
        height: 1fr;
    }

    .section-label {
        width: 100%;
        text-style: bold;
        margin-top: 1;
        margin-bottom: 0;
    }

    .add-row {
        width: 100%;
        height: auto;
        margin-bottom: 0;
    }

    .add-row Input {
        width: 1fr;
    }

    .add-row Button {
        min-width: 5;
        margin-left: 1;
    }

    .item-row {
        width: 100%;
        height: auto;
        align: left middle;
        margin-bottom: 0;
    }

    .item-name {
        width: 1fr;
    }

    .item-row Button {
        min-width: 3;
    }

    #station-list, #people-list {
        width: 100%;
        height: auto;
        margin-bottom: 0;
    }

    .empty-hint {
        width: 100%;
        color: $text-disabled;
        margin-bottom: 0;
    }

    .assignment-row {
        width: 100%;
        height: auto;
        align: center middle;
        margin-bottom: 0;
    }

    .person-label {
        width: auto;
        min-width: 12;
        margin-right: 1;
    }

    .assignment-row Select {
        width: 1fr;
    }

    #assignments-list {
        width: 100%;
        height: auto;
    }

    #manage-buttons {
        width: 100%;
        height: auto;
        align: center middle;
        margin-top: 1;
    }

    #manage-buttons Button {
        margin: 0 1;
        min-width: 14;
    }
    """

    def __init__(
        self,
        stations: list[str] | None = None,
        people: list[str] | None = None,
        assignments: dict[str, str] | None = None,
    ) -> None:
        super().__init__()
        self._stations = list(stations or [])
        self._people = list(people or [])
        self._assignments = dict(assignments or {})

    def compose(self) -> ComposeResult:
        with VerticalGroup(id="manage-dialog"):
            with VerticalScroll(id="manage-scroll"):
                yield Label("📍 Stations & People")
                yield Label("Stations", classes="section-label")
                with HorizontalGroup(classes="add-row"):
                    yield Input(id="add-station-input", placeholder="New station name")
                    yield Button("+", id="add-station-btn", variant="success")
                with VerticalGroup(id="station-list"):
                    for station in self._stations:
                        yield _ItemRow(station, "station")
                yield Label("People", classes="section-label")
                with HorizontalGroup(classes="add-row"):
                    yield Input(id="add-people-input", placeholder="New person name")
                    yield Button("+", id="add-people-btn", variant="success")
                with VerticalGroup(id="people-list"):
                    for person in self._people:
                        yield _ItemRow(person, "person")
                yield Label("Starting Positions", classes="section-label")
                with VerticalGroup(id="assignments-list"):
                    pass  # populated in on_mount via _rebuild_assignments
            with HorizontalGroup(id="manage-buttons"):
                yield Button("Save", id="save", variant="success")
                yield Button("Cancel", id="cancel", variant="default")

    def on_mount(self) -> None:
        self._rebuild_assignments()
        self.query_one("#add-station-input", Input).focus()

    # ── dynamic list management ─────────────────────────────────────────

    def _add_station(self, name: str) -> None:
        """Add a station to the list and remount the UI."""
        name = name.strip()
        if not name or name in self._stations:
            return
        self._stations.append(name)
        container = self.query_one("#station-list", VerticalGroup)
        container.mount(_ItemRow(name, "station"))
        self.query_one("#add-station-input", Input).value = ""
        self._rebuild_assignments()

    def _add_person(self, name: str) -> None:
        """Add a person to the list and remount the UI."""
        name = name.strip()
        if not name or name in self._people:
            return
        self._people.append(name)
        container = self.query_one("#people-list", VerticalGroup)
        container.mount(_ItemRow(name, "person"))
        self.query_one("#add-people-input", Input).value = ""
        self._rebuild_assignments()

    def _remove_station(self, name: str) -> None:
        """Remove a station and unassign anyone at it."""
        if name in self._stations:
            self._stations.remove(name)
        # Unassign anyone at this station
        self._assignments = {
            p: s for p, s in self._assignments.items() if s != name
        }
        # Rebuild the station list UI
        container = self.query_one("#station-list", VerticalGroup)
        for child in list(container.children):
            for btn in child.query(Button):
                if hasattr(btn, "item_category") and btn.item_category == "station" and btn.item_name == name:
                    child.remove()
                    break
        self._rebuild_assignments()

    def _remove_person(self, name: str) -> None:
        """Remove a person and their assignment."""
        if name in self._people:
            self._people.remove(name)
        self._assignments.pop(name, None)
        # Rebuild the people list UI
        container = self.query_one("#people-list", VerticalGroup)
        for child in list(container.children):
            for btn in child.query(Button):
                if hasattr(btn, "item_category") and btn.item_category == "person" and btn.item_name == name:
                    child.remove()
                    break
        self._rebuild_assignments()

    def _sync_assignments_from_ui(self) -> None:
        """Save current assignment Select values into self._assignments."""
        for i, person in enumerate(self._people):
            try:
                select = self.query_one(f"#assign-{i}", Select)
                value = select.value
                if value is not Select.NULL and value:
                    self._assignments[person] = str(value)
                else:
                    self._assignments.pop(person, None)
            except Exception:
                pass

    def _rebuild_assignments(self) -> None:
        """Rebuild the Starting Positions section from current data."""
        # Save any edits the user made before rebuilding
        self._sync_assignments_from_ui()

        container = self.query_one("#assignments-list", VerticalGroup)
        # Remove existing children
        for child in list(container.children):
            child.remove()

        if not self._stations:
            lbl = Label("  Add stations to set starting positions", classes="empty-hint")
            container.mount(lbl)
            return
        if not self._people:
            lbl = Label("  Add people to set starting positions", classes="empty-hint")
            container.mount(lbl)
            return

        station_options = [(s, s) for s in self._stations]
        for i, person in enumerate(self._people):
            current = self._assignments.get(person, "")
            value = current if current in self._stations else Select.NULL

            container.mount(_AssignmentRow(
                person=person,
                station_options=station_options,
                value=value,
                select_id=f"assign-{i}",
            ))

    # ── event handlers ───────────────────────────────────────────────────

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn = event.button

        if btn.id == "add-station-btn":
            self._add_station(self.query_one("#add-station-input", Input).value)
        elif btn.id == "add-people-btn":
            self._add_person(self.query_one("#add-people-input", Input).value)
        elif btn.id == "save":
            self._sync_assignments_from_ui()
            self.dismiss({
                "stations": self._stations,
                "people": self._people,
                "assignments": self._assignments,
            })
        elif btn.id == "cancel":
            self.dismiss({})
        elif hasattr(btn, "item_category"):
            if btn.item_category == "station":
                self._remove_station(btn.item_name)
            elif btn.item_category == "person":
                self._remove_person(btn.item_name)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "add-station-input":
            self._add_station(event.input.value)
        elif event.input.id == "add-people-input":
            self._add_person(event.input.value)

    def key_escape(self) -> None:
        self.dismiss({})


# ── Station Board ────────────────────────────────────────────────────────────


class StationBoard(Static):
    """Displays current person-to-station assignments on the main screen."""

    DEFAULT_CSS = """
    StationBoard {
        width: 100%;
        height: auto;
        max-height: 40%;
        padding: 0 2;
        content-align: center middle;
    }
    """

    def update_board(
        self,
        people: list[str],
        assignments: dict[str, str],
        stations: list[str],
    ) -> None:
        """Refresh the board display from current data."""
        if not people or not stations:
            self.update("[dim]Press Ctrl+P → Manage Stations & People to set up rotations[/]")
            return

        max_name_len = max(len(p) for p in people)
        lines: list[str] = []
        for person in people:
            station = assignments.get(person, "")
            if station:
                lines.append(
                    f"  [bold]{person}[/]{' ' * (max_name_len - len(person) + 2)}"
                    f"→  {station}"
                )
            else:
                lines.append(
                    f"  [bold]{person}[/]{' ' * (max_name_len - len(person) + 2)}"
                    f"[dim]→  (unassigned)[/]"
                )
        self.update("\n".join(lines))


# ── Status Bar ────────────────────────────────────────────────────────────────


class StatusBar(HorizontalGroup):
    """Clickable status bar showing how to open the command palette and the app version."""

    DEFAULT_CSS = """
    StatusBar {
        dock: bottom;
        width: 100%;
        height: 1;
        background: $primary;
        color: $text;
        text-style: bold;
        padding: 0 2;
    }
    StatusBar:hover {
        background: $primary-lighten-1;
        color: $text;
        text-style: bold italic;
    }
    #status-left {
        width: 1fr;
    }
    #status-right {
        width: auto;
    }
    """

    def __init__(self) -> None:
        version = _load_project_meta().get("version", "dev")
        super().__init__(id="status-bar")
        self._version = version

    def compose(self) -> ComposeResult:
        yield Label("Ctrl+P  ⚙  Settings & Commands", id="status-left")
        yield Label(f"v{self._version}", id="status-right")

    def on_click(self) -> None:
        """Open the command palette when the status bar is clicked."""
        self.app.action_command_palette()


# ── About Screen ──────────────────────────────────────────────────────────────


class AboutScreen(ModalScreen[None]):
    """Modal dialog showing app name, description, version, license, and copyright."""

    CSS = """
    AboutScreen {
        align: center middle;
    }

    #about-dialog {
        width: 60;
        max-height: 80%;
        border: round $primary;
        background: $surface;
        padding: 1 2;
    }

    #about-title {
        width: 100%;
        text-align: center;
        text-style: bold;
        margin-bottom: 1;
    }

    #about-description {
        width: 100%;
        text-align: center;
        color: $text-muted;
        margin-bottom: 1;
    }

    #about-version {
        width: 100%;
        text-align: center;
        text-style: bold;
        margin-bottom: 1;
    }

    #about-separator {
        width: 80%;
        height: 1;
        background: $primary-darken-2;
        margin: 0 10%;
    }

    #about-license {
        width: 100%;
        text-align: center;
        color: $text-muted;
        margin-top: 1;
    }

    #about-copyright {
        width: 100%;
        text-align: center;
        color: $text-muted;
        margin-bottom: 1;
    }

    #about-close-btn {
        margin: 0;
    }
    """

    def __init__(self, meta: dict[str, str] | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self._meta = meta or _load_project_meta()

    def compose(self) -> ComposeResult:
        name = self._meta.get("name", "ShareTime").title()
        version = self._meta.get("version", "?")
        description = self._meta.get("description", "")
        license_name = self._meta.get("license", "")
        copyright_notice = self._meta.get("copyright", "")

        with VerticalGroup(id="about-dialog"):
            yield Label(name, id="about-title")
            yield Label(description, id="about-description")
            yield Label(f"v{version}", id="about-version")
            yield Static(id="about-separator")
            yield Label(f"License: {license_name}" if license_name else "", id="about-license")
            yield Label(copyright_notice, id="about-copyright")
            yield Button("Close", id="about-close-btn", variant="primary")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "about-close-btn":
            self.dismiss()

    def key_escape(self) -> None:
        self.dismiss()


# ── Widgets ──────────────────────────────────────────────────────────────────


class BigClock(Label):
    """Large block-digit countdown display that scales to fill available space."""

    DEFAULT_CSS = """
    BigClock {
        height: 1fr;
        width: 100%;
        content-align: center middle;
        color: $text-primary;
        text-style: bold;
    }
    """

    time_remaining: reactive[float] = reactive(10.0)
    _last_scale: reactive[int] = reactive(1)

    def on_resize(self, event: Resize) -> None:
        """Re-render when the widget is resized."""
        self._refresh_display()

    def _refresh_display(self) -> None:
        """Calculate the best scale factor and re-render."""
        # Determine available space for the clock content
        # The time string is always M:SS.T (7 chars) at native scale
        native_rows = 9
        native_cols = 7 * 5 + 6 * 2  # 7 chars × 5 wide + 6 gaps × 2 wide = 47

        available_rows = max(self.size.height, 1)
        available_cols = max(self.size.width, 1)

        # Calculate the maximum integer scale that fits
        row_scale = available_rows // native_rows
        col_scale = available_cols // native_cols
        scale = max(1, min(row_scale, col_scale))

        if scale != self._last_scale:
            self._last_scale = scale

        self.update(render_big(fmt_time(self.time_remaining), scale=scale))

    def watch_time_remaining(self, value: float) -> None:
        self._refresh_display()


class ShareTimeApp(App):
    """Countdown timer with TTS announcement and auto-restart."""

    TITLE = "ShareTime"

    CSS = """
    Screen {
        layout: vertical;
        background: $surface;
    }

    #timer-area {
        height: 1fr;
        width: 100%;
        align: center middle;
    }

    #button-bar {
        height: auto;
        width: 100%;
        align: center middle;
        padding: 1 2;
    }

    Button {
        margin: 0 1;
        min-width: 18;
    }
    """

    BINDINGS = [
        ("ctrl+p", "command_palette", "Command Palette"),
    ]

    # ── state ────────────────────────────────────────────────────────────
    countdown: reactive[float] = reactive(10.0)
    state: reactive[str] = reactive("stopped")  # stopped | running | paused

    def __init__(
        self,
        phrase: str = "its time to rotate",
        duration: float = 10.0,
        voice: str = "F1",
        device: str = "",
        stations: list[str] | None = None,
        people: list[str] | None = None,
        assignments: dict[str, str] | None = None,
        **kwargs,
    ) -> None:
        # Load persisted config, then let explicit args override
        cfg = load_config()
        self.phrase = phrase if phrase != DEFAULT_CONFIG["phrase"] else cfg.get("phrase", phrase)
        self._duration = duration if duration != DEFAULT_CONFIG["duration"] else cfg.get("duration", duration)
        self.voice = voice if voice != DEFAULT_CONFIG["voice"] else cfg.get("voice", voice)
        self.device = device if device != DEFAULT_CONFIG["device"] else cfg.get("device", device)
        self.stations: list[str] = stations if stations is not None else cfg.get("stations", [])
        self.people: list[str] = people if people is not None else cfg.get("people", [])
        self.assignments: dict[str, str] = assignments if assignments is not None else cfg.get("assignments", {})
        self._interval = None
        self._restart_timer = None
        super().__init__(**kwargs)

    # ── command palette ──────────────────────────────────────────────────

    def get_system_commands(self, screen) -> Iterable[SystemCommand]:
        yield from super().get_system_commands(screen)
        yield SystemCommand(
            "⚙ Settings",
            "Configure timer phrase, duration, voice, and audio device",
            self.action_settings,
        )
        yield SystemCommand(
            "📍 Manage Stations & People",
            "Add/remove stations and people, set starting positions",
            self.action_manage,
        )
        yield SystemCommand(
            "▶ Start Timer",
            "Start or resume the countdown",
            self._start,
        )
        yield SystemCommand(
            "⏸ Pause Timer",
            "Pause the countdown",
            self._pause,
        )
        yield SystemCommand(
            "⏹ Reset Timer",
            "Stop and reset the countdown",
            self._reset,
        )
        yield SystemCommand(
            "ℹ️ About",
            "App name, version, license, and copyright",
            self.action_about,
        )

    # ── layout ───────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        with VerticalGroup(id="timer-area"):
            yield BigClock(id="clock")
        yield StationBoard(id="board")
        with HorizontalGroup(id="button-bar"):
            yield Button("▶ Start", id="start", variant="success")
            yield Button("⏸ Pause", id="pause", variant="warning")
            yield Button("⏹ Reset", id="reset", variant="error")
        yield StatusBar()

    def on_mount(self) -> None:
        # Restore persisted timer state
        cfg = load_config()
        saved_state = cfg.get("timer_state", "stopped")
        saved_remaining = cfg.get("countdown_remaining", None)

        if saved_state == "paused" and saved_remaining is not None and saved_remaining > 0:
            # Resume from paused state
            self.countdown = saved_remaining
            self.state = "paused"
        elif saved_state == "running" and saved_remaining is not None and saved_remaining > 0:
            # Resume from running state (auto-start the timer)
            self.countdown = saved_remaining
            self.state = "running"
            self._interval = self.set_interval(0.1, self._tick)
        else:
            # Default: stopped, show full duration
            self.countdown = self._duration
            self.state = "stopped"
        self._sync_buttons()
        self._update_board()

    # ── reactive watchers ────────────────────────────────────────────────

    def watch_countdown(self, _old: float, new: float) -> None:
        clock = self.query_one("#clock", BigClock)
        clock.time_remaining = new

    def watch_state(self, _old: str, _new: str) -> None:
        self._sync_buttons()

    # ── sync helpers ─────────────────────────────────────────────────────

    def _sync_buttons(self) -> None:
        start = self.query_one("#start", Button)
        pause = self.query_one("#pause", Button)
        reset = self.query_one("#reset", Button)

        start.display = self.state in ("stopped", "paused")
        pause.display = self.state == "running"
        reset.display = self.state in ("running", "paused")

    def _update_board(self) -> None:
        """Refresh the station board display."""
        board = self.query_one("#board", StationBoard)
        board.update_board(self.people, self.assignments, self.stations)

    # ── button handlers ──────────────────────────────────────────────────

    def on_button_pressed(self, event: Button.Pressed) -> None:
        match event.button.id:
            case "start":
                self._start()
            case "pause":
                self._pause()
            case "reset":
                self._reset()

    # ── timer logic ──────────────────────────────────────────────────────

    def _start(self) -> None:
        self.state = "running"
        self._interval = self.set_interval(0.1, self._tick)

    def _pause(self) -> None:
        self.state = "paused"
        if self._interval:
            self._interval.stop()
            self._interval = None
        # Persist rotation state on pause
        self._persist()

    def _reset(self) -> None:
        self.state = "stopped"
        if self._interval:
            self._interval.stop()
            self._interval = None
        if self._restart_timer:
            self._restart_timer.stop()
            self._restart_timer = None
        self.countdown = self._duration
        # Persist current rotation state on reset
        self._persist()

    def _tick(self) -> None:
        self.countdown = round(self.countdown - 0.1, 1)
        if self.countdown <= 0:
            self.countdown = 0
            if self._interval:
                self._interval.stop()
                self._interval = None
            # Rotate people to next stations
            self._rotate()
            speak(self.phrase, voice=self.voice, device=self.device)
            self._restart_timer = self.set_timer(1.5, self._auto_restart)

    def _auto_restart(self) -> None:
        self._restart_timer = None
        self.countdown = self._duration
        self._start()

    # ── rotation logic ────────────────────────────────────────────────────

    def _rotate(self) -> None:
        """Rotate each person to the next station in the list."""
        if not self.stations or not self.people:
            return
        new_assignments: dict[str, str] = {}
        for person in self.people:
            current = self.assignments.get(person, "")
            if current and current in self.stations:
                idx = self.stations.index(current)
                new_assignments[person] = self.stations[(idx + 1) % len(self.stations)]
            elif self.stations:
                # Person not assigned or station removed — assign to first station
                new_assignments[person] = self.stations[0]
        self.assignments = new_assignments
        self._update_board()
        self._persist()
        # Log rotation for debugging
        self.log(f"Rotated assignments: {self.assignments}")

    # ── settings ─────────────────────────────────────────────────────────

    def action_settings(self) -> None:
        """Open the settings screen."""

        def apply_settings(result: dict | None) -> None:
            if result and result.get("phrase"):
                self.phrase = result["phrase"]
                self._duration = result["duration"]
                self.voice = result.get("voice", self.voice)
                self.device = result.get("device", self.device)
                self._persist()
                # If stopped, update the display immediately
                if self.state == "stopped":
                    self.countdown = self._duration

        self.push_screen(
            SettingsScreen(
                phrase=self.phrase,
                duration=self._duration,
                voice=self.voice,
                device=self.device,
            ),
            apply_settings,
        )

    # ── manage stations & people ─────────────────────────────────────────

    def action_manage(self) -> None:
        """Open the manage screen for stations, people, and starting positions."""

        def apply_manage(result: dict | None) -> None:
            if result and "stations" in result:
                self.stations = result["stations"]
                self.people = result["people"]
                self.assignments = result["assignments"]
                # Clean up: remove assignments for people/stations that no longer exist
                self.assignments = {
                    p: s
                    for p, s in self.assignments.items()
                    if p in self.people and s in self.stations
                }
                self._update_board()
                self._persist()

        self.push_screen(
            ManageScreen(
                stations=self.stations,
                people=self.people,
                assignments=self.assignments,
            ),
            apply_manage,
        )

    # ── about ────────────────────────────────────────────────────────────

    def action_about(self) -> None:
        """Open the About screen."""
        self.push_screen(AboutScreen())

    # ── persistence ──────────────────────────────────────────────────────

    def _persist(self) -> None:
        """Save current state to config file."""
        # Determine timer state to persist
        # If running, snapshot the remaining time so we can resume
        timer_state = self.state
        countdown_remaining = self.countdown if self.state != "stopped" else None

        save_config(
            phrase=self.phrase,
            duration=self._duration,
            voice=self.voice,
            device=self.device,
            stations=self.stations,
            people=self.people,
            assignments=self.assignments,
            timer_state=timer_state,
            countdown_remaining=countdown_remaining,
        )

    def on_unmount(self) -> None:
        """Persist state when the app is shutting down."""
        self._persist()


# ── CLI entry point ──────────────────────────────────────────────────────────


def main() -> None:
    # Ensure config directory exists
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)

    # Load persisted config for defaults
    cfg = load_config()

    # Pre-fetch audio devices for CLI help
    audio_devices = list_audio_devices()
    device_choices = [sink for _, sink in audio_devices]

    parser = argparse.ArgumentParser(description="ShareTime – countdown timer with TTS")
    parser.add_argument(
        "-p",
        "--phrase",
        default=None,
        help=f"Phrase spoken when timer expires (default: {cfg['phrase']!r})",
    )
    parser.add_argument(
        "-d",
        "--duration",
        type=float,
        default=None,
        help=f"Countdown duration in seconds (default: {cfg['duration']})",
    )
    parser.add_argument(
        "-v",
        "--voice",
        default=None,
        choices=SettingsScreen.VOICES,
        help=f"TTS voice (default: {cfg['voice']})",
    )
    parser.add_argument(
        "--device",
        default=None,
        choices=device_choices,
        help="Audio output device (PulseAudio sink name). Leave empty for default.",
    )
    args = parser.parse_args()

    # CLI args override config; config overrides built-in defaults
    app = ShareTimeApp(
        phrase=args.phrase or cfg["phrase"],
        duration=args.duration if args.duration is not None else cfg["duration"],
        voice=args.voice or cfg["voice"],
        device=args.device if args.device is not None else cfg["device"],
        stations=cfg.get("stations", []),
        people=cfg.get("people", []),
        assignments=cfg.get("assignments", {}),
    )
    app.run()


if __name__ == "__main__":
    main()