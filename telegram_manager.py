#!/usr/bin/env python3
"""
Telegram Manager
================
A small interactive tool to clean up your own Telegram account:

  1. Leave channels
  2. Leave groups (and supergroups)
  3. Clear private chats (delete for BOTH sides where allowed)
  4. Clear Saved Messages
  5. Block & delete bots

Design principles
-----------------
* SAFE BY DEFAULT: every destructive action shows a preview and asks for a
  typed confirmation before touching anything.
* KEEP LIST: anything in config.KEEP is always protected.
* FLOOD-AWARE: actions are throttled and FloodWaitError is caught and waited
  out automatically, so we respect Telegram's spam / flood limits.

This uses the official MTProto client API via Telethon and acts as YOUR
account (a "user session"), which is the supported way to manage your own
memberships and messages. Use responsibly and only on your own account.
"""

import asyncio
import json
import os
import sys
import time

try:
    from telethon import TelegramClient, functions, errors
    from telethon.tl.types import (
        User, Chat, Channel,
        InputPeerEmpty,
    )
except ImportError:
    print("Telethon is not installed. Run:  pip install telethon")
    sys.exit(1)

# config.py is OPTIONAL. If present, it can supply KEEP and rate-limit
# settings. Credentials are handled by the credentials store below and do
# NOT need to be put in config.py.
try:
    import config
except ImportError:
    config = None

# Where we save the api_id / api_hash / phone so you only enter them once.
CREDS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "credentials.json")


def _cfg(name, default=None):
    """Read a setting from config.py if it exists, else return default."""
    return getattr(config, name, default) if config else default


# ----------------------------------------------------------------------
# Credentials store  (prompt once, save, reuse)
# ----------------------------------------------------------------------

def load_credentials():
    """
    Resolve credentials in this order:
      1. credentials.json (saved from a previous run)
      2. config.py values (if you chose to set them there)
      3. interactive prompt -> then saved to credentials.json
    Returns dict with api_id, api_hash, phone, session_name.
    """
    # 1. saved file
    if os.path.exists(CREDS_FILE):
        try:
            with open(CREDS_FILE, "r", encoding="utf-8") as f:
                creds = json.load(f)
            if creds.get("api_id") and creds.get("api_hash"):
                return creds
        except (json.JSONDecodeError, OSError):
            print("credentials.json is unreadable; re-entering credentials.")

    # 2. config.py fallback
    cfg_id = _cfg("API_ID")
    cfg_hash = _cfg("API_HASH")
    if cfg_id and cfg_hash and str(cfg_id).isdigit() is not False:
        creds = {
            "api_id": int(cfg_id),
            "api_hash": str(cfg_hash),
            "phone": _cfg("PHONE"),
            "session_name": _cfg("SESSION_NAME", "tg_manager_session"),
        }
        save_credentials(creds)
        return creds

    # 3. interactive prompt
    return prompt_and_save_credentials()


def prompt_and_save_credentials():
    print("\n--- First-time setup ---")
    print("Get your API credentials from https://my.telegram.org -> API development tools.")
    print("(They identify the app, not your login. You still log in with your phone + code.)\n")

    while True:
        api_id_raw = input("api_id (numbers only): ").strip()
        if api_id_raw.isdigit():
            api_id = int(api_id_raw)
            break
        print("  api_id must be numeric. Try again.")

    while True:
        api_hash = input("api_hash: ").strip()
        if api_hash:
            break
        print("  api_hash can't be empty. Try again.")

    phone = input("phone (optional, e.g. +15551234567; press Enter to skip): ").strip() or None

    creds = {
        "api_id": api_id,
        "api_hash": api_hash,
        "phone": phone,
        "session_name": "tg_manager_session",
    }
    save_credentials(creds)
    return creds


def save_credentials(creds):
    try:
        with open(CREDS_FILE, "w", encoding="utf-8") as f:
            json.dump(creds, f, indent=2)
        # tighten permissions where the OS supports it (POSIX)
        try:
            os.chmod(CREDS_FILE, 0o600)
        except (OSError, NotImplementedError):
            pass
        print(f"Saved credentials to {os.path.basename(CREDS_FILE)} "
              f"(keep this file private; it grants access to your account).")
    except OSError as e:
        print(f"Could not save credentials: {e}")


