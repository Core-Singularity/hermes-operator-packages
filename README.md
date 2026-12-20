# Hermes Operator — Official Optional Server Packages

Official open-source companion packages for **[Hermes Operator](https://coresingularity.com/hermes-operator.html)** (Android Launcher & Self-Hosted AI Command Center by **Core Singularity**) running against **[Hermes Agent](https://github.com/NousResearch/hermes-agent)** (`>= 0.22.2` / `0.23.6+`).

Hermes Operator works out of the box with stock Hermes servers. Packages in this repository are **100% optional** and let operators extend their Hermes server with opt-in mobile integrations or contribute community extensions.

---

## Available Packages

| Package | Subdirectory | Version | Description |
|---|---|---|---|
| **[Hermes Operator Phone Bridge](./hermes-operator-bridge)** | `hermes-operator-bridge` | `1.2.0` | Permission-gated 15-tool `operator_phone` toolset across 12 opt-in Android capability grants (all default **OFF**) over the phone's outbound authenticated connection (LAN, Tailscale, 5G). |

---

## How to Install `hermes-operator-bridge`

### Option A — One-Tap Install from Hermes Operator on Android
1. Open **Hermes Operator → Settings (`⚙`) → OPTIONAL PACKAGES**.
2. Enter the package identifier:
   ```text
   https://github.com/Core-Singularity/hermes-operator-packages#hermes-operator-bridge
   ```
3. Tap **INSTALL ON HERMES SERVER**, then tap **PAIR THIS PHONE** and toggle on only the capability categories you want your agents to use.

### Option B — Install via Hermes CLI on Your Server
```bash
hermes plugins install https://github.com/Core-Singularity/hermes-operator-packages#hermes-operator-bridge --enable
```

To uninstall at any time:
```bash
hermes plugins uninstall hermes-operator-bridge
```
*(Or use **UNINSTALL PACKAGE FROM SERVER** inside **Settings → OPTIONAL PACKAGES** in the Android app.)*

---

## Documentation & Support

- **Operator Wiki & Full Setup Guide:** https://coresingularity.com/hermes-operator-wiki.html
- **Product Overview:** https://coresingularity.com/hermes-operator.html
- **Privacy Policy:** https://coresingularity.com/hermes-operator-privacy.html
