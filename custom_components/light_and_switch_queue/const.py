"""Constants for Light and Switch Queue."""

DOMAIN = "light_and_switch_queue"

CONF_DELAY_SECONDS = "delay_seconds"
CONF_PERSIST_QUEUE = "persist_queue"

DEFAULT_DELAY_SECONDS = 0.5
DEFAULT_PERSIST_QUEUE = True

ALLOWED_DOMAINS = ("light", "switch")

SERVICE_ENQUEUE = "enqueue"
SERVICE_CLEAR_QUEUE = "clear_queue"
SERVICE_GET_QUEUE = "get_queue"
SERVICE_REFRESH_QUEUE = "refresh_queue"

STORAGE_VERSION = 1
STORAGE_KEY = f"{DOMAIN}.queue"