# ----------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------

def _keep_set():
    """Normalise the KEEP list into a set of lowercase strings / ints for matching."""
    keep = set()
    for item in _cfg("KEEP", []) or []:
        if isinstance(item, int):
            keep.add(item)
        elif isinstance(item, str):
            keep.add(item.lstrip("@").lower())
    return keep


KEEP = _keep_set()


def is_protected(entity):
    """True if this entity is on the keep list (by id, username, or title)."""
    if getattr(entity, "id", None) in KEEP:
        return True
    username = getattr(entity, "username", None)
    if username and username.lower() in KEEP:
        return True
    # some entities expose multiple usernames
    for u in (getattr(entity, "usernames", None) or []):
        uname = getattr(u, "username", None)
        if uname and uname.lower() in KEEP:
            return True
    title = getattr(entity, "title", None)
    if title and title.lower() in KEEP:
        return True
    return False


def entity_label(entity):
    """A readable one-line label for previews."""
    title = getattr(entity, "title", None)
    if title:
        uname = getattr(entity, "username", None)
        return f"{title}" + (f" (@{uname})" if uname else "") + f"  [id {entity.id}]"
    # user
    name = " ".join(filter(None, [getattr(entity, "first_name", ""),
                                   getattr(entity, "last_name", "")])).strip()
    uname = getattr(entity, "username", None)
    label = name or (f"@{uname}" if uname else f"id {entity.id}")
    return f"{label}  [id {entity.id}]"


def confirm(prompt):
    """Require the user to type 'yes' to proceed."""
    ans = input(f"{prompt}\nType 'yes' to proceed, anything else to cancel: ").strip().lower()
    return ans == "yes"


async def throttle(client, counter):
    """Sleep between actions; take a longer rest every N actions."""
    await asyncio.sleep(_cfg("DELAY_BETWEEN_ACTIONS", 3.0))
    every = _cfg("DELAY_EVERY_N", 20)
    if every and counter and counter % every == 0:
        rest = _cfg("LONG_REST_SECONDS", 60)
        print(f"  ...resting {rest}s to stay under flood limits...")
        await asyncio.sleep(rest)


async def safe_call(coro_factory, describe):
    """
    Run an API action, absorbing FloodWaitError by sleeping the required time
    and retrying once. Returns True on success, False on failure.
    coro_factory: a zero-arg function returning a fresh coroutine (so we can retry).
    """
    try:
        await coro_factory()
        return True
    except errors.FloodWaitError as e:
        wait = e.seconds + 5
        print(f"  Flood limit hit. Telegram asked to wait {e.seconds}s. Sleeping {wait}s...")
        await asyncio.sleep(wait)
        try:
            await coro_factory()
            return True
        except Exception as e2:
            print(f"  Failed after flood wait: {describe}: {e2}")
            return False
    except (errors.PeerFloodError, errors.UserDeactivatedBanError) as e:
        print(f"  Stopping: Telegram flagged the account ({e.__class__.__name__}). "
              f"Wait several hours before trying again.")
        raise
    except Exception as e:
        print(f"  Skipped {describe}: {e}")
        return False


# ----------------------------------------------------------------------
# Collectors
# ----------------------------------------------------------------------

async def collect_dialogs(client):
    """Fetch all dialogs once and bucket them."""
    channels, groups, users, bots = [], [], [], []
    async for dialog in client.iter_dialogs():
        ent = dialog.entity
        if isinstance(ent, Channel):
            if getattr(ent, "broadcast", False):
                channels.append(ent)          # broadcast channel
            else:
                groups.append(ent)            # supergroup
        elif isinstance(ent, Chat):
            groups.append(ent)                # legacy/basic group
        elif isinstance(ent, User):
            if getattr(ent, "bot", False):
                bots.append(ent)
            else:
                users.append(ent)
    return channels, groups, users, bots


# ----------------------------------------------------------------------
# Actions
# ----------------------------------------------------------------------

