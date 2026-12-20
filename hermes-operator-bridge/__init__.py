"""Hermes Operator Phone Bridge v1.2.0 — registers the 15-tool 'operator_phone' assistant toolset."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from functools import wraps
from pathlib import Path
from typing import Any

from .bridge import (
    BridgeError,
    GrantDeniedError,
    OperatorBridgeStore,
    open_store,
)

_log = logging.getLogger("hermes_cli.plugins.hermes_operator_bridge")


def _dumps(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _current_store() -> OperatorBridgeStore:
    try:
        from hermes_constants import get_hermes_home
        return open_store(get_hermes_home())
    except Exception:
        home = Path(os.environ.get("HERMES_HOME", str(Path.home() / ".hermes")))
        return open_store(home)


async def _dispatch_and_wait(
    operation: str,
    args: dict[str, Any],
    wait_seconds: float = 18.0,
) -> dict[str, Any]:
    store = await asyncio.to_thread(_current_store)
    queued = await asyncio.to_thread(store.enqueue_request, operation, args)
    req_id = queued["request_id"]
    deadline = time.monotonic() + max(1.0, min(float(wait_seconds), 30.0))
    while time.monotonic() < deadline:
        state = await asyncio.to_thread(store.get_request, req_id)
        if state is None:
            return {"status": "failed", "error": "Request disappeared."}
        if state["status"] == "succeeded":
            return {
                "status": "ok",
                "device_name": queued["device_name"],
                **state.get("result", {}),
            }
        if state["status"] in ("failed", "cancelled"):
            return {
                "status": state["status"],
                "error": state.get("error", "Phone reported an error."),
            }
        await asyncio.sleep(0.12)

    return {
        "status": "pending_timeout",
        "request_id": req_id,
        "message": (
            f"Paired phone '{queued['device_name']}' did not respond within {int(wait_seconds)}s. "
            "Make sure Hermes Operator is open or connected to this gateway."
        ),
    }


def register(ctx: Any) -> None:
    def add_tool(
        name: str,
        description: str,
        properties: dict[str, Any],
        required: list[str],
        handler: Any,
    ) -> None:
        @wraps(handler)
        async def guarded(args: dict[str, Any], **kwargs: Any) -> str:
            try:
                return await handler(args or {})
            except GrantDeniedError as exc:
                return _dumps({"status": "permission_required", "error": str(exc)})
            except (BridgeError, ValueError) as exc:
                return _dumps({"status": "failed", "error": str(exc)})
            except Exception as exc:
                _log.exception("Hermes Operator tool %s failed: %s", name, exc)
                return _dumps({"status": "failed", "error": "Phone bridge call failed."})

        full_desc = (
            description
            + " Write out the relevant result clearly in your reply because raw tool JSON is hidden from the user."
        )
        ctx.register_tool(
            name=name,
            toolset="operator_phone",
            is_async=True,
            schema={
                "name": name,
                "description": full_desc,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                    "additionalProperties": False,
                },
            },
            handler=guarded,
        )

    async def handle_devices(_args: dict[str, Any]) -> str:
        store = await asyncio.to_thread(_current_store)
        devices = await asyncio.to_thread(store.list_devices)
        return _dumps({
            "status": "ok",
            "profile": store.profile,
            "devices": devices,
            "setup_hint": (
                None if devices else
                "No Android phone paired yet. Open Hermes Operator Settings → OPTIONAL PACKAGES → Pair Phone."
            ),
        })

    async def handle_status(args: dict[str, Any]) -> str:
        return _dumps(await _dispatch_and_wait("device.status", args))

    async def handle_contacts(args: dict[str, Any]) -> str:
        return _dumps(await _dispatch_and_wait("contacts.search", {
            "query": str(args.get("query", "")).strip(),
            "limit": max(1, min(int(args.get("limit", 8)), 15)),
        }))

    async def handle_calendar_events(args: dict[str, Any]) -> str:
        return _dumps(await _dispatch_and_wait("calendar.events", {
            "days_ahead": max(1, min(int(args.get("days_ahead", 7)), 31)),
            "limit": max(1, min(int(args.get("limit", 15)), 40)),
        }))

    async def handle_calendar_create(args: dict[str, Any]) -> str:
        return _dumps(await _dispatch_and_wait("calendar.create", {
            "title": str(args.get("title", "")).strip(),
            "start_epoch_ms": int(args.get("start_epoch_ms", 0)),
            "end_epoch_ms": int(args.get("end_epoch_ms", 0)),
            "location": str(args.get("location", "")).strip(),
            "description": str(args.get("description", "")).strip(),
        }))

    async def handle_notifications(args: dict[str, Any]) -> str:
        return _dumps(await _dispatch_and_wait("notifications.list", {
            "kind": str(args.get("kind", "all")).strip().lower(),
            "limit": max(1, min(int(args.get("limit", 15)), 30)),
        }))

    async def handle_alarm_create(args: dict[str, Any]) -> str:
        return _dumps(await _dispatch_and_wait("alarm.create", {
            "hour": int(args["hour"]),
            "minute": int(args["minute"]),
            "label": str(args.get("label", "")).strip(),
        }))

    async def handle_timer_start(args: dict[str, Any]) -> str:
        return _dumps(await _dispatch_and_wait("timer.start", {
            "seconds": max(1, int(args["seconds"])),
            "label": str(args.get("label", "")).strip(),
        }))

    async def handle_draft_sms(args: dict[str, Any]) -> str:
        return _dumps(await _dispatch_and_wait("sms.draft", {
            "to": str(args["to"]).strip(),
            "recipient_name": str(args.get("recipient_name", "")).strip(),
            "message": str(args["message"]).strip(),
        }))

    async def handle_phone_action(args: dict[str, Any]) -> str:
        act = str(args["action"]).strip().lower()
        op_map = {
            "open_dialer": "phone.open_dialer",
            "launch_app": "apps.launch",
            "list_apps": "apps.list",
            "dismiss_notifications": "notifications.dismiss",
        }
        if act not in op_map:
            raise ValueError("action must be one of: open_dialer, launch_app, list_apps, dismiss_notifications")
        return _dumps(await _dispatch_and_wait(op_map[act], {
            "target": str(args.get("target", "")).strip(),
        }))

    async def handle_hardware_control(args: dict[str, Any]) -> str:
        act = str(args["action"]).strip().lower()
        if act in ("flashlight_on", "flashlight_off"):
            return _dumps(await _dispatch_and_wait("hardware.flashlight", {
                "enabled": act == "flashlight_on",
            }))
        if act == "set_volume":
            return _dumps(await _dispatch_and_wait("hardware.volume", {
                "stream": str(args.get("stream", "media")).strip().lower(),
                "percent": max(0, min(int(args.get("percent", 50)), 100)),
            }))
        if act == "set_ringer":
            return _dumps(await _dispatch_and_wait("hardware.ringer", {
                "mode": str(args.get("mode", "normal")).strip().lower(),
            }))
        if act == "open_settings_panel":
            return _dumps(await _dispatch_and_wait("hardware.panel", {
                "panel": str(args.get("panel", "internet")).strip().lower(),
            }))
        raise ValueError("action must be one of: flashlight_on, flashlight_off, set_volume, set_ringer, open_settings_panel")

    async def handle_media_control(args: dict[str, Any]) -> str:
        act = str(args["action"]).strip().lower()
        if act in ("play", "pause", "play_pause", "next", "previous", "stop"):
            return _dumps(await _dispatch_and_wait("media.transport", {"command": act}))
        if act == "play_search":
            return _dumps(await _dispatch_and_wait("media.play_search", {
                "query": str(args.get("query", "")).strip(),
            }))
        raise ValueError("action must be one of: play, pause, play_pause, next, previous, stop, play_search")

    async def handle_navigate_or_open(args: dict[str, Any]) -> str:
        act = str(args["action"]).strip().lower()
        if act == "navigate":
            return _dumps(await _dispatch_and_wait("nav.directions", {
                "destination": str(args.get("target", "")).strip(),
                "mode": str(args.get("travel_mode", "driving")).strip().lower(),
            }))
        if act == "search_map":
            return _dumps(await _dispatch_and_wait("nav.search_map", {
                "query": str(args.get("target", "")).strip(),
            }))
        if act == "open_url":
            return _dumps(await _dispatch_and_wait("nav.open_url", {
                "url": str(args.get("target", "")).strip(),
            }))
        raise ValueError("action must be one of: navigate, search_map, open_url")

    async def handle_clipboard_or_share(args: dict[str, Any]) -> str:
        act = str(args["action"]).strip().lower()
        text_val = str(args.get("text", ""))
        title_val = str(args.get("title", "")).strip()
        if act == "copy":
            return _dumps(await _dispatch_and_wait("clipboard.copy", {"text": text_val, "label": title_val}))
        if act == "share":
            return _dumps(await _dispatch_and_wait("clipboard.share", {"text": text_val, "title": title_val}))
        raise ValueError("action must be one of: copy, share")

    async def handle_speak_aloud(args: dict[str, Any]) -> str:
        return _dumps(await _dispatch_and_wait("voice.speak", {
            "text": str(args.get("text", "")).strip(),
        }))

    add_tool(
        "operator_devices",
        "List Android phones paired via Hermes Operator Launcher and see which device capability grants are enabled.",
        {},
        [],
        handle_devices,
    )
    add_tool(
        "operator_device_status",
        "Read live status from the user's paired Android phone: battery percentage, charging state, ringer mode, media/ring volume percentages, torch state, next scheduled alarm, and cellular call phase.",
        {},
        [],
        handle_status,
    )
    add_tool(
        "operator_contacts_search",
        "Search contacts on the user's paired Android phone by name or phone digits (returns up to 15 matching names and phone numbers).",
        {
            "query": {"type": "string", "description": "Contact name or digits to match (empty returns starred/favorite contacts)."},
            "limit": {"type": "integer", "description": "Max contacts to return (1-15, default 8)."},
        },
        [],
        handle_contacts,
    )
    add_tool(
        "operator_calendar_events",
        "Read upcoming calendar events from the user's paired Android phone.",
        {
            "days_ahead": {"type": "integer", "description": "Number of days ahead to inspect (1-31, default 7)."},
            "limit": {"type": "integer", "description": "Maximum events to return (1-40, default 15)."},
        },
        [],
        handle_calendar_events,
    )
    add_tool(
        "operator_calendar_create",
        "Open a pre-filled new calendar event on the user's paired Android phone so they can save it in 1 tap.",
        {
            "title": {"type": "string", "description": "Event title."},
            "start_epoch_ms": {"type": "integer", "description": "Start timestamp in Unix epoch milliseconds."},
            "end_epoch_ms": {"type": "integer", "description": "End timestamp in Unix epoch milliseconds."},
            "location": {"type": "string", "description": "Optional event location or meeting link."},
            "description": {"type": "string", "description": "Optional event notes."},
        },
        ["title", "start_epoch_ms", "end_epoch_ms"],
        handle_calendar_create,
    )
    add_tool(
        "operator_notifications_list",
        "List active phone notification summaries currently visible on the user's paired Android phone (messages, missed calls, alerts).",
        {
            "kind": {"type": "string", "enum": ["all", "messages", "calls", "alerts"], "description": "Filter by notification category (default 'all')."},
            "limit": {"type": "integer", "description": "Maximum items (1-30, default 15)."},
        },
        [],
        handle_notifications,
    )
    add_tool(
        "operator_alarm_create",
        "Create an alarm in the Android Clock app on the user's paired phone.",
        {
            "hour": {"type": "integer", "description": "Hour in 24-hour format (0-23)."},
            "minute": {"type": "integer", "description": "Minute (0-59)."},
            "label": {"type": "string", "description": "Optional alarm label."},
        },
        ["hour", "minute"],
        handle_alarm_create,
    )
    add_tool(
        "operator_timer_start",
        "Start a countdown timer on the user's paired Android phone.",
        {
            "seconds": {"type": "integer", "description": "Countdown duration in seconds."},
            "label": {"type": "string", "description": "Optional timer label."},
        },
        ["seconds"],
        handle_timer_start,
    )
    add_tool(
        "operator_draft_sms",
        "Prepare an SMS text message on the user's paired Android phone and open their Messages app pre-filled with the recipient and body so they can review and tap Send. Never claim the SMS was already sent.",
        {
            "to": {"type": "string", "description": "Recipient phone number (use operator_contacts_search first if you only have a name)."},
            "recipient_name": {"type": "string", "description": "Optional recipient display name."},
            "message": {"type": "string", "description": "Draft SMS text body."},
        },
        ["to", "message"],
        handle_draft_sms,
    )
    add_tool(
        "operator_phone_action",
        "Trigger a launcher action on the user's paired Android phone: open the full-screen T9 dialer pre-loaded with a phone number ('open_dialer'), launch an installed Android app ('launch_app'), search installed apps ('list_apps'), or clear notifications in a category ('dismiss_notifications' with target 'messages', 'calls', or 'alerts').",
        {
            "action": {"type": "string", "enum": ["open_dialer", "launch_app", "list_apps", "dismiss_notifications"], "description": "Action to perform on the paired Android phone."},
            "target": {"type": "string", "description": "Phone number for 'open_dialer', app name/package for 'launch_app', optional search filter for 'list_apps', or category ('messages'|'calls'|'alerts') for 'dismiss_notifications'."},
        },
        ["action"],
        handle_phone_action,
    )
    add_tool(
        "operator_hardware_control",
        "Control phone hardware and system panels like a native Phone Assistant: toggle the LED flashlight ('flashlight_on' / 'flashlight_off'), adjust volume percentage ('set_volume'), set ringer/vibrate mode ('set_ringer'), or pop open a quick settings panel ('open_settings_panel' for 'internet', 'wifi', 'bluetooth', 'volume', 'nfc').",
        {
            "action": {"type": "string", "enum": ["flashlight_on", "flashlight_off", "set_volume", "set_ringer", "open_settings_panel"], "description": "Hardware or quick-settings operation."},
            "stream": {"type": "string", "enum": ["media", "ring", "alarm", "call"], "description": "Audio stream for 'set_volume' (default 'media')."},
            "percent": {"type": "integer", "description": "Target volume 0-100 for 'set_volume'."},
            "mode": {"type": "string", "enum": ["normal", "vibrate", "silent"], "description": "Ringer mode for 'set_ringer'."},
            "panel": {"type": "string", "enum": ["internet", "wifi", "bluetooth", "volume", "nfc"], "description": "Settings panel for 'open_settings_panel'."},
        },
        ["action"],
        handle_hardware_control,
    )
    add_tool(
        "operator_media_control",
        "Control music, podcast, or video playback on the user's paired Android phone ('play', 'pause', 'play_pause', 'next', 'previous', 'stop'), or start playing music/media matching a voice query ('play_search', e.g. artist, playlist, song, or genre).",
        {
            "action": {"type": "string", "enum": ["play", "pause", "play_pause", "next", "previous", "stop", "play_search"], "description": "Media playback command."},
            "query": {"type": "string", "description": "Music/podcast search query when action is 'play_search'."},
        },
        ["action"],
        handle_media_control,
    )
    add_tool(
        "operator_navigate_or_open",
        "Start turn-by-turn GPS navigation ('navigate'), search nearby places on Maps ('search_map'), or open an HTTP/HTTPS web page ('open_url') on the user's paired Android phone.",
        {
            "action": {"type": "string", "enum": ["navigate", "search_map", "open_url"], "description": "Navigation or browser action."},
            "target": {"type": "string", "description": "Destination address/place for 'navigate'/'search_map', or full https:// URL for 'open_url'."},
            "travel_mode": {"type": "string", "enum": ["driving", "walking", "bicycling", "transit"], "description": "Optional travel mode for 'navigate' (default 'driving')."},
        },
        ["action", "target"],
        handle_navigate_or_open,
    )
    add_tool(
        "operator_clipboard_or_share",
        "Copy text/code/links directly to the user's Android phone clipboard ('copy') or open the native Android Share Sheet ('share') to send content to any app.",
        {
            "action": {"type": "string", "enum": ["copy", "share"], "description": "Clipboard copy or Android Share Sheet."},
            "text": {"type": "string", "description": "Text, code, or URL to copy or share."},
            "title": {"type": "string", "description": "Optional label or share dialog title."},
        },
        ["action", "text"],
        handle_clipboard_or_share,
    )
    add_tool(
        "operator_speak_aloud",
        "Speak a concise voice response out loud through the paired Android phone's Text-to-Speech engine (useful when the user asked hands-free or requested a spoken announcement).",
        {
            "text": {"type": "string", "description": "Short, natural spoken sentence(s) to read aloud on the phone."},
        },
        ["text"],
        handle_speak_aloud,
    )


register_tools = register
__all__ = ["register", "register_tools"]
