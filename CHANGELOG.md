# Changelog

## 1.6.0

- Compact and center the transmitter list with distinct headers, inline model names and one row per remote. Keep the menu close to each name on desktop and use the available width on mobile.
- Preview the icon and background colors of each transmitter and remote before saving. Choose a separate background, match it to the icon or keep it neutral. Remote rows use a subtler tint than transmitter headers.
- Keep existing colors, learned signals and automation entities when updating. Duplicated remotes inherit the original colors and can be customized independently.

## 1.5.0

- Add local learning and sending for compatible Tuya Wi-Fi / Smart Life remotes, Tasmota-IR over MQTT and Xiaomi Mi IR. Check signal compatibility before saving or copying and require explicit selection of Tasmota hardware.
- Discover Home Assistant infrared emitters and receivers alongside existing Broadlink remotes. Keep each Broadlink listed once and preserve existing signal references, device IDs and automation entities.
- Choose a receiver when adding a transmitter or change it in the transmitter menu. A send-only adapter can use a copied remote or borrow a receiver from another room.
- Capture native IR timings privately, use compatible 38 kHz signals for guided AC learning, and reject incomplete cross-transmitter copies. Ignore IR timestamp changes so listening does not refresh the panel.

## 1.4.1

- Add mode-specific IR buttons with one repeatable command or an optional activation and deactivation pair per mode. Restrict panel and automation sends to assigned modes.
- Separate remote setup from guided learning. Show how to prepare each step and which button to press while aiming at the receiver. Allow skipping and repeating steps. Leave scheduling to Home Assistant and preserve previously learned timer buttons.
- Use a muted warning color for removal actions.
- Include standard and high-resolution integration icons, Marketplace categories and infrared connectivity. Run HACS validation with all checks enabled.
- Restrict the panel WebSocket API to administrators, including subscriptions. Standard buttons and switches retain Home Assistant permissions.
- Use the current device metadata API and localize the virtual remote model. Preserve learned signals, guided profiles, existing entity IDs and the storage format.
- Register large sets of buttons in batches. Look up ambient readings by device and move storage serialization off the event loop.
- Handle unrecognized Broadlink storage formats conservatively and keep raw commands out of service diagnostics. Document installation, recovery and local data handling in English and Spanish.

## 1.4.0

