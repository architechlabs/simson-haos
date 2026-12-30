"""Constants for the Simson integration."""

from __future__ import annotations

DOMAIN = "simson"

# Public endpoints of the Simson cloud. The consent screen lives on the portal,
# tokens and the API on the API host.
API_BASE = "https://api-simson.architechlabs.in"
OAUTH_AUTHORIZE_URL = "https://simson.architechlabs.in/integrations/authorize/"
OAUTH_TOKEN_URL = f"{API_BASE}/oauth/token"
CLIENT_ID = "home-assistant"

# Lets Home Assistant make a line for a phone, tablet, browser or room.
SCOPE_CONNECT = "phones.connect"
SCOPES = (
    "workspace.read",
    "calls.read",
    "calls.control",
    "automations.run",
    "events.read",
    SCOPE_CONNECT,
)

CONF_TENANT_ID = "tenant_id"
CONF_SITE_ID = "site_id"
CONF_TENANT_NAME = "tenant_name"
CONF_SITE_NAME = "site_name"
CONF_API_BASE = "api_base"
CONF_DEFAULT_EXTENSION = "default_extension"
CONF_BROWSER_EXTENSION = "browser_extension"
CONF_BROWSER_TRANSFER_CODE = "browser_transfer_code"
DEFAULT_BROWSER_EXTENSION = "100"
# Settings that the entities on the location device change.
CONF_CALL_TARGET = "call_target"
CONF_OUTGOING_LINE = "outgoing_line"
CONF_RING_TIME = "ring_time"
CONF_CALL_DELAY = "call_delay"
CONF_CALL_TIME_LIMIT = "call_time_limit"  # minutes, 0 for none
DEFAULT_RING_TIME = 30
MAX_RING_TIME = 60
MAX_CALL_DELAY = 300
MAX_CALL_TIME_LIMIT = 240
# Lines made on the spot for the devices of Home Assistant users.
CONF_DEVICE_LINES = "device_lines"
CONF_SELF_SETUP = "self_setup"
MAX_LINES_PER_USER = 8
# Phones at a door: the camera that shows it and the key tones that open it.
CONF_DOOR_PHONES = "door_phones"
# Numbers the user has named, one "number = name" per line.
CONF_CONTACTS = "contacts"
# The allow list each phone had before do not disturb replaced it.
CONF_DND_RESTORE = "dnd_restore"
CONF_SCAN_IDLE = "scan_interval_idle"
CONF_SCAN_ACTIVE = "scan_interval_active"

# Polling cadence. Quiet when nothing is happening, quick during a call.
SCAN_INTERVAL_IDLE = 30
SCAN_INTERVAL_ACTIVE = 4
# Presets and carrier numbers rarely change: refresh them every Nth poll.
SLOW_REFRESH_EVERY = 10

EVENT_INCOMING = "incoming"
EVENT_ANSWERED = "answered"
EVENT_ENDED = "ended"
EVENT_MISSED = "missed"
EVENT_TYPES = [EVENT_INCOMING, EVENT_ANSWERED, EVENT_ENDED, EVENT_MISSED]

# Fired on the Home Assistant bus for every call change, for automations.
BUS_EVENT = "simson_call_event"
# Fired each time one phone starts ringing, is answered or stops, with who is calling.
BUS_PHONE_EVENT = "simson_phone_event"
# Fired when a phone comes online, goes offline, is added or removed.
BUS_EXTENSION_EVENT = "simson_extension_event"

SERVICE_CALL = "call"
SERVICE_CALL_EXTENSION = "call_extension"
SERVICE_RUN_PRESET = "run_call_preset"
SERVICE_GET_HISTORY = "get_call_history"
SERVICE_GET_EXTENSIONS = "get_extensions"
SERVICE_GET_NUMBERS = "get_numbers"
SERVICE_GET_PRESETS = "get_call_presets"
SERVICE_HANGUP = "hangup"
SERVICE_HANGUP_ALL = "hangup_all"
SERVICE_CALL_NUMBER = "call_number"
SERVICE_START_ROOM = "start_room_call"
SERVICE_ANSWER_ROOM = "answer_room_call"
SERVICE_END_ROOM = "end_room_call"
SERVICE_SET_ANSWERING = "set_answering"
SERVICE_RELEASE_PHONE = "release_phone"
SERVICE_ANNOUNCE = "announce"
