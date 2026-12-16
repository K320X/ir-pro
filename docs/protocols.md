# Air conditioner remote setup

Select **Add device**, choose either air conditioner icon, and enable **Set up with the original remote**. The regular template and the existing LG2 guided learning flow remain available. No manufacturer selection, cloud lookup, or automatic migration of existing remotes is involved.

## Profiles checked by the new guide

This is a list of supported packet variants. A brand name alone does not establish compatibility. The original remote must supply matching Broadlink IR captures in Celsius. Support for the additional families has been tested with synthetic packets. Physical compatibility needs confirmation on each model.

| Family | Packet format | Temperature in °C | Manual fan steps | Swing |
| --- | --- | --- | --- | --- |
| LG | LG2 28 | 16–30 | 3 or 5 | Separate keys or a single toggle |
| Gree | 64 | 16–30 | 3 | Combined |
| Midea | 48 and inverse | 17–30 | 3 | Separate toggle on compatible models |
| Haier | 72 | 16–30 | 3 | Combined |
| AUX / Electra | Electra 104 | 16–32 | 3 | Combined |
| Daikin | 280 | 10–32 | 3 or 5 | Combined |
| Mitsubishi Electric | 136 | 17–30 | 3, no automatic fan | Combined |
| Mitsubishi Electric | 144 repeated | 16–31, half steps available | 4 | Combined |
| TCL | 112 | 16–31, half steps available | 3 | Combined |
| Panasonic | 216, absolute power variants | 16–30 | 3 or 5 | Combined |
| Samsung | 168 for power and 112 for changes | 16–30 | 3 | Combined |

Use the limits and modes of your actual remote. Select **Cool** or **Heat** for the test. The guide compares power on, up, down, selected speeds and power off. Prepare each setting away from the receiver and aim only for the last key press. Switch off timers, sleep, turbo and other special features before starting. Keep the same climate settings during swing tests. Use **Previous step** to repeat a measurement.

The decoder checks layout, timings, repeated sections, integrity bits, power and known fields. For a combined vane, each requested position must have a distinct observed value in an otherwise matching packet. A toggle is one action, with no guarantee of an absolute position. Select zero positions and clear continuous swing and stop for a remote without swing.

A calibrated template supplies the remaining bits for supported states. **Dry** and **Fan** have no target temperature in the editor. Gree automatic mode uses 25 °C and Dry uses low fan. Samsung automatic mode requires automatic fan. TCL fan-only mode uses high speed. Narrowing temperature limits can leave learned commands outside the generated range. Review the counts and test the modes you will use before scheduling unattended operation.

## Additional keys and partial learning

Optional light, economy, turbo, sleep and timer keys each add two steps. The guide checks a repeated independent command under a different climate setting. It accepts known standalone LG light and Midea auxiliary packets and short complementary NEC commands. A full climate packet, a changing timer value or an unrecognized extra stays pending. Edit the key to learn an individual command or remove it. Timer programming, schedules and arbitrary combined extras are outside the generated profiles.

A partial result never generates speculative combinations. Review incompatible steps and repeat them if needed. Usable exact captures are stored as editable buttons. Broadlink manages its own learned codes and may retain unused captures after a cancelled session. IR Pro discards the session without adding a remote or entities.

## Home Assistant automations

The preview counts supported complete states including a single **Off**. Each generated button sends one absolute power-on state or the recorded off command. When swing is part of the state, positions multiply the number of on combinations. Independent actions have their own entities. A remote with many positions and half-degree steps can create thousands of entities. Deselect functions you do not have before creating the remote.

After creation or duplication the panel checks the Home Assistant entity registry, disabled entries and current availability. An entity awaiting a signal or a disconnected transmitter may be registered but unavailable. Use **Check again** after registration finishes. Expand **States and entities** to find real entity IDs. Duplicate the remote to reuse the complete profile on another transmitter with fresh identities. A button press cannot confirm the appliance received infrared light.

## Technical references

The AC codecs are implemented locally. The public [IRremoteESP8266 protocol descriptions](https://github.com/crankyoldgit/IRremoteESP8266/tree/master/src) and [protocol test captures](https://github.com/crankyoldgit/IRremoteESP8266/tree/master/test) provide references for field layout and pulse timing. The [ESPHome LG climate implementation](https://github.com/esphome/esphome/blob/dev/esphome/components/climate_ir_lg/climate_ir_lg.cpp) illustrates power versus adjustment. The transmitter uses [Home Assistant Broadlink](https://www.home-assistant.io/integrations/broadlink/). No additional runtime library is required.
