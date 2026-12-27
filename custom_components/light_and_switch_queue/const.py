"""Constants for Light and Switch Queue."""

DOMAIN = "light_and_switch_queue"

CONF_DELAY_SECONDS = "delay_seconds"
CONF_PERSIST_QUEUE = "persist_queue"
CONF_SHOW_SIDEBAR = "show_sidebar"

DEFAULT_DELAY_SECONDS = 0.5
DEFAULT_PERSIST_QUEUE = True
DEFAULT_SHOW_SIDEBAR = True

ALLOWED_DOMAINS = ("light", "switch")

SERVICE_ENQUEUE = "enqueue"
SERVICE_CLEAR_QUEUE = "clear_queue"
SERVICE_GET_QUEUE = "get_queue"
SERVICE_REFRESH_QUEUE = "refresh_queue"
SERVICE_PAUSE_QUEUE = "pause_queue"
SERVICE_RESUME_QUEUE = "resume_queue"

STORAGE_VERSION = 1
STORAGE_KEY = f"{DOMAIN}.queue"

# Z-Wave refresh step (entry inserted before a Z-Wave action entry):
# call zwave_js.refresh_value, then check the entity timestamp up to
# this many times, this far apart, for a change.
ZWAVE_PLATFORM = "zwave_js"
REFRESH_ATTEMPTS = 25
REFRESH_POLL_SECONDS = 0.05
