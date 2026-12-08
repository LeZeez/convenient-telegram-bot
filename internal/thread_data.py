from dataclasses import dataclass, field

from pydantic_ai.messages import ModelMessage
from telegram import Update
from telegram.ext import ContextTypes


@dataclass
class Turn:
    """User message(s) and the bot's answer to them."""
    user_message_ids: list[int]  # one id, or one per photo of an album. Empty if the bot spoke first
    bot_message_ids: list[int]
    model_messages: list[ModelMessage]

    


@dataclass
class ThreadData:
    """Everything the bot remembers about one thread."""
    id: int | None
    turns: list[Turn] = field(default_factory=list)
    last_user_updates: list[Update] = field(default_factory=list)  # what Regenerate answers again
    last_error: str | None = None
    data: dict = field(default_factory=dict)

    @property
    def history(self) -> list[ModelMessage]:
        return [message for turn in self.turns for message in turn.model_messages]


def get_thread_data(update: Update, context: ContextTypes.DEFAULT_TYPE) -> ThreadData:
    message = update.effective_message
    thread_id = message.message_thread_id if message.is_topic_message else None
    threads = context.chat_data.setdefault("threads", {})
    return threads.setdefault(thread_id, ThreadData(id=thread_id))
