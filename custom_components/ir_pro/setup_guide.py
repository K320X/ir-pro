"""An opt-in, transient AC setup. Never make a guess on an existing remote."""

from copy import deepcopy
from uuid import uuid4

from . import ac_packets, ac_profiles, ac_protocols as ac, guided, presets, protocol_lg as lg
from . import ac_extended as ext

EXTRAS = {
    "light": ("Luz", "Light", "light"),
    "eco": ("Eco", "Eco", "leaf"),
    "turbo": ("Turbo", "Turbo", "zap"),
    "sleep": ("Noche", "Sleep", "moon"),
    "timer": ("Temporizador", "Timer", "timer"),
}
MODE_NAMES = {"cool": ("Frío", "Cool"), "heat": ("Calor", "Heat"), "dry": ("Deshumidificar", "Dry"),
              "fan": ("Ventilación", "Fan"), "auto": ("Automático", "Auto")}


def plan_for(raw):
    config = guided.options(raw)
    config.setdefault("modes", list(lg.MODES))
    extras = raw.get("extras", [])
    if (not isinstance(extras, list) or len(extras) > len(EXTRAS)
            or not all(isinstance(k, str) and k in EXTRAS for k in extras)
            or len(extras) != len(set(extras))):
        guided.invalid()
    by_mode = raw.get("extraModes", {})
    dual_keys = raw.get("dualExtras", [])
    hours = raw.get("timerHours", 1)
    if (not isinstance(by_mode, dict) or not set(by_mode) <= set(extras)
            or not isinstance(dual_keys, list) or len(dual_keys) > len(by_mode)
            or not all(isinstance(k, str) and k in by_mode for k in dual_keys)
            or len(dual_keys) != len(set(dual_keys))
            or type(hours) is not int or not 1 <= hours <= 23):
        guided.invalid()
    plan = guided.build_plan(config, guided.CLIMATE + ["swing"])
    for extra in extras:
        if extra in by_mode:
            # Explicit, exact recordings. No inference that two modes share a
            # command, or that a second press undoes the first.
            modes = by_mode[extra]
            if (not isinstance(modes, list) or not modes or len(modes) > len(config["modes"])
                    or not all(isinstance(m, str) and m in config["modes"] for m in modes)
                    or len(modes) != len(set(modes))):
                guided.invalid()
            for mode in modes:
                target = guided.build_plan({**config, "mode": mode}, guided.CLIMATE)[0]["state"]
                for signal in (("on", "off") if extra in dual_keys else ("press",)):
                    plan.append({"action": "mode_key", "control": extra, "state": target,
                                 "signal": signal, **({"hours": hours} if extra == "timer" else {})})
            continue
        for attempt in (1, 2):
            target = plan[attempt-1]["state"] if config["limits"][config["mode"]]["step"] else plan[0]["state"]
            plan.append({"action": "extra", "control": extra, "attempt": attempt, "state": target,
                         **({"hours": hours} if extra == "timer" else {})})
    return config, plan


def _auxiliary(code, control=None, hours=None):
    """Only independent command formats can be replayed as extra keys."""
    word = lg.decode(code)
    pulses = ac_packets.read_pulses(code)
    if word is None and pulses:
        packet = ac.VARIANTS["lg28"].wire.decode(pulses)
        if packet:
            word = int.from_bytes(packet, "big")
    if word is not None:
        if word == 0x88C00A6 and control in (None, "light"):
            return ("lg", word)
        # A fixed relative off timer, never a generic timer toggle.
        if (word >> 16 == 0x889 and word & 15 == lg.checksum(word)
                and (control is None or control == "timer" and ((word >> 4) & 4095) == hours * 60)):
            return ("lg", word)
        return None
    if not pulses:
        return None
    packet = ac.VARIANTS["midea48"].wire.decode(pulses)
    midea = {"a208ffffff75": "light", "a209ffffff74": "turbo", "a202ffffff7e": "eco"}
    if packet and packet.hex() in midea and control in (None, midea[packet.hex()]):
        return ("midea", packet)
    coolix = {"b2e003": "sleep", "b5f5a2": "turbo", "b5f5a5": "light"}
    for key in ext.COOLIX:
        packet = ac.VARIANTS[key].wire.decode(pulses)
        if (packet and packet[::2].hex() in coolix and control in (None, coolix[packet[::2].hex()])
                and ac._finish(key, packet) == packet):
            return ("coolix", packet)
    # A short NEC command with complementary bytes, repeated with a different
    # temperature. Never use a matching pair of long AC frames as a shortcut.
    packet = ac_packets.Wire((9000, 4500), 560, 560, 1690, (4,)).decode(pulses)
    if packet and packet[0] ^ packet[1] == packet[2] ^ packet[3] == 255:
        return ("nec", packet)
    return None


