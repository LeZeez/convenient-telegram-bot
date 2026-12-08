import asyncio
from telegram.error import NetworkError, TimedOut, BadRequest
from telegram.request import HTTPXRequest
from internal.config import STARTUP_CONFIG

ATTEMPTS = STARTUP_CONFIG.retries.network_attempts
WAIT_SECONDS = STARTUP_CONFIG.retries.network_wait_seconds

class RetryingRequest(HTTPXRequest):
    """Same as HTTPXRequest, but tries again when the connection hiccups."""
    async def do_request(self, *args, **kwargs):
        for attempt in range(ATTEMPTS):
            try:
                return await super().do_request(*args, **kwargs)
            except (TimedOut, BadRequest):
                # Telegram may already have the message, retrying could send it twice.
                raise
            except NetworkError as error:
                if attempt == ATTEMPTS - 1:  # range() stops at ATTEMPTS - 1, so this is the last try
                    raise  # give up
                print(f"Network hiccup ({error}), retrying {attempt + 1}/{ATTEMPTS}...")
                await asyncio.sleep(WAIT_SECONDS)