async def leave_entities(client, entities, kind):
    targets = [e for e in entities if not is_protected(e)]
    protected = [e for e in entities if is_protected(e)]

    if not targets:
        print(f"No {kind} to leave (after keep-list).")
        return

    print(f"\n=== Preview: leaving {len(targets)} {kind} ===")
    for e in targets:
        print("  - " + entity_label(e))
    if protected:
        print(f"\nProtected (kept): {len(protected)}")
        for e in protected:
            print("  * " + entity_label(e))

    if not confirm(f"\nLeave these {len(targets)} {kind}?"):
        print("Cancelled.")
        return

    done = 0
    for e in targets:
        ok = await safe_call(lambda e=e: client.delete_dialog(e),
                              f"leave {entity_label(e)}")
        if ok:
            done += 1
            print(f"  Left: {entity_label(e)}")
        await throttle(client, done)
    print(f"Done. Left {done}/{len(targets)} {kind}.")


async def clear_private_chats(client, users):
    targets = [u for u in users if not is_protected(u)]
    protected = [u for u in users if is_protected(u)]

    if not targets:
        print("No private chats to clear (after keep-list).")
        return

    print(f"\n=== Preview: clearing {len(targets)} private chats (delete for BOTH sides) ===")
    for u in targets:
        print("  - " + entity_label(u))
    if protected:
        print(f"\nProtected (kept): {len(protected)}")
        for u in protected:
            print("  * " + entity_label(u))

    print("\nNote: 'both sides' (revoke) works for most private chats. Telegram may not")
    print("allow revoking very old messages or messages to some accounts; those stay on")
    print("the other side. Your own copy is always removed.")

    if not confirm(f"\nDelete all messages in these {len(targets)} chats for both sides?"):
        print("Cancelled.")
        return

    done = 0
    for u in targets:
        # revoke=True => delete for the other person too, where allowed
        ok = await safe_call(
            lambda u=u: client.delete_dialog(u, revoke=True),
            f"clear chat with {entity_label(u)}")
        if ok:
            done += 1
            print(f"  Cleared: {entity_label(u)}")
        await throttle(client, done)
    print(f"Done. Cleared {done}/{len(targets)} private chats.")


async def clear_saved_messages(client):
    me = await client.get_me()
    print("\n=== Clear Saved Messages ===")
    print("This deletes ALL messages in your Saved Messages.")
    if not confirm("Clear your Saved Messages?"):
        print("Cancelled.")
        return

    total = 0
    batch = []
    async for msg in client.iter_messages("me"):
        batch.append(msg.id)
        if len(batch) >= 100:
            ok = await safe_call(
                lambda ids=batch[:]: client.delete_messages("me", ids, revoke=True),
                "delete saved batch")
            if ok:
                total += len(batch)
            batch = []
            await throttle(client, total)
    if batch:
        ok = await safe_call(
            lambda ids=batch[:]: client.delete_messages("me", ids, revoke=True),
            "delete saved batch")
        if ok:
            total += len(batch)
    print(f"Done. Deleted {total} saved messages.")


async def block_and_delete_bots(client, bots):
    targets = [b for b in bots if not is_protected(b)]
    protected = [b for b in bots if is_protected(b)]

    if not targets:
        print("No bots to block/delete (after keep-list).")
        return

    print(f"\n=== Preview: block & delete {len(targets)} bots ===")
    for b in targets:
        print("  - " + entity_label(b))
    if protected:
        print(f"\nProtected (kept): {len(protected)}")
        for b in protected:
            print("  * " + entity_label(b))

    if not confirm(f"\nBlock and delete the chat with these {len(targets)} bots?"):
        print("Cancelled.")
        return

    done = 0
    for b in targets:
        blocked = await safe_call(
            lambda b=b: client(functions.contacts.BlockRequest(id=b)),
            f"block {entity_label(b)}")
        # remove the chat too (both sides)
        await safe_call(
            lambda b=b: client.delete_dialog(b, revoke=True),
            f"delete bot chat {entity_label(b)}")
        if blocked:
            done += 1
            print(f"  Blocked & deleted: {entity_label(b)}")
        await throttle(client, done)
    print(f"Done. Blocked & deleted {done}/{len(targets)} bots.")