def _same_toggle(key, codes, on=None):
    if len(codes) != 2:
        return False
    if key == "lg2":
        return all(lg.decode(code) == 0x8810001 for code in codes)
    if key == "midea48":
        raw = [ac.VARIANTS[key].wire.decode(ac_packets.read_pulses(c)) for c in codes]
        return bool(raw[0] and raw[0] == raw[1] and raw[0].hex() in ("a201ffffff7c", "a202ffffff7e"))
    if key in ext.COOLIX or key == "lg28":
        expected = bytes.fromhex("08810001" if key == "lg28" else "b24d6b94e01f")
        return all(ac.VARIANTS[key].wire.decode(ac_packets.read_pulses(c)) == expected for c in codes)
    if key in ext.FUJITSU_OFF:
        expected = on[:5] + (b"\x6d" if key == "fujitsu120" else b"\x6d\x92")
        return all(ext.FUJITSU_OFF[key].decode(ac_packets.read_pulses(c)) == expected for c in codes)
    if key in ext.TOSHIBA:
        return _toshiba_swing(key, codes, on, (4, 4))
    return False


def _toshiba_swing(key, codes, on, values):
    wire = ac_packets.Wire((4400, 4300), 580, 490, 1600, (7,), msb=True)
    if key == "toshiba72_repeat":
        wire = ac_packets.Wire((4400, 4300), 580, 490, 1600, (7, 7), 7400, msb=True, mirror="same")
    for code, value in zip(codes, values, strict=True):
        packet = wire.decode(ac_packets.read_pulses(code))
        if not packet or packet[:6] != bytes([242, 13, on[2]-2, on[3]+2, 33, value]):
            return False
        if ac._finish(key, packet) != packet:
            return False
    return True


def _separate_swing(key, on, config, plan, slots, base):
    if not slots:
        return False
    codes = [base[i] for i in slots]
    if config["toggle"]:
        return _same_toggle(key, codes, on)
    if key in ext.TOSHIBA and not config["positions"]:
        return _toshiba_swing(key, codes, on, [1 if plan[i]["state"]["swing"] == "auto" else 2 for i in slots])
    if key == "lg28":
        for i in slots:
            swing = plan[i]["state"]["swing"]
            n = {"auto": 20, "off": 21}.get(swing)
            if n is None:
                n = 3 + int(swing[-1])
            frame = ac.VARIANTS[key].wire.decode(ac_packets.read_pulses(base[i]))
            if not frame or int.from_bytes(frame, "big") >> 4 != (0x881300 | n):
                return False
        return True
    return False


