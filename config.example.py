# -------------------------------------------------------------------
# Telegram Manager - OPTIONAL configuration
#
# This file is now OPTIONAL. The script will prompt you for your
# api_id / api_hash on first run and save them to credentials.json,
# so you don't need to edit anything here just to log in.
#
# Use this file only if you'd rather set things in advance, or to
# customise the KEEP list and rate limits.
#
# To use it: copy this file to  config.py  (keep config.py private).
# -------------------------------------------------------------------

# --- Credentials (OPTIONAL - leave as-is to be prompted instead) ----
# If you fill these in, they'll be used and saved automatically.
# Otherwise the script asks you on first run.
API_ID = None                       # e.g. 123456  (integer, from my.telegram.org)
API_HASH = None                     # e.g. "abc123..."  (string, from my.telegram.org)

# Optional phone. Leave None to be prompted at login.
PHONE = None                        # e.g. "+15551234567"

# Session file name (stores your login so you don't re-enter the code every time).
SESSION_NAME = "tg_manager_session"

# -------------------------------------------------------------------
# KEEP LIST - anything listed here is ALWAYS protected.
# It will never be left, deleted, cleared, or blocked.
#
# You can list:
#   - usernames  (with or without @):   "@durov", "telegram"
#   - numeric IDs (int):                 777000
#   - exact titles of groups/channels:   "Family Group"
# Matching is case-insensitive for usernames and titles.
# -------------------------------------------------------------------
KEEP = [
    # "@some_important_channel",
    # "Family Group",
    # 777000,   # Telegram service notifications
]

# -------------------------------------------------------------------
# Rate limiting - be gentle so Telegram's spam/flood filters stay happy.
# These delays are in seconds and are applied between each action.
# Higher = slower but safer. Defaults are conservative.
# -------------------------------------------------------------------
DELAY_BETWEEN_ACTIONS = 3.0    # pause between leaving/deleting each item
DELAY_EVERY_N = 20             # after this many actions, take a longer rest
LONG_REST_SECONDS = 60         # length of that longer rest
