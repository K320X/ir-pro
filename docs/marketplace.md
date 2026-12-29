# IR Pro release and catalog checklist

IR Pro is a community integration for Home Assistant infrared adapters, Broadlink remotes and [compatible Wi-Fi devices](../README.md#wi-fi-adapters). Its domain is `ir_pro`. One configuration entry manages all transmitters. The [English](../README.md) and [Spanish](README.es.md) guides cover installation, permissions, learning, duplication and recovery.

## Prepare locally

1. Run the [development checks](../README.md#development) in a clean checkout. Use Python 3.14 and Node.js 24 to match the workflow. The tests use synthetic signals and simulated Home Assistant services.
2. Check that the release number in the manifest, Python constants, panel imports, fallback version and [changelog](../CHANGELOG.md) agrees. Keep the compatibility floor in [hacs.json](../hacs.json) separate from the integration version.
3. Check both transparent PNGs under `custom_components/ir_pro/brand/`. The [original SVG](../brand/icon.svg) is the source. Export the same design at 256 and 512 pixels, with transparent side margins and no extra logo for this square icon.
4. Build twice with `python scripts/build_release.py`. Compare the SHA-256 values in `dist/package.json`. The manual archive has a single `ir_pro/` directory to extract into `custom_components/`. Marketplace and HACS use the tagged source tree. Leave `zip_release` disabled for this archive layout.
5. Check the README in both contexts. On GitHub, lead with search and provide a custom repository fallback. In Marketplace, the [exclusion markers](https://contributors.home-assistant.io/marketplace/reference/repository-structure/) hide the redundant install steps on supported versions. Keep prerequisites and initial setup visible. The older My Home Assistant repository link also works with HACS.
6. In an isolated Home Assistant environment, test both a fresh setup and an upgrade from the preceding stable release. Use the minimum supported version and current stable Core. Check startup logs, registry IDs, device links, configuration entry reload and uninstall. Verify English, Spanish and fallback text. Use synthetic data for repeatable checks.

With Core and its infrared dependency installed, run `python -m scripts.check_infrared` from the repository root. The script creates an isolated temporary configuration and virtual IR endpoints. It exercises Core's registry lookup, receiver callback, IR Pro storage, reload and a single explicit transmission. It does not start the Home Assistant server. Test a physical appliance separately.

For the optional adapters run `python -m scripts.check_ir_bridges` with Core's MQTT, Tasmota and Xiaomi Miio integration dependencies plus TinyTuya installed in the test environment. This checks Core registry and MQTT dispatch, HATasmota topics, Xiaomi's remote class and TinyTuya pulse encoding with simulated endpoints. These packages are only needed for this additional check.

### Integration checks

| Scenario | Expected result |
| --- | --- |
| Load, edit, duplicate or reload | No unsolicited IR. Existing remote IDs, learned references and user-renamed entities stay intact. A new copy gets distinct IDs. |
| Access from a regular account | IR Pro management requests and subscriptions are denied. Native button and switch permissions stay under Home Assistant control. |
| Native IR transmitter and receiver | Select a local or separate receiver, cancel, retry and reload. An unknown timestamp before the first frame is valid. Receiving a frame must not refresh the remote. |
| Tuya Local and LocalTuya | Pair the IR LED and remote once. Check cancellation, stale data and unchanged provider code stores. Recheck the single-capture methods against each installed community integration. |
| Tasmota-IR | Check discovery topics, availability, incomplete frames and missing replies. Open the selector with a non-IR Tasmota present. Nothing should transmit on discovery or retry after a timeout. |
| Xiaomi Mi IR | Use a disposable learning slot. Check the configured miIO client, cancel and retry, and reject frames that cannot fit in the timing table. |
| Mixed installations | List a Broadlink with both entities once. Copy in both directions. Verify old IDs, independent keys, complete presets, send-only operation and rejection of incompatible signals. |
| Broadlink code store is absent, malformed or newer than expected | Read only in the executor. Never rewrite another integration's files. Skip unrecognized codes and reject incomplete cross-transmitter copies. |
| Multiple AC profiles | The preview, generated buttons and registry agree. The stress test covers four synthetic remotes with 3,801 combinations each. Large registrations yield to Home Assistant between groups. |
| Source or room sensor becomes unavailable | Unavailable temperature or humidity readings disappear. A disconnected remote keeps its entities and reports them unavailable. |
| Learn, cancel, retry and test | Cancellation frees the listener. Only an explicit test or command sends IR. Confirm actual appliance behavior separately on authorized hardware. |

Native adapters use the [Home Assistant infrared API](https://contributors.home-assistant.io/core/entities/infrared/) for subscription and transmission. Broadlink remotes keep their [remote actions](https://www.home-assistant.io/integrations/broadlink/#remote). Reading a Broadlink recording for protocol recognition, a separate receiver or a cross-transmitter copy also depends on the internal shape of Broadlink's version 1 code store. Recheck that assumption against supported Core versions. Keep raw recordings and storage files out of issues and release artifacts. IR Pro saves its own detached snapshots through Home Assistant Store, using the existing storage key and version.

The local adapters depend on version-specific internals for capabilities that the generic remote service cannot return. Recheck the remote entity lookup, Tuya capture methods and events, Xiaomi client and slot, and Tasmota discovery data when upgrading Core or a provider. Test each model before claiming physical compatibility.

## When publication is authorized

These steps have external effects. Local checks do not submit a repository or produce GitHub Actions links.

1. Recheck the [catalog requirements](https://contributors.home-assistant.io/marketplace/guides/catalog/) and [integration requirements](https://contributors.home-assistant.io/marketplace/guides/integrations/). Confirm that the repository is public, active and has a description, topics, issues, license and README. Verify domain availability and check for an existing catalog entry or pending request.
2. Finalize the changelog and publish the reviewed changes to the repository. Wait for tests, the [HACS action and Hassfest](../.github/workflows/validate.yml) on that exact revision. Retain the successful job links. Resolve all failures without skipping checks.
3. **After both validations pass**, create a full stable GitHub release for the same commit, with a matching tag, release notes and the verified manual ZIP. Check the released source and downloadable archive. A tag alone does not meet the submission requirement.
4. For catalog submission, use the owner's personal fork of [hacs/default](https://github.com/hacs/default), start a topic branch from the current `master` and add only `K320X/ir-pro` to the sorted [integration list](https://github.com/hacs/default/blob/master/integration). Verify valid JSON and the one-entry diff.
5. Use the [current request template](https://github.com/hacs/default/blob/master/.github/PULL_REQUEST_TEMPLATE.md) in full. Fill in the three links below and check only verified items. Allow maintainer edits and leave reviewer assignment to the project. Verify discovery and installation again after inclusion.

### Draft material for the catalog request

**Suggested title** — Add K320X/ir-pro

IR Pro lets Home Assistant users build visual infrared remotes from Home Assistant infrared adapters and Broadlink transmitters. It supports individual commands and complete air conditioner states. Guided setup checks recorded signals against supported profiles before generating automation buttons. Users can inspect the resulting entities and copy a remote to another transmitter.

| Evidence required by the template | Fill in after publication |
| --- | --- |
| Latest full release following successful checks | Pending |
| Passing HACS job without ignored checks | Pending |
| Passing Hassfest job for the same revision | Pending |

### Prior review

The Circadian Pro review called out [disk access from asynchronous handlers](https://github.com/hacs/default/pull/11948#pullrequestreview-5638084987) and [search-first installation instructions](https://github.com/hacs/default/pull/11948#pullrequestreview-5764544219). Recheck both areas whenever changing storage, discovery or setup.
