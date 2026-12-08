from pydantic_ai import Agent, RunContext
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.profiles.openai import OpenAIModelProfile
from datetime import datetime
from zoneinfo import ZoneInfo
from telegram import Update
from telegram.ext import JobQueue
from dataclasses import dataclass, field
from internal.config import Config, STARTUP_CONFIG, WORKSPACE, DEFAULTS_DIR
from internal.capabilities import get_caps
from internal.vision import HidePhotos
import shutil
import os

PROMPT_NAMES = STARTUP_CONFIG.prompts  # file names, e.g. PROMPT_NAMES.main == "MAIN.md"
PROMPTS_PTH = WORKSPACE / "prompts"
MAIN_PROMPT_PTH = PROMPTS_PTH / PROMPT_NAMES.main
TONE_PROMPT_PTH = PROMPTS_PTH / PROMPT_NAMES.tone
MEMORY_PROMPT_PTH = PROMPTS_PTH / PROMPT_NAMES.memory

PROMPTS_FILES = [MAIN_PROMPT_PTH,
                 TONE_PROMPT_PTH,
                 MEMORY_PROMPT_PTH]

if not DEFAULTS_DIR.exists():
    raise FileNotFoundError(f"The defaults folder '{DEFAULTS_DIR}' was removed.")

PROMPTS_PTH.mkdir(parents=True, exist_ok=True)

for prompt in PROMPTS_FILES:
    if prompt.exists():
        continue

    shutil.copy(DEFAULTS_DIR / prompt.name, prompt)  # same file name in the defaults folder


@dataclass
class ChatDeps:
    chat_id: int
    thread_id: int
    job_queue: JobQueue
    bot_data: dict
    timezone: ZoneInfo
    update: Update | None = None
    sent_message_ids: list[int] = field(default_factory=list)  # messages tools sent during this run


def build_instructions(ctx: RunContext[ChatDeps]) -> str:
    # re-evaluated on every run, so the model always knows "now".
    # Takes RunContext just like a tool does, to read the configured zone from deps.
    now = datetime.now(ctx.deps.timezone)
    main = (
        MAIN_PROMPT_PTH.read_text()
        .replace("{{fulltime}}", now.strftime("%Y-%m-%d %H:%M")) # 2026-12-07 10:28 (24-hour style)
        .replace("{{day}}", now.strftime("%A")) # Friday
        .replace("{{timezone}}", ctx.deps.timezone.key)
        .replace("{{tonepth}}", str(TONE_PROMPT_PTH))
        .replace("{{memorypth}}", str(MEMORY_PROMPT_PTH))
    )
    tone = TONE_PROMPT_PTH.read_text()
    memory = MEMORY_PROMPT_PTH.read_text()
    return f"{main}\n\n{tone}\n\n{memory}"


def build_agent(config: Config) -> Agent:
    chat_model = OpenAIChatModel(
        config.model,
        provider=OpenAIProvider(
            base_url=config.base_url,
            api_key=os.getenv("API_KEY"),
        ),
        profile=OpenAIModelProfile(openai_supports_strict_tool_definition=False),
    )
    return Agent(
        chat_model,
        deps_type=ChatDeps,
        instructions=build_instructions,
        capabilities=[*get_caps(config), HidePhotos()])