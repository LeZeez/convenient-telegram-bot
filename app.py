import os
import asyncio
from dotenv import load_dotenv
from telegram import Update, BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Message
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest
from telegramify_markdown import markdownify
from internal.retrying_request import RetryingRequest
from telegram.ext import (
    ApplicationBuilder,
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
    PicklePersistence,
    CallbackQueryHandler
)
from pydantic_ai import FunctionToolset
from internal.agent import build_agent, ChatDeps
from internal.vision import build_prompt
from internal.config import Config, STARTUP_CONFIG, PICKLE_PATH
from internal.capabilities import SEARXNG_URL, EXA_API_KEY, YOU_API_KEY
from internal.thread_data import Turn, get_thread_data
from internal.settings_panel import settings_button, settings_text, Panel, draw_panel
from internal.tools import (
    set_reminder,
    list_reminders,
    cancel_reminder,
    reschedule_reminders,
    stop_repeating,
    reminder_button,
    send_document
)

load_dotenv()
os.environ["PYDANTIC_AI_NO_BANNER"] = "1" # sorry



BOT_TOKEN = os.getenv("BOT_TOKEN")
PERS = PicklePersistence(filepath=PICKLE_PATH)
ALBUM_QUIET = STARTUP_CONFIG.timing.album_quiet_seconds
TYPING_RENEW = STARTUP_CONFIG.timing.typing_renew_seconds


def chat_tools(config: Config) -> FunctionToolset:
    """Get model tools based on the toggles in config.yaml"""
    tools = []
    if config.tools.reminders:
        tools += [set_reminder, list_reminders, cancel_reminder]
    if config.tools.send_document and config.tools.filesystem:  # send_document reads through the file tools
        tools.append(send_document)
    return FunctionToolset(tools=tools)


login_chat_id = filters.Chat()

