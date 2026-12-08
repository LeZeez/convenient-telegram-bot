import os
from dataclasses import dataclass, field
from dotenv import set_key
from openai import AsyncOpenAI
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes
from telegram.constants import ParseMode
from telegramify_markdown import markdownify

from internal.config import Config, STARTUP_CONFIG, ENV_PATH
from internal.vision import test_vision

SETTINGS = {"base_url": "Base URL", "api_key": "API Key", "model": "Model"}


@dataclass
class Panel:
    chat_id: int
    thread_id: int
    message_id: int | None = None
    waiting_for: str | None = None  # the setting you're about to type
    changes: dict[str, str] = field(default_factory=dict)  # not applied yet


def saved_settings() -> dict[str, str]:
    config = Config.load()
    return {"base_url": config.base_url, "api_key": os.getenv("API_KEY", ""), "model": config.model}


def draw_panel(panel: Panel, note: str = "") -> dict:
    saved = saved_settings()
    current = saved | panel.changes
    vision = Config.load().vision

    setting_buttons = []
    for setting, label in SETTINGS.items():
        dot = "🟡 " if current[setting] != saved[setting] else ""
        setting_buttons.append(InlineKeyboardButton(dot + label, callback_data=f"settings:{setting}"))
    setting_buttons.append(InlineKeyboardButton(f"Vision: {'ON' if vision else 'OFF'}", callback_data="settings:vision"))

    full_setting_buttons = [setting_buttons[:2], setting_buttons[2:]] # 4 pretty rectangles


    text = (
        f"Base URL: {current['base_url']}\n"
        f"Model: `{current['model']}`\n"
        f"Vision: {'on' if vision else 'off'}\n\n"
        f"{note}"
        )
    text = markdownify(text) # escape special letters so Telegram can render markdown
    return {
        "text": text,
        "reply_markup": InlineKeyboardMarkup([
            *full_setting_buttons,
            [InlineKeyboardButton("List models", callback_data="settings:list")],
            [InlineKeyboardButton("Test vision (red image)", callback_data="settings:test_vision")],
            [
                InlineKeyboardButton("Cancel changes", callback_data="settings:cancel"),
                InlineKeyboardButton("Apply changes", callback_data="settings:apply"),
            ],
        ]),
    }


async def update_panel(context: ContextTypes.DEFAULT_TYPE, note: str) -> None:
    panel = context.bot_data["panel"]
    try:
        await context.bot.edit_message_text(
            chat_id=panel.chat_id, message_id=panel.message_id, parse_mode=ParseMode.MARKDOWN_V2, **draw_panel(panel, note)
        )
    except BadRequest as error:  # e.g. you tapped the same button twice
        print(f"Panel not updated: {error}")


async def settings_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.callback_query.answer()
    panel = context.bot_data["panel"]
    action = update.callback_query.data.removeprefix("settings:")
    panel.waiting_for = None

    if action in SETTINGS:
        panel.waiting_for = action
        note = f"Send the new {SETTINGS[action]}."

    
    elif action == "list":
        try:
            note = "Send one of these:\n" + await list_models(saved_settings() | panel.changes)
            panel.waiting_for = "model"
        except Exception as error:
            note = f"Failed: {error}"

    elif action == "vision":
        config = Config.load()
        config.vision = not config.vision
        config.save()  # applies right away: every message reloads the config
        note = f"Vision turned {'on' if config.vision else 'off'}."
    elif action == "test_vision":
        try:
            answer = await test_vision(saved_settings() | panel.changes)
            note = "✅ Vision works." if "red" in answer.lower() else f"❌ The model answered {answer!r}."
        except Exception as error:
            note = f"❌ Image rejected: {error}"

    
    elif action == "apply":
        apply_settings(saved_settings() | panel.changes)
        panel.changes.clear()
        note = "Saved."

    
    else:
        panel.changes.clear()
        note = "Changes cancelled."

    await update_panel(context, note[:3500])  # Telegram's limit is 4096 for the whole message


async def settings_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    panel = context.bot_data["panel"]
    if panel.waiting_for and update.message.text:
        panel.changes[panel.waiting_for] = update.message.text
        panel.waiting_for = None
        await update_panel(context, "Tap Apply changes to save.")
    await update.message.delete()


async def list_models(settings: dict[str, str]) -> str:
    client = AsyncOpenAI(base_url=settings["base_url"], api_key=settings["api_key"], timeout=STARTUP_CONFIG.timeouts.list_models)
    models = await client.models.list()
    return "\n".join("`" + model.id + "`" for model in models.data) # markdown so it's copyable


def apply_settings(settings: dict[str, str]) -> None:
    set_key(ENV_PATH, "API_KEY", settings["api_key"])  # for the next restart
    os.environ["API_KEY"] = settings["api_key"]        # for right now

    config = Config.load()
    config.base_url = settings["base_url"]
    config.model = settings["model"]
    config.save()


