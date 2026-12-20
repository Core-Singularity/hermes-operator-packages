# Hermes Operator Phone Bridge (`hermes-operator-bridge` v1.2.0)

Optional Hermes Agent (`>= 0.22.2` / `0.23.6+`) companion package for **Hermes Operator (Android Launcher & Phone Assistant)**.

Hermes Operator works out-of-the-box with any stock Hermes server. Installing this optional package adds a reverse-tunneled, permission-gated **15-tool Phone Assistant toolset (`operator_phone`)** so your Hermes agents can replace your phone's default Digital Assistant (`ACTION_ASSIST` / `VOICE_COMMAND` floating overlay) and control authorized Android capabilities over the launcher's outbound authenticated connection (works over LAN, Tailscale, and 5G cellular NAT).

## Tools Provided (`operator_phone` toolset — 15 Tools)

| Tool | Required Phone Grant | Behavior |
|---|---|---|
| `operator_devices` | *(none)* | Lists paired Android devices and currently enabled grants |
| `operator_device_status` | `status` | Battery %, charging state, ringer mode, media/ring volume %, flashlight state, next alarm, call phase |
| `operator_hardware_control` | `hardware` | Toggle LED flashlight (`flashlight_on`/`flashlight_off`), set stream volume % (`set_volume`), set ringer/vibrate (`set_ringer`), or open floating Wi-Fi/Bluetooth/Internet panels (`open_settings_panel`) |
| `operator_media_control` | `media` | Control active playback (`play`, `pause`, `play_pause`, `next`, `previous`, `stop`) or play music/podcasts from a search query (`play_search`) |
| `operator_navigate_or_open` | `navigation` | Start turn-by-turn GPS navigation (`navigate`), search nearby places on Maps (`search_map`), or open web URLs (`open_url`) |
| `operator_clipboard_or_share` | `clipboard` | Copy text/code/links to the phone clipboard (`copy`) or open the native Android Share Sheet (`share`) |
| `operator_speak_aloud` | `voice` | Speak concise hands-free responses aloud via Android Text-to-Speech |
| `operator_contacts_search` | `contacts` | Search matching phone contacts by name or digits (never uploads whole address book) |
| `operator_calendar_events` | `calendar` | Read upcoming events from the Android Calendar provider |
| `operator_calendar_create` | `calendar` | Open a pre-filled Calendar event insert screen on the phone |
| `operator_notifications_list` | `notifications` | List active notification headlines (`messages`, `calls`, `alerts`) from `HermesNotificationListener` |
| `operator_alarm_create` | `alarms` | Set an alarm in the user's Android Clock app |
| `operator_timer_start` | `alarms` | Start a countdown timer in the user's Android Clock app |
| `operator_draft_sms` | `telephony` | Open Android Messages pre-filled with recipient & body for 1-tap review & Send (never sends silently) |
| `operator_phone_action` | `telephony` / `apps` / `notifications` | Open T9 dialer pre-loaded (`open_dialer`), launch an installed app (`launch_app`), search apps (`list_apps`), or clear notifications by category (`dismiss_notifications`) |

## Replacing Android's Default Digital Assistant

In **Hermes Operator → Settings (⚙) → OPTIONAL PACKAGES**, tap **SET DEFAULT ASSISTANT →** and select **Hermes Operator**. Holding the Side/Power button, swiping from the corner, or pressing a headset mic button opens the floating **Hermes Assistant** overlay right over any foreground app without leaving what you're doing.

## Security & Privacy Model

- **Zero default access:** All 12 capability grants default to **OFF** until explicitly toggled on in **Settings → OPTIONAL PACKAGES**.
- **Hashed device tokens:** The server stores only the SHA-256 digest of `X-Hermes-Operator-Device-Token` inside `<profile>/plugin-data/hermes-operator-bridge/bridge.db` (`0600`).
- **Instant revocation:** Turning off a grant or unpairing immediately cancels any pending requests for that capability; records auto-prune after 24 hours.
- **Zero external Python dependencies:** Uses only Python 3 standard library (`sqlite3` WAL, `hashlib`, `hmac`, `secrets`) plus Hermes's built-in FastAPI router.
