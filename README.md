# IR Pro

<img src="brand/icon.svg" alt="IR Pro" width="96" height="96">

**Build infrared remotes that work the way your appliance does.**

[English](README.md) · [Español](docs/README.es.md) · [Latest stable release](https://github.com/K320X/ir-pro/releases/latest)

IR Pro is a visual remote editor for Home Assistant. Learn ordinary commands, capture complete air conditioner settings, and combine both in one editable remote. Buttons, displays, folders and real Home Assistant entities stay together in one place.

<img src="docs/images/remote-states-en.jpg" alt="Example air conditioner remote with a display, temperature, mode, fan and swing controls, plus a table of learned states and their entities" width="720">

*An air conditioner remote with estimated settings and learned states. Screenshots use fictional example devices and readings.*

## Why an infrared remote needs more than buttons

A learned code is not always a simple instruction such as “increase temperature.” Some air conditioner protocols include mode, temperature and fan speed in the same transmission. A code learned while pressing **+** at **Heat · 24 °C · Fan 3** may replay that combination later, even if the appliance is currently cooling. Calling the recording “temperature up” does not change what it contains. The [ESPHome LG implementation](https://github.com/esphome/esphome/blob/dev/esphome/components/climate_ir_lg/climate_ir_lg.cpp) illustrates combined setting messages, separate swing commands and distinct power-on messages.

This makes a remote made only of named recordings easy to misunderstand. At the other extreme, placing every combination in a separate script or dashboard button creates a growing list to organize and maintain. A protocol-specific climate integration can generate supported combinations, but it needs an implementation compatible with the appliance; [ESPHome documents its supported IR climate platforms](https://esphome.io/components/climate/climate_ir/).

IR Pro makes the recording's meaning explicit:

| What the physical command does | Configure it in IR Pro | What is sent |
| --- | --- | --- |
| Performs one independent action, such as mute or light | A learned button or **Independent action** | That action's own recording |
| Applies several settings together, such as power, mode, temperature and fan | **Remote settings** | The learned recording matching those settings |
| Handles some settings together and others separately | Combine both behaviors in the same remote | A complete-state recording for linked settings; separate recordings for independent controls |

For example, an air conditioner can use **Remote settings** for mode, temperature, fan and power, while swing and light remain **Independent actions**. Changing swing then uses its own learned command. Swing is excluded from the combined recording's name and matching fields instead of creating unnecessary complete-state combinations.

**Guided learning** checks the signals themselves. Supported AC profiles can generate additional combinations. Other remotes can keep the exact captures and learn more as needed.

## One remote, different kinds of controls

<img src="docs/images/state-actions-en.jpg" alt="Function editor showing the choice between remote settings and an independent action" width="720">

*Choose whether a control participates in the combined settings or has its own independent recording.*

- **Buttons** send a learned signal or change a linked setting.
- **Dual-action buttons** keep two actions in one tile, with separate names, icons and colors. A learned on/off pair exposes one Home Assistant switch.
- **Folders** reveal modes, fan speeds, swing positions or your own grouped controls. Configure two to five fan speeds, optional automatic fan mode, up to six fixed swing positions, oscillation and disabled swing.
- **Displays** show the estimated remote settings at a configurable size. If the transmitter publishes temperature or humidity sensors on its Home Assistant device, their available readings appear separately as room measurements. Missing or unavailable readings are simply omitted.
- **Starting layouts** provide editable air conditioner and television remotes. They are applied only when creating a device; changing an existing icon never replaces its controls.

Open a remote’s three-dot menu and select **Change name, icon and color**. Choose the icon color and row color separately. The preview shows the row with a lighter tint than the transmitter header. Select **Save** to keep your changes. A copy starts with the same colors and can be edited independently.

Open a transmitter’s three-dot menu and choose **Change name and color** to set its icon and header separately. For both transmitters and remotes, **Match icon** ties the background to the icon color. **Neutral** restores the original background. Choose **Theme color** to follow Home Assistant’s accent color.

The interface follows the Home Assistant user's language: **English and Spanish** are available, with English as the fallback. Number formatting follows the selected interface language. Your remote names, labels and entity IDs are not translated or renamed automatically.

### Set up a new air conditioner

Open **Add device** and select either AC icon. Choose **Create remote** for the usual template or **Learn remote** to set up the actual modes, temperature limits, speeds and vane positions. Aim only for each final key press. Use **Previous step** to repeat a capture or **Skip step** to continue. Review the proposed layout, independent actions and number of complete states before creating the remote. Existing remotes keep their settings and entity IDs.

The [profile table](docs/protocols.md) lists 38 capture profiles, including submodels and repeated signals. The guide recognizes specific LG, Gree, Midea, Haier, AUX/Electra, Daikin, Mitsubishi Electric, TCL, Panasonic, Samsung, Mitsubishi Heavy, Fujitsu/General, Toshiba, Carrier, Hisense/Kelon, Whirlpool, Hitachi, Sharp, Kelvinator and Coolix formats. Compatible Electrolux YAL1F packets use the Gree profile. Additional keys that cannot be isolated stay pending. Test the actual appliance before using automations.

IR Pro verifies Home Assistant registrations and availability after setup or duplication. **Check again** refreshes the counts without making a second copy.

### Scheduling power on and off

Use Home Assistant for schedules. The guide skips the remote clock and timer. Existing timer buttons retain their recording and entity ID. For example, schedule a tested Heat at 24 °C state at 06:00 and the Off state at 08:00. If power is a toggle, verify the actual power state before pressing it.

### Button by mode

Select **Button by mode** in the control editor. For Jet Mode, choose **One action**, record a signal in Cool and another in Heat, and leave the other modes unassigned. Each press repeats the signal for the current mode. The button is greyed out in unassigned modes. You can explicitly reuse a signal across modes if the appliance supports it.

Choose **Dual action** to learn separate activation and deactivation commands for each mode. One action creates a `button` entity for each dedicated signal. A pair creates a `switch` entity and requires both recordings. Only entities mapped to the mode shown in IR Pro are available. Each press replays the exact recording, including any temperature or fan settings sent by the original remote. IR Pro cannot confirm the resulting appliance state.

### Guided learning for an existing LG remote

Open **Guided learning** under **Current state**. Select **Set up remote** to review limits or **Start** to begin listening. Set up power, mode, temperature and fan as remote settings. Use independent swing for the LG2 test. No brand entry is required.

1. Choose Cool or Heat with whole-degree steps and three or five fan speeds for LG2 detection. Set automatic fan, fixed swing positions, continuous movement and stop to match your remote. The total is shown before you start.
2. Select **Start**. Prepare changes while facing away from the receiver. Point at the receiver only for the requested press. Repeat **Previous step** as often as needed. A green flash confirms reception only.
3. Review the result and select **Save**. You can deactivate the profile later. Existing states and entities remain available. Independent swing captures only fill empty slots.

**LG protocol recognized** means the climate packets matched the expected timing, checksum and commands, including power on and adjustment at the same target. IR Pro generates supported commands on demand (whole degrees from 16 to 30 °C). With the remote off, changing temperature just prepares the next start. Test the response of the actual unit before relying on automation.

**Partial learning** saves matching actions without guessing missing codes. Use **Learn state** for a power-on recording and **Learn adjustment** with the remote already on. Both can coexist at the same target. Repeat incompatible steps before saving or they will be skipped. Individual state entities always replay their own recordings.

Native receivers provide signal timings to IR Pro directly. For recordings made by Broadlink, detection reads the [Broadlink learned codes](https://www.home-assistant.io/integrations/broadlink/#learned-codes-storage-location) locally for the receiver and samples you selected. It never writes to the Broadlink file. If the file is unavailable, the profile uses native captures only. The protocol is documented by [ESPHome](https://github.com/esphome/esphome/blob/dev/esphome/components/climate_ir_lg/climate_ir_lg.cpp).

### Automate a complete setting

With an active, verified AC profile, expand **States and entities** below **Current state**. Search by mode, temperature, fan or entity ID. Copy the ID and use **Button → Press** (`button.press`) in a Home Assistant automation. Selecting a row previews the setting without sending IR. The list opens on demand and shows ten results per page. The current state's learning controls stay visible.

<img src="docs/images/state-entities-en.png" alt="Six Heat settings at 26 °C with their Home Assistant button IDs, a search field and copy buttons" width="720">

With absolute power control, each generated button sends a complete power-on command with the selected settings, even if the display already says On. For example, request Heat at 26 °C with Fan 3. After 30 minutes, check the room temperature sensor again and request 28 °C only if the room is still too cold. Use **Off** to stop. Dry and Fan have no target temperature. LG2 keeps swing and light separate. Other profiles can include swing in each state.

For the supported Hisense/Kelon and Whirlpool power keys, use **Adjust** to change settings without pressing power. The separate **Toggle power** button can turn the unit on or off. Check the actual power state before automating this button.

Existing recordings keep their IDs and commands. A matching learned power button covers that combination. **Generated** entries come from the profile and require no individual recording. A remote with three 16–30 °C modes, two modes without a target and six fan choices has 282 on combinations and one off button. The guide checks a sample of commands. Test the modes and speeds you rely on with your actual unit.

### Learn a complete state

The default range in Heat, Cool and Auto is **16–30 °C**. Use **Set up remote → Save limits** to change the range or select half-degree steps per mode without repeating the guide. Dry and Fan have no target temperature. Only choose settings supported by the physical remote. Saved signals and entity IDs stay intact.

1. Set the desired combination in IR Pro, for example **Heat · 24 °C · Fan 3**. Configure the same settings on the original remote.
2. Select **Learn state**. The suggested state name is editable.
3. For an on state, start with the original remote off, point it at the selected receiver and press **On** with the intended settings. For the off state, press **Off**. A temperature or fan key may omit the instruction to turn the appliance on.
4. Save when the signal arrives. Testing it is optional.
5. New states appear at the top of the table next to their `button` entities. Copy an entity ID for an automation or script.

During **Relearn signal**, select **Cancel** to stop listening and try again. After reception, **Cancel** discards the new capture. Only **Save signal** replaces the previous recording, keeping the same entity.

<img src="docs/images/state-learning-en.jpg" alt="Learn state dialog with an editable suggested name, the entity to be created and an active listening indicator" width="720">

*Prepare the original remote, start listening, and capture the exact command for those settings.*

**Off is one state.** It does not need a separate recording for every temperature, mode or fan speed. Preparing other settings while the remote is off does not turn the appliance on.

**Send remote settings signal** uses the current settings. With a guided profile active it requests an adjustment when on, or off when off. Without a matching command IR Pro sends nothing. Independent controls keep their own signals.

Learn independent commands inside their function or folder editor. They have their own signals and entities, and do not appear in the complete-state table. After a successful send, only their declared setting changes in the estimated display. This behavior also supports independent power or temperature controls when that matches the physical protocol.

Each state recording retains the fields it controls. Changing a folder to independent does not silently reinterpret an older, broader recording: IR Pro only sends recordings whose field scope matches the current configuration. When all settings are independent, there is no combined state to learn.

### Ordinary remotes stay simple

<img src="docs/images/tv-remote-en.jpg" alt="Editable television starting layout with a dual-action power button, volume, channel, source and compact numeric keys" width="420">

*The television layout uses individually learned commands, without an air conditioner state panel.*

Choose the television icon to start with a compact three-column layout: dual-action power, volume, mute, channel, source and digits 1–9, with 0 centered below. Both air conditioner icons choose the same air conditioner layout, including a display and configurable folders. Every starting control can be edited, replaced or removed.

## Installation

IR Pro requires **Home Assistant 2026.10 or later** and administrator access for setup and editing. First configure a [Home Assistant infrared adapter](https://www.home-assistant.io/connectivity/infrared/), a [Broadlink remote](https://www.home-assistant.io/integrations/broadlink/#remote) or a [compatible Wi-Fi adapter](#wi-fi-adapters). Check that the transmitter is available in Home Assistant.

<!-- ha-marketplace:exclude-start -->

1. Search for **IR Pro** in **Marketplace** (Home Assistant 2026.11 or later) or **HACS** (2026.10).
2. If it is missing, use the button below and accept the prompt to add a custom repository. You can also open **Custom repositories** in the menu and add `https://github.com/K320X/ir-pro` as an **Integration**.
3. Download the latest stable version. Restart Home Assistant if prompted.

[![Open IR Pro in Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=K320X&repository=ir-pro&category=integration)

<!-- ha-marketplace:exclude-end -->

### First setup

Open **Settings → Devices & services → Add integration → IR Pro**. Then open **IR Pro** in the sidebar and choose **Add transmitter**. One installation manages all rooms. Your first panel starts empty. The example remotes in the screenshots are for illustration.

[![Set up IR Pro](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=ir_pro)

### Choose where to send and where to learn

1. In **Add transmitter**, select the adapter in the room with the appliance. IR Pro keeps existing Broadlink remotes and their identifiers. You do not need to add them again.
2. In **Learning receiver**, choose where you will point the original remote. IR Pro suggests a receiver on the same adapter when it can identify one. You can also use a different receiver, including a Broadlink in another room.
3. Choose **Send only** to start without a receiver. Open **⋮ → Duplicate device** on an existing remote and select the new transmitter. To learn additional signals later, open the transmitter's **⋮ → Learning receiver**. Changing the receiver keeps existing recordings and automation entities.

For example, use the Broadlink in the office to learn a button for a living room proxy. Point the original remote at the office Broadlink. When you press the saved button, the living room proxy sends the signal. Room temperature and humidity still come from the transmitter's device.

IR Pro itself requires no YAML, browser token or manufacturer account. Some adapters need additional configuration in their own integration or firmware.

### Wi-Fi adapters

Set up the adapter in Home Assistant first. Then open **IR Pro → Add transmitter**. You can use a separate learning receiver with any of these transmitters.

| Adapter | Setup and limits |
| --- | --- |
| Tuya Wi-Fi / Smart Life | Use [Tuya Local](https://github.com/make-all/tuya-local#irrf-blasters) or a [LocalTuya version with raw_b64](https://github.com/xZetsubou/hass-localtuya/blob/master/custom_components/localtuya/remote.py). For learning, enable the IR `remote` entity. IR Pro pairs it with the native `infrared` emitter when available. Cloud-only devices and RF commands are unsupported. |
| Tasmota-IR | Enable [Tasmota discovery](https://www.home-assistant.io/integrations/tasmota/) over MQTT with `SetOption19 0`. Use [Tasmota-IR](https://tasmota.github.io/docs/Tasmota-IR/) with `IRSend` and an individual topic. To learn, configure `IRrecv` and run `SetOption58 1` in the device console. Expand **Tasmota devices** and select the IR hardware yourself. Other Tasmota devices can appear in the list. |
| Xiaomi Mi IR | Configure [Xiaomi IR Remote](https://www.home-assistant.io/integrations/xiaomi_miio/#xiaomi-ir-remote) through `xiaomi_miio`. The supported model IDs are `chuangmi.ir.v2`, `chuangmi.remote.v2`, `chuangmi.remote.h102a03` and `chuangmi.remote.h102c01`. Learning reuses the configured slot on the device. Save any previous capture you need before using that slot. IR Pro keeps its own copy of each recording. |

Test a single button first. Tuya uses 38 kHz. Xiaomi can represent up to 16 distinct pulse lengths after allowing for small measurement differences. Long AC frames may exceed a device's capture buffer. If Tasmota does not confirm a command, check the appliance before repeating it. IR Pro never retries a toggle automatically.

## Edit, learn and automate

1. Add a recognized transmitter, then create a device with its name and icon.
2. Open **Edit remote** to adjust the starting layout or add a function.
3. For an ordinary learned action, select **Learn from original remote**, point the original remote at the selected receiver and press the required key.
4. Select **Save changes** after reception. **Test signal** is optional and transmits only when selected.
5. Use the function or saved state's entity in Home Assistant automations and scripts.

A learned dual-action control exposes **one `switch` entity with two separately captured signals**. `switch.turn_on` runs Action 1 and `switch.turn_off` runs Action 2, targeting that same entity. Each call sends the corresponding signal once; the switch does not transmit continuously. Its visible state is estimated. A dual control can also combine a setting action with a separately learned action; the learned side has its own `button` entity.

Use the pencil beside **Entity** to edit an existing identifier. The domain (`button.` or `switch.`) stays fixed. A confirmed rename preserves its unique identity and learned signals; update automations, scripts and dashboards that reference the old ID.

Existing controls are editable, including controls supplied by a starting layout. Cosmetic changes preserve entities and recordings. If changing a function's type or meaning requires replacement, the editor shows the affected entities before saving. Replacement functions must learn their own signals. Canceling preserves the saved remote.

Changes are stored in Home Assistant rather than browser storage. Transmitter selection uses stable entity registry IDs. Renaming a remote or function does not automatically rename an existing entity.

## What to expect

- **Adapter compatibility** depends on the entities exposed by Home Assistant. Look for an emitter and, for learning, a receiver. Compatible ESPHome, Shelly, SMLIGHT, ZHA and [MQTT](https://www.home-assistant.io/integrations/infrared.mqtt/) adapters can provide these entities. A generic `remote`, MQTT topic or Zigbee pairing alone is insufficient. A device model can support transmission only. Confirm that your firmware supplies complete frames, especially on AC remotes.
- **Signals** use 38 kHz when the receiver reports no carrier. Native captures keep their original timings and reported carrier. Guided analysis and conversion to Broadlink require 38 kHz. A copy stops if any required signal is missing or cannot be converted. Test a copied key with the appliance before relying on an automation.
- **Estimated appliance state:** ordinary IR communication provides no delivery confirmation. The display represents IR Pro's estimated settings, not a measurement of the appliance. Operating the original remote outside a learning session does not automatically synchronize IR Pro. This one-way limitation also applies to [IR climate control without a supported receiver](https://esphome.io/components/climate/climate_ir/).
- Verified AC profiles expose supported combinations as button entities. Deactivating a profile or narrowing the limits makes the affected generated buttons unavailable. Their registry IDs are reserved for later reuse while the remote keeps its profile.
- **Explicit transmissions:** loading, saving, duplicating and restarting do not send IR automatically. A capture can be saved immediately. During learning, IR Pro listens only for the selected receiver. It can activate a matching Zigbee2MQTT learn button. Broadlink captures are checked with zero repetitions. Testing the appliance's response is optional.
- **Room sensors:** temperature and humidity are discovered on the transmitter's Home Assistant device, not from hard-coded entity names or arbitrary room sensors. Only available readings are shown.
- Choose **⋮ → Duplicate device**, select a transmitter and name the new remote. The copy includes the layout, settings, recordings, independent actions and guided profile with all supported combinations. The destination transmitter and remote names determine the new entity IDs. Existing automations keep targeting the original. If a required recording is missing, IR Pro stops before creating a partial remote.
- **Deletion:** deleting a function or remote removes its IR Pro metadata and entities. Review any automation using them. The physical Broadlink integration remains, and its previously learned codes are not purged. **Delete learned states** (or **Delete all states** for manual remotes) removes combined recordings and their entities. It keeps the layout, independent actions and guided profile. A supported combination may remain available as a generated button.
- The panel and its WebSocket commands are restricted to administrators. Home Assistant controls who can use the resulting buttons and switches in dashboards, scripts and automations.
- A guided remote can create thousands of entities when fine temperature steps and combined swing positions are enabled. Check the preview and select the modes and limits supported by your appliance. Registration happens in batches. Expand **States and entities** to find and copy an ID.

### Local data and troubleshooting

Home Assistant stores the layout, signal references and calibrated profiles locally. IR Pro stores native recordings in its private Home Assistant storage. Broadlink owns its original learned codes. For analysis, learning through a separate Broadlink or cross-transmitter copies, IR Pro reads the required Broadlink codes locally in a background thread. A copy on a different transmitter stores its own signal data. Protect backups and keep raw codes, storage files and access tokens out of support requests.

If Home Assistant changes Broadlink's storage format or a recording is missing, the guide may only offer manual captures. IR Pro stops a cross-transmitter copy if it cannot read every required signal. Check that the source remote is available and the original recordings still work. For a [bug report](https://github.com/K320X/ir-pro/issues), include your Home Assistant and IR Pro versions, transmitter model, steps and a redacted error message.

## Updates and recovery

Create a Home Assistant backup before installing or updating IR Pro. Include both IR Pro and Broadlink data. Leave the `.storage` files under Home Assistant's control.

When upgrading from a version before 1.2.1, IR Pro automatically restores empty cross-transmitter copies that have no profile or recordings of their own and exactly one matching guided original. It compares the layout, controls, settings and recording timestamps for at least two states. It preserves existing entity IDs and the prepared settings of the copy. Ambiguous matches remain untouched.

1. Install the stable IR Pro update from **Settings → System → Updates**, Marketplace or HACS. New releases can take time to appear.
2. Restart Home Assistant and reload the app or browser so it uses the updated panel.
3. Open an existing remote and check its saved states and entity IDs. Keep the existing integration entry when updating. If a rollback is necessary, restore your backup.

To uninstall, remove the IR Pro integration entry, uninstall it in Marketplace or HACS, then restart Home Assistant. Broadlink devices and unrelated scripts remain configured. IR Pro keeps its saved metadata for reinstalls. If you intend to discard it, delete the remotes in the panel first.

## Development

```sh
python -m unittest discover -s tests -v
python -m compileall -q custom_components
for file in custom_components/ir_pro/frontend/*.js; do node --check "$file" || exit 1; done
for file in tests/frontend-*.mjs; do node "$file" || exit 1; done
python scripts/build_release.py
```

GitHub Actions runs unit tests, frontend checks, HACS validation and Hassfest. See the [release checklist](docs/marketplace.md) for package verification and catalog requirements. Physical infrared behavior requires testing with actual hardware.

## License

MIT. IR Pro is an independent community project for Home Assistant.