async def inspect(hass, source, config, plan, refs, records):
    """Detect the family only from frames captured by this setup session."""
    size = len(guided.build_plan(config, guided.CLIMATE))
    codes = await guided.plan_codes(hass, source, records)
    base = codes[:size]
    result = await guided.analyze(hass, source, config, guided.CLIMATE, records[:size], codes=base)
    slots = [i for i, step in enumerate(plan) if step["action"] == "swing"]
    fields = guided.CLIMATE
    if result["protocol"] == "lg2":
        for i in slots:
            if lg.decode(base[i]) is None or (lg.decode(base[i]) == 0x8810001 and not config["toggle"]):
                result["blocked"].append(i+1)
        if config["toggle"] and not _same_toggle("lg2", [base[i] for i in slots]):
            result["blocked"].extend(i+1 for i in slots)
    else:
        first = ac.identify(base[0])
        separate = bool(first and all(base[i] for i in slots) and _separate_swing(*first, config, plan, slots, base))
        grouped = [i for i in range(size) if not separate or i not in slots]
        frames = [ac.identify(base[i], off_for=first[0] if first and i == size-1 else None) for i in grouped]
        # A single physical swing key can still transmit two different full
        # states. Only treat it as a toggle if both standalone packets match.
        combined = bool(slots and not separate)
        candidate = {**config, "toggle": False} if combined else config
        match = ac_profiles.calibrate(candidate, [plan[i] for i in grouped], frames)
        if match:
            config = candidate
            result = {**match, "blocked": []}
            if combined:
                fields = guided.CLIMATE + ["swing"]
        else:
            # Unknown or conflicting samples: do not infer an independent
            # command or silently turn a wrong sample into a generated preset.
            fields = guided.CLIMATE + (["swing"] if slots else [])
            result["blocked"].extend(i+1 for i in slots)
            for i, frame in zip(grouped, frames, strict=True):
                # Skipping a climate sample rules out generation. Keep the
                # remaining exact LG samples only when their full word agrees.
                intent = plan[i]["action"]
                word = lg.decode(base[i])
                exact = (result.get("skipped") and i not in slots and word is not None
                         and word == lg.climate_word(plan[i]["state"],
                                                     intent if intent in ("on", "off") else "adjust", config))
                if not exact and (frame or word is not None):
                    result["blocked"].append(i+1)
            if (first and first[0] in ext.TOGGLE_POWER) or (base[0] and base[0] == base[-1]):
                result["blocked"].extend((1, size))
    result["blocked"] = sorted(set(result["blocked"]))
    profile = guided.make_profile(config, fields, refs[:size], result)
    if "calibration" in result:
        profile["calibration"] = result["calibration"]
    extras, used = {}, {_auxiliary(code) for code in base} if len(plan) > size else set()
    for i in range(size, len(plan)):
        step = plan[i]
        key = step["control"]
        if step["action"] == "mode_key":
            # The user selected this mode and explicitly recorded the full
            # key. Replay it verbatim, without making it a climate sample.
            mode = step["state"]["mode"]
            if not refs[i] and (step["signal"] == "press" or
                                not refs[i + (1 if step["signal"] == "on" else -1)]):
                continue
            extras.setdefault(key, {}).setdefault(mode, {})[step["signal"]] = refs[i]
            continue
        if step["attempt"] == 2 or not (refs[i] and refs[i+1]):
            continue
        command = _auxiliary(codes[i], key, step.get("hours"))
        ok = command and command == _auxiliary(codes[i+1], key, step.get("hours")) and command not in used
        extras[key] = refs[i] if ok else None
        if ok:
            used.add(command)
    if not any(profile["refs"]):
        # Only additional keys were recorded. No climate references to keep.
        profile.update(refs=[], blocked=[])
    return guided.restore_profile(profile), extras


