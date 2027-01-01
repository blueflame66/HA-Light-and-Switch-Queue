"""Constants for Light and Switch Queue."""

DOMAIN = "light_and_switch_queue"

CONF_DELAY_MS = "delay_ms"
# Pre-v0.3.5 option name, still read as a fallback.
CONF_DELAY_SECONDS = "delay_seconds"
CONF_PERSIST_QUEUE = "persist_queue"
CONF_SHOW_SIDEBAR = "show_sidebar"

DEFAULT_DELAY_MS = 500
DEFAULT_DELAY_SECONDS = 0.5
DEFAULT_PERSIST_QUEUE = True
DEFAULT_SHOW_SIDEBAR = True

ALLOWED_DOMAINS = ("light", "switch")

SERVICE_ENQUEUE = "enqueue"
SERVICE_CLEAR_QUEUE = "clear_queue"
SERVICE_CLEAR_HISTORY = "clear_history"
SERVICE_GET_QUEUE = "get_queue"
SERVICE_REFRESH_QUEUE = "refresh_queue"
SERVICE_PAUSE_QUEUE = "pause_queue"
SERVICE_RESUME_QUEUE = "resume_queue"

STORAGE_VERSION = 1
STORAGE_KEY = f"{DOMAIN}.queue"

# Z-Wave refresh step (entry inserted before a Z-Wave action entry):
# call zwave_js.refresh_value, then check for the device to answer.
# Checks (10-50, default 25), poll delay, and the bypass toggle are
# device settings; see queue_core defaults.
ZWAVE_PLATFORM = "zwave_js"