async def nuke_city(client, channels, groups, users, bots):
    """
    Nuke City (Clean Everything): runs every cleanup action in sequence.
    Requires an extra typed confirmation up front. Each sub-action still
    shows its own preview and its own confirmation, so you can cancel any
    individual step and continue with the rest.
    """
    print("\n" + "!" * 60)
    print("  NUKE CITY  -  CLEAN EVERYTHING")
    print("!" * 60)
    print("This will run ALL of the following, one after another:")
    print(f"  - Leave {len([c for c in channels if not is_protected(c)])} channels")
    print(f"  - Leave {len([g for g in groups if not is_protected(g)])} groups")
    print(f"  - Clear {len([u for u in users if not is_protected(u)])} private chats (both sides)")
    print("  - Clear ALL Saved Messages")
    print(f"  - Block & delete {len([b for b in bots if not is_protected(b)])} bots")
    if KEEP:
        print(f"\nYour keep-list ({len(KEEP)} entries) is still respected everywhere.")
    print("\nThis is drastic and mostly irreversible. Each step will still ask you")
    print("to confirm, so you can skip any single step and continue with the rest.")

    answer = input("\nType 'NUKE CITY' exactly to begin, anything else to cancel: ").strip()
    if answer != "NUKE CITY":
        print("Cancelled. Nothing was changed.")
        return

    print("\n>>> Step 1/5: Channels")
    await leave_entities(client, channels, "channels")
    print("\n>>> Step 2/5: Groups")
    await leave_entities(client, groups, "groups")
    print("\n>>> Step 3/5: Private chats")
    await clear_private_chats(client, users)
    print("\n>>> Step 4/5: Saved Messages")
    await clear_saved_messages(client)
    print("\n>>> Step 5/5: Bots")
    await block_and_delete_bots(client, bots)

    print("\n" + "=" * 60)
    print("  Nuke City complete.")
    print("=" * 60)


# ----------------------------------------------------------------------
# Menu
# ----------------------------------------------------------------------

MENU = """
============================================
  Telegram Manager
============================================
  1) Leave all channels
  2) Leave all groups
  3) Clear all private chats (delete both sides)
  4) Clear Saved Messages
  5) Block & delete all bots
  6) Refresh / re-scan account
  9) NUKE CITY  (clean everything above at once)
  0) Quit
--------------------------------------------
"""


async def main():
    creds = load_credentials()
    client = TelegramClient(
        creds.get("session_name", "tg_manager_session"),
        creds["api_id"],
        creds["api_hash"],
    )
    await client.start(phone=creds.get("phone") or None)
    me = await client.get_me()
    print(f"\nLogged in as {entity_label(me)}")

    print("Scanning your account (this can take a moment)...")
    channels, groups, users, bots = await collect_dialogs(client)
    print(f"Found: {len(channels)} channels, {len(groups)} groups, "
          f"{len(users)} private chats, {len(bots)} bots.")
    if KEEP:
        print(f"Keep-list active: {len(KEEP)} protected entries.")

    while True:
        print(MENU)
        choice = input("Choose an option: ").strip()
        try:
            if choice == "1":
                await leave_entities(client, channels, "channels")
            elif choice == "2":
                await leave_entities(client, groups, "groups")
            elif choice == "3":
                await clear_private_chats(client, users)
            elif choice == "4":
                await clear_saved_messages(client)
            elif choice == "5":
                await block_and_delete_bots(client, bots)
            elif choice == "6":
                print("Re-scanning...")
                channels, groups, users, bots = await collect_dialogs(client)
                print(f"Found: {len(channels)} channels, {len(groups)} groups, "
                      f"{len(users)} private chats, {len(bots)} bots.")
            elif choice == "9":
                await nuke_city(client, channels, groups, users, bots)
                # account state changed a lot; re-scan so the menu counts are fresh
                print("Re-scanning after Nuke City...")
                channels, groups, users, bots = await collect_dialogs(client)
                print(f"Found: {len(channels)} channels, {len(groups)} groups, "
                      f"{len(users)} private chats, {len(bots)} bots.")
            elif choice == "0":
                break
            else:
                print("Unknown option.")
        except (errors.PeerFloodError, errors.UserDeactivatedBanError):
            print("Account flagged by Telegram. Exiting to be safe.")
            break

    await client.disconnect()
    print("Disconnected. Bye.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nInterrupted.")