async def login(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id

    if not context.args or " ".join(context.args) != os.getenv("BOT_PASSWORD"):
        await context.bot.send_message(chat_id, message_thread_id=update.message.message_thread_id, text=Config.load().prompts.login)
        return # if no args or wrong password

    await update.message.delete()  # it contains the password


    if update.message.message_thread_id:
        await context.bot.delete_forum_topic(chat_id, update.message.message_thread_id) # remove the thread

    # create the two main threads
    settings_topic = await context.bot.create_forum_topic(chat_id, "Settings")
    await context.bot.create_forum_topic(chat_id, "Main")

    panel = Panel(chat_id, settings_topic.message_thread_id)
    message = await context.bot.send_message(
        chat_id, message_thread_id=panel.thread_id, parse_mode=ParseMode.MARKDOWN_V2, **draw_panel(panel)
    ) # settings panel

    panel.message_id = message.id
    context.bot_data["panel"] = panel
    login_chat_id.add_chat_ids(chat_id) # persist login


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = getattr(context.bot_data.get("panel", None), "chat_id", None)
    thread_id = update.message.message_thread_id
    if thread_id is None:
        await update.message.reply_text("Enabled threaded mode from @BotFather or send this message in a thread (topic)")
    elif chat_id is None:
        await update.message.reply_text(Config.load().prompts.login)

async def typing(update: Update):
    while True:
        await update.message.reply_chat_action(ChatAction.TYPING)
        await asyncio.sleep(TYPING_RENEW) # Telegram shows "typing" for about 5 seconds

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message.message_thread_id == context.bot_data["panel"].thread_id:
        await settings_text(update, context) # add change or remove user message if no change requested
        return

    group = update.message.media_group_id
    if group is None:  # a normal message, answer now
        await answer([update], context)
        return

    # a photo from an album, collect it and wait
    albums = context.chat_data.setdefault("albums", {})
    albums.setdefault(group, []).append(update)
    for job in context.job_queue.get_jobs_by_name(group):
        job.schedule_removal()
    context.job_queue.run_once(answer_album, ALBUM_QUIET, data=group, name=group, chat_id=update.effective_chat.id)


async def answer_album(context: ContextTypes.DEFAULT_TYPE):
    group = context.job.data
    updates = context.chat_data["albums"].pop(group)
    await answer(updates, context)


async def answer(updates: list[Update], context: ContextTypes.DEFAULT_TYPE):
    """Run the agent on one message, or on every photo of an album, and reply."""
    config = Config.load()
    agent = build_agent(config)

    update = updates[0]  # the one we reply to
    thread = get_thread_data(update, context)
    thread.last_user_updates = updates
    stop_repeating(context, update.effective_chat.id, thread.id)

    typing_task = asyncio.create_task(typing(update))  # simulate typing for hyperrealism

    deps = ChatDeps(
        chat_id=update.effective_chat.id,
        thread_id=thread.id,
        job_queue=context.job_queue,
        bot_data=context.bot_data,
        timezone=config.tzinfo,
        update=update
    )

    try:
        prompt = await build_prompt([u.message for u in updates])
        result = await agent.run(
            prompt,
            message_history=thread.history,
            toolsets=[chat_tools(config)],
            deps=deps,
        )
        typing_task.cancel() # stop hyperrealism and back to slop
        escaped_output = markdownify(result.output)
        sent_message = await update.message.reply_markdown_v2(escaped_output)
    except Exception as e:
        typing_task.cancel()

        fail_buttons = [
            [
                InlineKeyboardButton("Delete", callback_data=f"del_callback_message"),
                InlineKeyboardButton("Regenerate", callback_data="regen_last_message")
            ],
            [
                InlineKeyboardButton("Full Error", callback_data=f"show_full_err")
            ]
        ]
        reply_markup = InlineKeyboardMarkup(fail_buttons)
        thread.last_error = repr(e)
        await update.message.reply_text(f"Error: {e}", reply_markup=reply_markup)
        return



    thread.turns.append(Turn(
        user_message_ids=[u.message.id for u in updates],
        bot_message_ids=[*deps.sent_message_ids, sent_message.id],
        model_messages=result.new_messages(),
    ))


async def disappearing_msg(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str, time: int):
    sent_message = await update.message.reply_text(text)
    await asyncio.sleep(time)
    await context.bot.delete_message(chat_id=update.effective_chat.id,
                                     message_id=sent_message.message_id)

async def clear_messages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    thread = get_thread_data(update, context)
    thread.turns.clear()
    thread.last_user_updates = []
    thread.last_error = None

    await disappearing_msg(update, context, "Removed history from memory", 2)

async def del_last_turn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    thread = get_thread_data(update, context)
    if not thread.turns:
        return

    last_turn = thread.turns.pop()
    message_ids = [update.message.id, *last_turn.bot_message_ids, *last_turn.user_message_ids]


    try:
        await context.bot.delete_messages(
        chat_id=update.effective_chat.id,
        message_ids=[id for id in message_ids if id],
    )
    except BadRequest as error:
        print(f"Could not delete: {error}")


async def post_init(application: Application):
    commands = [
        BotCommand("login", "Log in to the bot"),
        BotCommand("clear", "Clears history from memory"),
        BotCommand("del_last_turn", "Deletes last turn (user and bot) from chat and memory")
    ]
    await application.bot.set_my_commands(commands)
    reschedule_reminders(application)
    if "panel" in application.bot_data:
        login_chat_id.chat_ids = application.bot_data["panel"].chat_id # if logged in, login again
    print(startup_message(application))


def startup_message(application: Application) -> str:
    """Printed once when the bot is up: a snapshot of that moment, it doesn't update."""
    config = Config.load()
    bot = application.bot.username  # known after connecting, no extra request

    # same order capabilities.py picks the search provider in
    search = "SearXNG" if SEARXNG_URL else "Exa" if EXA_API_KEY else "You.com" if YOU_API_KEY else "DuckDuckGo"
    tools = [
        f"{name} ({search})" if name == "web_search" else name
        for name, on in config.tools.model_dump().items() if on  # model_dump: the section as a dict
    ]
    reminders = len(application.bot_data.get("reminders", {}))
    login = (
        "logged in" if "panel" in application.bot_data
        else f"not logged in, send /login <password> to @{bot}"
    )
    return (
        f"\n✓ @{bot} is running   (Ctrl+C to stop)\n\n"
        f"  Model:      {config.model} @ {config.base_url}\n"
        f"  Tools:      {', '.join(tools) or 'none'}\n"
        f"  Vision:     {'on' if config.vision else 'off'}\n"
        f"  Reminders:  {reminders} pending at startup\n"
        f"  Login:      {login}\n"
    )


async def button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    thread = get_thread_data(update, context)

    if query.data == "show_full_err":
        error_text = thread.last_error or "No error saved."
        await query.answer(text=error_text[:200], show_alert=True)  # Telegram allows 200 characters
        return

    await query.answer()
    await query.message.delete() # all choices after "show_full_err" remove the message anyway

    if query.data == "regen_last_message" and thread.last_user_updates:
        await answer(thread.last_user_updates, context)


telegram_timeout = STARTUP_CONFIG.timeouts.telegram
request = RetryingRequest(
    connect_timeout=telegram_timeout, read_timeout=telegram_timeout, write_timeout=telegram_timeout
)

app = (
    ApplicationBuilder()
    .token(BOT_TOKEN)
    .request(request)
    .post_init(post_init)
    .persistence(PERS)
    .build()
)
app.add_handler(CommandHandler("start", start))
app.add_handler(CommandHandler("login", login))
app.add_handler(CommandHandler("clear", clear_messages, filters=login_chat_id))
app.add_handler(CommandHandler("del_last_turn", del_last_turn, filters=login_chat_id))
app.add_handler(CallbackQueryHandler(settings_button, pattern="^settings:"))
app.add_handler(CallbackQueryHandler(reminder_button, pattern="^reminder:"))
app.add_handler(CallbackQueryHandler(button))
app.add_handler(MessageHandler(login_chat_id & filters.UpdateType.MESSAGE & (filters.TEXT | filters.PHOTO | filters.Document.ALL), handle_message))
app.run_polling()