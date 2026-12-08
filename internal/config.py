import logging
import os
import shutil
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field
from ruamel.yaml import YAML

ROOT = Path(__file__).parent.parent
CONFIG_PATH = ROOT / "config.yaml"
ENV_PATH = ROOT / ".env"
# Fixed path, not paths.defaults: that setting lives inside config.yaml, which doesn't exist yet here.
DEFAULT_CONFIG = ROOT / "default" / "config.yaml"

# ruamel's "round-trip" mode: when we save, comments, key order and quotes stay as you wrote them
_yaml = YAML()
_yaml.preserve_quotes = True
_yaml.width = 4096  # don't wrap long lines (like the reminder prompt) when saving


def _is_valid_zone(name: str) -> bool:
    if not name:
        return False
    try:
        ZoneInfo(name)
        return True
    except (ZoneInfoNotFoundError, ValueError):
        return False


def detect_local_timezone() -> str:
    """Best-effort IANA name of this machine's timezone. "UTC" if not found.

    datetime.now().astimezone() only gives a fixed offset like +03:00, which breaks across
    daylight saving, so we look for the zone name in the places Linux keeps it.
    """
    candidates = [os.environ.get("TZ", "").lstrip(":")]  # 1. explicit TZ env var

    localtime = Path("/etc/localtime")  # 2. symlink to /usr/share/zoneinfo/<Zone/Name>
    if localtime.is_symlink():
        target = str(localtime.resolve())
        if "zoneinfo/" in target:
            candidates.append(target.split("zoneinfo/", 1)[1])

    etc_timezone = Path("/etc/timezone")  # 3. plain-text file on Debian/Ubuntu
    if etc_timezone.exists():
        candidates.append(etc_timezone.read_text().strip())

    for name in candidates:
        if _is_valid_zone(name):
            return name
    return "UTC"


# ---------------------------------------------------------------------------
# One class per section of config.yaml. A key missing from the file uses the default here.
# ---------------------------------------------------------------------------

class Tools(BaseModel):
    shell: bool = True
    filesystem: bool = True
    web_search: bool = True
    web_fetch: bool = True
    reminders: bool = True
    send_document: bool = True  # needs filesystem


class Reminders(BaseModel):
    attempts: int = 3
    repeat_minutes: float = 10
    ai_timeout_seconds: float = 60
    missed_delay_seconds: float = 5
    prompt: str = (
        "[Reminder due: {{text}}. Remind the user in one short message. "
        "This is message {{attempt}} of {{max}}.]"
    )


class Prompts(BaseModel):
    main: str = "MAIN.md"
    tone: str = "TONE.md"
    memory: str = "MEMORY.md"
    vision_off: str = "[Image not shown: vision is turned off in settings]" # placeholder for images if vision is off
    login: str = "Login with: /login [password]"


class Paths(BaseModel):
    pickle: str = "bot_data.pkl"
    workspace: str = "workspace"
    defaults: str = "default"


class Retries(BaseModel):
    network_attempts: int = 3
    network_wait_seconds: float = 1


class Timeouts(BaseModel):
    telegram: float = 20
    list_models: float = 10
    test_vision: float = 30
    web_search: float = 20


class Timing(BaseModel):
    album_quiet_seconds: float = 1.0
    typing_renew_seconds: float = 4


class Shell(BaseModel):
    denied_commands: list[str] = ["rm", "rmdir", "mkfs", "dd", "format", "shutdown", "reboot", "halt", "poweroff", "init"]


class Config(BaseModel):
    # MAIN
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-6.2-astra"
    max_tokens: int = 32768
    timezone: str = "UTC"  # IANA name, detected and written to config.yaml on first run
    vision: bool = True  # send photos to the model, toggled in the Settings panel

    # SECTIONS
    tools: Tools = Field(default_factory=Tools)
    reminders: Reminders = Field(default_factory=Reminders)
    prompts: Prompts = Field(default_factory=Prompts)

    # ADVANCED
    paths: Paths = Field(default_factory=Paths)
    retries: Retries = Field(default_factory=Retries)
    timeouts: Timeouts = Field(default_factory=Timeouts)
    timing: Timing = Field(default_factory=Timing)
    shell: Shell = Field(default_factory=Shell)

    @property
    def tzinfo(self) -> ZoneInfo:
        if _is_valid_zone(self.timezone):
            return ZoneInfo(self.timezone)
        logging.warning("Unknown timezone %r in config.yaml, using UTC", self.timezone)
        return ZoneInfo("UTC")

    @classmethod
    def load(cls, path: str | Path = CONFIG_PATH) -> "Config":
        """Load settings from config.yaml. Missing keys use defaults; unknown keys are ignored."""
        path = Path(path)
        if not path.exists() and DEFAULT_CONFIG.exists():
            shutil.copy(DEFAULT_CONFIG, path)  # first run: start from the commented copy
        data = (_yaml.load(path) if path.exists() else None) or {}  # an empty file loads as None
        config = cls.model_validate(data)  # pydantic builds the nested sections and checks the types

        # First run (or an older config.yaml): detect the zone once and save it.
        # After that it has a value, so a zone you set by hand is never overwritten.
        if not data.get("timezone"):  # missing, or "" as in default/config.yaml
            config.timezone = detect_local_timezone()
            config.save(path)
        return config

    def save(self, path: str | Path = CONFIG_PATH) -> None:
        """Write all settings to config.yaml, keeping the comments already in the file."""
        path = Path(path)
        # Load the file as it is (with its comments), change only the values, write it back.
        data = (_yaml.load(path) if path.exists() else None) or {}
        _update(data, self.model_dump())
        _yaml.dump(data, path)


def _update(target: dict, values: dict) -> None:
    """Copy values into target in place. ruamel attaches comments to target's keys, so they survive."""
    for key, value in values.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _update(target[key], value)  # a section: go inside it
        elif target.get(key) != value:  # only touch what changed, so lists keep their [a, b] style
            target[key] = value


# Read once at import, for paths and the ADVANCED section: changing those needs a restart
# (config.yaml says so). The MAIN part is read with Config.load() on every use instead.
STARTUP_CONFIG = Config.load()
WORKSPACE = ROOT / STARTUP_CONFIG.paths.workspace
DEFAULTS_DIR = ROOT / STARTUP_CONFIG.paths.defaults
PICKLE_PATH = ROOT / STARTUP_CONFIG.paths.pickle