- Add 27 AC capture profiles for new remotes, bringing the guide to 38 including submodels and repeated transmissions. See the [compatibility table](https://github.com/K320X/ir-pro/blob/v1.4.0/docs/protocols.md) for supported formats, ranges, modes and fan speeds.
- Distinguish combined vane settings from separate swing keys. For supported Hisense/Kelon and Whirlpool power keys, expose one Toggle power button and an adjustment button for each supported combination.
- Preserve existing remotes, learned signals and automation IDs. No new dependencies or manual migration.
- Check calibration samples, generated commands, duplication and registration in software. Verify your actual unit before automating it.

## 1.3.0

- Add optional guided setup for new air conditioners. Match specific packet formats across ten AC families, review an editable remote and keep unconfirmed controls pending.
- Include combined swing positions in automation buttons. Keep separate swing and auxiliary commands independent. Reuse complete profiles when duplicating between rooms.
- Check actual Home Assistant entity registrations and availability after setup and duplication. Existing remotes, learned signals and automation IDs are preserved.
- Additional protocol variants have been tested with synthetic signals. Test your own unit before relying on automations. See the [compatibility table](https://github.com/K320X/ir-pro/blob/v1.3.0/docs/protocols.md).

## 1.2.2

- Prevent Home Assistant event queue overload at startup and when registering a large set of state buttons. Group related updates and only report changed entity values.
- Keep ambient readings live in the panel. Availability changes affect the buttons of the corresponding transmitter. Existing remotes, signals and automation IDs are preserved.

## 1.2.1

- Duplicate a complete remote in one step, including guided learning, supported state buttons, independent actions and learned signals. New entities use the destination transmitter and remote names.
- Restore eligible empty copies from earlier versions during the update. Keep their existing entity IDs, layout and prepared settings. Skip copies with their own captures or an ambiguous origin.
- Read Broadlink IR packets locally when copying across transmitters. If any linked recording cannot be copied, leave the original intact and stop before creating a partial remote.

## 1.2.0

- Expose complete power-on combinations and one off button for verified LG2 profiles. Reuse matching learned buttons and keep the original recordings, IDs and independent actions.
- Collapse States and entities by default. Search and copy real Home Assistant IDs from a paginated, bilingual list with separate learned and generated labels.
- Register derived buttons in batches without adding hundreds of manual editor entries. Keep generated IDs reserved while a profile is paused or its limits are narrowed.

## 1.1.0

- Learn AC signals in one guided, bilingual sequence with adjustable limits, fan speeds and swing options. Retry or go back before applying a profile.
- Recognize compatible LG2 28-bit signals and generate supported commands on demand. Distinguish power on, adjustment and power off. Preserve exact captures for other protocols.
- Keep existing state entities and independent recordings. Save temperature limits per mode without starting a capture.
- List the newest saved states first and release the receiver when cancelling a capture.

## 1.0.4

- Allow 16 °C and 17 °C in Heat, Cool and Auto, including saved states and independent temperature controls. Existing recordings and entity IDs need no migration.

## 0.2.0b5

- Show the current mode, fan speed and swing position directly on their state remote folder buttons.
- Match the six swing position icons to the physical remote numbering, without changing saved identifiers, signals or entities.

## 0.2.0b4

- Keep the remote DOM and scroll position stable when unrelated Home Assistant states change or an unchanged model is received.
- Open dialogs on a neutral heading instead of automatically focusing a text field, select or first option.
- Show keyboard focus outlines only during keyboard navigation, keeping selected options visually distinct on touch screens.
- Replace the browser-dependent color well with a consistent swatch while retaining the native color picker and live previews.

## 0.2.0b3

- Rename remotes with settings to Mando con estados and provide an editable air-conditioner starting layout with one combined on/off button.
- Start fan controls with five speeds plus automatic mode and swing controls with six positions, oscillation and disabled states.
- Brighten active display readings and keep room temperature and humidity active while the appliance settings are dimmed when off.
- Remove floating informational messages, retaining accessible status announcements and inline reporting for actual failures.
- Preserve existing remotes, learned states, identities and custom layouts.

## 0.2.0b2

- Fix repeated save failures after deleting a remote by using Home Assistant's current device registry removal API.
- Keep one consistent error banner when a failed save restores a configuration without the newly selected device.
- Use dark text (#0f1721) on primary action buttons for better contrast.
- Add regression coverage for removed-device cleanup and error rendering.

## 0.2.0b1

- Add remotes with adjustable settings, configurable displays, folders and dual-action buttons.
- Learn complete air-conditioner states and expose each learned state as a real button entity, with one independent off state.
- Configure two to five fan speeds with optional automatic mode, and up to six fixed swing positions with automatic and disabled options.
- Show available room temperature and humidity sensors associated with the transmitter.
- Keep learned-signal testing optional, with an animated listening indicator and a clear capture result.
- Restore icon previews, improve remote layout editing and compact the state/entity table with copy actions.
- Preserve existing remotes, learned references and entity identifiers when upgrading from the first beta.

## 0.1.0b3

- Keep source state and registry event callbacks on Home Assistant's event loop, fixing entity update errors after startup.
- Includes the direct learn-and-save flow from beta 2; existing remotes, signals and entity IDs are preserved.

## 0.1.0b2

- Save a learned signal directly without first testing it or confirming the appliance's response.
- Keep signal testing optional; learning and saving never send an infrared command.
- Check that Broadlink stored a valid code without emitting infrared, so failed captures cannot be saved as learned.
- Preserve existing signals and entity IDs, including signals verified in the first beta.

## 0.1.0b1

First public beta for installation through a HACS custom repository.

- Empty initial configuration with recognized Broadlink transmitter selection.
- Visual remote editor, centered dialogs, icons, optional labels and grid rows.
- Real button and switch entities with stable internal identities.
- Learning, explicit physical testing and confirmation of commands.
- Revision-checked server persistence and duplication at the chosen destination.
- No prototype data import, automatic signal sending or movement of existing remotes.
