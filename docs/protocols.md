# Air conditioner remote setup

Select **Add device**, choose either air conditioner icon, then select **Learn remote**. The regular template is available through **Create remote**. Existing LG2 remotes retain their own guided learning flow. The guide requires no manufacturer selection, cloud lookup or automatic migration of existing remotes.

## Getting a complete signal

The guide works from the waveform. You can learn through a Home Assistant [infrared receiver](https://contributors.home-assistant.io/core/entities/infrared/), a Broadlink remote or a [compatible Wi-Fi adapter](../README.md#wi-fi-adapters). A separate receiver is allowed. Some adapters need raw reception enabled. For example, Shelly's receiver entity depends on raw reception. On a Zigbee2MQTT device such as the [ZS06](https://www.zigbee2mqtt.io/devices/ZS06.html), each step can require a new learning window. IR Pro activates only a matching learning button on the selected receiver's device when discovery provides both entities.

Tasmota-IR must send the complete raw sequence with matching counts and no overflow in `RawDataInfo`. Tuya local adapters supply 16-bit pulse lengths. Xiaomi Mi IR supplies a table of up to 16 timings. When sending through Xiaomi, IR Pro groups nearby durations only if necessary, with a limit of 5% and 40 microseconds per group. These conversions transport the same signal and do not add AC protocols.

Native IR captures keep the reported carrier and the complete sequence of mark and space durations in microseconds. A missing carrier defaults to 38 kHz. The current guide uses 38 kHz and converts timings to the same units as the existing decoders. Native button playback retains the original timings. An adapter that divides a long frame at an internal pause can prevent recognition. Check the receiver's idle timeout and buffer size. IR Pro does not join unrelated frames or infer missing data.

## Profiles checked by the new guide

IR Pro checks 38 capture profiles, including LG2, submodels and single or repeated transmissions. Several brands share formats. A brand name alone does not establish compatibility. The original remote must supply matching IR captures in Celsius. The additional profiles have software tests. Physical compatibility needs confirmation on each model.

| Family | Packet format | Temperature in °C | Manual fan steps | Swing |
| --- | --- | --- | --- | --- |
| LG | LG2 28 | 16–30 | 3 or 5 | Separate keys or a single toggle |
| LG | Classic 28 | 16–30 | 3 | Separate keys or a single toggle |
| Gree / compatible Electrolux | 64, including matching YAL1F packets | 16–30 | 3 | Combined |
| Midea | 48 and inverse | 17–30 | 3 | Separate toggle on compatible models |
| Coolix | 24 single or repeated | 17–30 | 3 | Separate toggle |
| Haier | 72 | 16–30 | 3 | Combined |
| Haier | YR-W02 112, 160, 176 | 16–30 | 3 | Combined |
| AUX / Electra | Electra 104 | 16–32 | 3 | Combined |
| Daikin | 280 | 10–32 | 3 or 5 | Combined |
| Daikin | 152 | 18–32 in Cool, 10–32 in Heat | 3 or 5 | Combined |
| Daikin | 160, 216 | 10–32 | 3 or 5 | Combined |
| Mitsubishi Electric | 112 | 16–31 | 4 including quiet, no automatic fan | Combined |
| Mitsubishi Electric | 136 | 17–30 | 3, no automatic fan | Combined |
| Mitsubishi Electric | 144 repeated | 16–31, half steps available | 4 | Combined |
| Mitsubishi Heavy | 88, 152 | 17–31 | 3 for 88, 4 for 152 | Combined |
| TCL | 112 | 16–31, half steps available | 3 | Combined |
| Panasonic | 216, absolute power variants | 16–30 | 3 or 5 | Combined |
| Samsung | 168 for power and 112 for changes | 16–30 | 3 | Combined |
| Fujitsu / General | 120, 128, ARREW4E, with short Off | 16–30, half steps available | 3 | Separate toggle, or combined on the 128-bit layouts |
| Toshiba | 72 single or repeated | 17–30 | 3 or 5 | Separate 56-bit start and stop or toggle |
| Carrier | 64 | 16–30 | 3 | Combined |
| Hisense / Kelon | 48, power key | 18–32 | 3 | Learn separately |
| Hisense / Kelon | 168, power key | 16–31 | 3 or 5 | Combined |
| Whirlpool | 168 DG11J1-3A/04 or DG11J1-91, power key | 18–32 or 16–30 respectively | 3 | Combined |
| Hitachi | 264, 344, 424 | 16–32 | 3 for 264, 3 or 5 otherwise | Combined on 344, learn separately on 264 and 424 |
| Sharp | A907 104 | 15–30 | 4 | Combined |
| Kelvinator | 128 | 16–30 | 3 or 5 | Combined |

Use the limits and modes of your actual remote. Select **Cool** or **Heat** for the test. The guide compares power on, up, down, selected speeds and power off. Prepare each setting away from the receiver and aim only for the last key press. Switch off timers, sleep, turbo and other special features before starting. Keep the same climate settings during swing tests. Use **Previous step** to repeat a measurement.

The decoder checks layout, timings, repeated sections, integrity bits, power and known fields. For a combined vane, each requested position must have a distinct observed value in an otherwise matching packet. A toggle is one action, with no guarantee of an absolute position. Select zero positions and clear continuous swing and stop for a remote without swing.

A calibrated template supplies the remaining bits for supported states. **Dry** and **Fan** have no target temperature in the editor. Gree automatic mode uses 25 °C and Dry uses low fan. Samsung automatic mode requires automatic fan. TCL fan-only mode uses high speed. Narrowing temperature limits can leave learned commands outside the generated range. Review the counts and test the modes you will use before scheduling unattended operation.

## Additional keys and partial learning

First prepare the remote while pointing away. Then aim at the named receiver for exactly one press. For example, to capture fan speed 5, set speed 4 while pointing away and aim only when switching to 5.

For an independent light, economy, turbo or sleep key, the guide checks the same press twice at different temperatures. Skipping the first check also skips the second. Known standalone LG, Midea and Coolix packets and short complementary NEC commands are supported. An unrecognized command stays pending for manual learning. Use Home Assistant automations for schedules. The guide does not capture clock settings or timer commands. Previously learned timer buttons continue to work as ordinary recorded controls.

For **Button by mode**, the guide requests one exact capture per selected mode. **Dual action** requests two per mode for activation and deactivation. These recordings can contain a complete climate setting. The guide never generates unrecorded variants from them. Only entities assigned to the current estimated mode can transmit. With a single action, another press repeats the recording. With dual action, the two recordings must both be present.

A partial result never generates speculative combinations. Review incompatible steps and repeat them if needed. Usable exact captures are stored as editable buttons. Broadlink manages its own learned codes and may retain unused captures after a cancelled session. IR Pro discards the session without adding a remote or entities.

## Home Assistant automations

For absolute power profiles, the preview counts supported complete states including a single **Off**. Each generated button sends one absolute power-on state or the recorded off command. When swing is part of the state, positions multiply the number of on combinations. Independent actions have their own entities. A remote with many positions and half-degree steps can create thousands of entities. Deselect functions you do not have before creating the remote.

**Power key profiles** get one **Toggle power** button plus **Adjust** buttons for each supported combination. The adjustments omit the power key. An adjustment may have no effect when the appliance is off. Pressing Toggle twice can undo the first press. Use an independent sensor to check the real power state if an automation needs a guaranteed result. The remote display is an estimate.

The guide trims unsupported modes and speeds. Carrier 64 supports Cool, Heat and Fan here. Hitachi omits Auto. Mitsubishi Electric 112 and Sharp A907 omit Fan mode. Sharp Auto has no temperature setting. The supported Kelon and Whirlpool profiles use fixed Auto settings. When a table entry says “Learn separately”, disable swing in the guide, then add a learned key in the editor.

After creation or duplication the panel checks the Home Assistant entity registry, disabled entries and current availability. An entity awaiting a signal or a disconnected transmitter may be registered but unavailable. Use **Check again** after registration finishes. Expand **States and entities** to find real entity IDs. Duplicate the remote to reuse the complete profile on another transmitter with fresh identities. A button press cannot confirm the appliance received infrared light.

## Technical references

The [calibration fixtures](../tests/fixtures/ac_profiles.json) contain synthetic logical payloads for all 27 profiles added in 1.4. They were generated from the [IRremoteESP8266 reference encoders](https://github.com/crankyoldgit/IRremoteESP8266/tree/1e2f0f3ef0a93cbf2a8ddb2e95130f8f4c584b3f/src). The [tests](../tests/test_ac_extended.py) exercise the Broadlink framing, valid and corrupted samples, limits, reload, duplication and button execution against a simulated Home Assistant. The DG11R2 integrity check also uses a [published capture](https://github.com/crankyoldgit/IRremoteESP8266/blob/1e2f0f3ef0a93cbf2a8ddb2e95130f8f4c584b3f/test/ir_Kelon_test.cpp). The [YAL1F layout](https://github.com/ToniA/arduino-heatpumpir/blob/965d71ea04534152e22e75f392be1339d2ba60ff/ElectroluxHeatpumpIR.cpp) is covered by the Gree profile.

The AC codecs are implemented locally. The public [IRremoteESP8266 protocol descriptions](https://github.com/crankyoldgit/IRremoteESP8266/tree/master/src) and [protocol test captures](https://github.com/crankyoldgit/IRremoteESP8266/tree/master/test) provide references for field layout and pulse timing. The [ESPHome LG climate implementation](https://github.com/esphome/esphome/blob/dev/esphome/components/climate_ir_lg/climate_ir_lg.cpp) illustrates power versus adjustment. The transmitter uses [Home Assistant Broadlink](https://www.home-assistant.io/integrations/broadlink/). No additional runtime library is required.