def make_device(draft, emitter, profile, extras, language):
    """A plain editable studio template. No special locked controls."""
    es = language == "es"
    config = profile["config"]
    independent = "swing" not in profile["fields"]
    swings = ac_profiles.swings(config)
    plan = guided.build_plan(config, profile["fields"])
    state = {**plan[0]["state"], "power": False,
             "swing": "off" if not swings or "off" in swings else swings[0]}
    rows = [dict(id=uuid4().hex, type="display", style="modern", height=2, width=3,
                 accent="#ffffff", fields={"swing": bool(swings)})]
    studio = dict(type="stateful", state=state, rows=rows, savedStates=[],
                  guide=profile, limits=deepcopy(config["limits"]))
    functions = []
    device = dict(id=draft["id"], name=draft["name"], icon=draft["icon"], studio=studio,
                  functions=functions)

    def add_row(cells):
        rows.append(dict(id=uuid4().hex, type="buttons", columns=len(cells), height=1, cells=cells))

    def control(name, icon, action="learned", color="#53eeb3", **kwargs):
        return {"id": uuid4().hex, "type": "button", "name": name, "icon": icon,
                "color": color, "action": action, "showName": True, **kwargs}

    def learned(node, ref):
        key = node["id"]
        prefix = presets.entity_slug(emitter["name"] + " " + draft["name"])[:142].rstrip("_") or "ir_pro"
        kind = "switch" if node["type"] == "dual" else "button"
        entity = kind + "." + prefix + "_" + (presets.entity_slug(node["name"]) or key)
        signals = ref if isinstance(ref, dict) else {"press": ref}
        functions.append(dict(key=key, type=kind, name=node["name"], icon=node["icon"],
                              color=node["color"], entity=entity,
                              signal_refs={slot: r for slot, r in signals.items() if r}))

    mode = control("Modo" if es else "Mode", "snowflake", "open_group", "#f2b636", type="group", group="mode")
    power = control("Encendido/apagado" if es else "On/off", "power", "power_on", "#6cd9a2",
                    type="dual", actions=[
                        control("Apagado" if es else "Off", "power-off", "power_on", "#ff8b80"),
                        control("Encendido" if es else "On", "power", "power_off", "#6cd9a2")])
    fan = control("Ventilador" if es else "Fan", "fan", "open_group", "#56c4ed", type="group",
                  group="fan", fanSpeedCount=config["count"], fanAuto=config["automatic"])
    add_row([mode, power, fan])
    swing = None
    if swings:
        swing = control("Oscilación" if es else "Swing", "swing", "open_group", "#c6b5ff",
                        type="group", group="swing", sendMode="independent" if independent else "settings",
                        swingPositionCount=config["positions"], swingAuto=config["continuous"], swingOff=config["stop"])
        if independent and config["toggle"]:
            swing = control(swing["name"], "swing", "swing", "#c6b5ff", sendMode="independent")
            child = control(swing["name"], "swing", color=swing["color"], value="swing", action_index=0)
            swing["independentActions"] = [child]
            i = next(i for i, item in enumerate(plan) if item["action"] == "swing")
            learned(child, profile["refs"][i] if i+1 not in profile["blocked"] else None)
            functions[-1]["state_effect"] = {"swing_toggle": True}
    add_row([control("Bajar" if es else "Down", "minus", "temp_down"), swing,
             control("Subir" if es else "Up", "plus", "temp_up")])
    if independent and swings and not config["toggle"]:
        device["layout"] = {"rows": []}
        guided.configure_folders(device, profile, language)
        del device["layout"]  # validate_model builds the canonical index for all real functions
        for fn in functions:
            fn["entity"] = "button." + presets.entity_slug(
                " ".join((emitter["name"], draft["name"], swing["name"], fn["name"])))[:210].rstrip("_")
    buttons = []
    for key, ref in extras.items():
        spanish, english, icon = EXTRAS[key]
        name = spanish if es else english
        if key == "timer":
            hours = next(step["hours"] for step in draft["plan"] if step.get("control") == key)
            name = ("Apagar en " if es else "Turn off in ") + str(hours) + " h"
        node = control(name, icon, color="#fff8ad")
        if isinstance(ref, dict):
            node.update(type="by_mode", action="open_group", children=[], modeMap={m: m for m in ref})
            for mode_key, signal in ref.items():
                label = name + " · " + MODE_NAMES[mode_key][0 if es else 1]
                child = control(label, icon, color=node["color"], value=mode_key)
                if "on" in signal:
                    child.update(type="dual", actions=[
                        control("Activar" if es else "Activate", icon, color=node["color"]),
                        control("Desactivar" if es else "Deactivate", icon, color=node["color"])])
                node["children"].append(child)
                learned(child, signal)
        else:
            learned(node, ref)
        buttons.append(node)
    for i in range(0, len(buttons), 3):
        add_row(buttons[i:i+3])
    if profile["protocol"] == "manual":
        # Exact learned states remain automatable, without synthesising any
        # combinations. Collapse duplicate adjustment samples of the same state.
        seen = set()
        for i, step in enumerate(plan):
            if not profile["refs"] or i+1 in profile["blocked"] or step["action"] == "swing":
                continue
            settings = step["state"]
            intent = "on" if step["action"] in ("on", "off") else "adjust"
            identity = (intent, tuple(settings.items()))
            if identity in seen:
                continue
            seen.add(identity)
            name, icon = presets._label(settings, es)
            if intent == "adjust":
                name = ("Ajuste" if es else "Adjust") + name[name.index(" · "):]
            node = control(name, icon)
            learned(node, profile["refs"][i])
            studio["savedStates"].append(dict(id=node["id"], name=name, intent=intent, settings=settings,
                                              controlled_fields=profile["fields"] if settings["power"] else ["power"]))
        # No private shadow copies of editable states.
        studio["guide"] = {**profile, "refs": [], "blocked": []}
    return device


def preview(emitter, device, language, extras, blocked):
    studio = device["studio"]
    profile = studio["guide"]
    generated = sum(1 for _ in presets.buttons(emitter, device, language, {}))
    key = profile["protocol"]
    variant = ac.VARIANTS.get(key)
    rows = [[{"name": node["name"], "icon": node["icon"], "color": node["color"]} if node else None
             for node in row["cells"]] for row in studio["rows"] if row["type"] == "buttons"]
    states = generated + len(studio["savedStates"])
    capabilities = ac_profiles.capabilities(profile, studio["limits"]) if variant else {}
    return {"protocol": key, "label": variant.name if variant else "LG2" if key == "lg2" else "",
            "blocked": blocked, "rows": rows, "states": states, "togglePower": key in ext.TOGGLE_POWER,
            "capabilities": capabilities, "fields": profile["fields"],
            "independent": len(device["functions"]) - len(studio["savedStates"]),
            "pending": [name for name, ref in extras.items() if not ref],
            "modeKeys": [{"control": key, "mode": mode, "learned": all(signal.values()),
                          "missing": [side for side, r in signal.items() if not r]}
                         for key, signals in extras.items() if isinstance(signals, dict)
                         for mode, signal in signals.items()]}
