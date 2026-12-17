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


def plan_for(raw):
    config = guided.options(raw)
    config.setdefault("modes", list(lg.MODES))
    extras = raw.get("extras", [])
    if (not isinstance(extras, list) or len(extras) > len(EXTRAS)
            or not all(isinstance(k, str) and k in EXTRAS for k in extras)
            or len(extras) != len(set(extras))):
        guided.invalid()
    plan = guided.build_plan(config, guided.CLIMATE + ["swing"])
    for extra in extras:
        for attempt in (1, 2):
            plan.append({"action": "extra", "control": extra, "attempt": attempt, "state": {}})
    return config, plan


def _auxiliary(code):
    """Only independent command formats can be replayed as extra keys."""
    word = lg.decode(code)
    if word is not None:
        return ("lg", word) if word == 0x88C00A6 else None
    pulses = ac_packets.read_pulses(code)
    if not pulses:
        return None
    packet = ac.VARIANTS["midea48"].wire.decode(pulses)
    if packet and packet.hex() in ("a208ffffff75", "a209ffffff74", "a202ffffff7e"):
        return ("midea", packet)
    for key in ext.COOLIX:
        packet = ac.VARIANTS[key].wire.decode(pulses)
        if (packet and packet[::2].hex() in ("b2e003", "b5f5a2", "b5f5a5")
                and ac._finish(key, packet) == packet):
            return ("coolix", packet)
    if ac.VARIANTS["lg28"].wire.decode(pulses) == bytes.fromhex("088c00a6"):
        return ("lg28", 0x88c00a6)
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
    codes = await guided.async_codes(hass, source, records)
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
        separate = bool(first and _separate_swing(*first, config, plan, slots, base))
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
                if frame or lg.decode(base[i]) is not None:
                    result["blocked"].append(i+1)
            if (first and first[0] in ext.TOGGLE_POWER) or (base[0] and base[0] == base[-1]):
                result["blocked"].extend((1, size))
    result["blocked"] = sorted(set(result["blocked"]))
    profile = guided.make_profile(config, fields, refs[:size], result)
    if "calibration" in result:
        profile["calibration"] = result["calibration"]
    extras, used = {}, {_auxiliary(code) for code in base} if len(plan) > size else set()
    for i in range(size, len(plan), 2):
        command = _auxiliary(codes[i])
        ok = command and command == _auxiliary(codes[i+1]) and command not in used
        extras[plan[i]["control"]] = refs[i] if ok else None
        if ok:
            used.add(command)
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
        entity = "button." + prefix + "_" + (presets.entity_slug(node["name"]) or key)
        functions.append(dict(key=key, type="button", name=node["name"], icon=node["icon"],
                              color=node["color"], entity=entity, signal_refs={"press": ref} if ref else {}))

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
        node = control(spanish if es else english, icon, color="#fff8ad")
        learned(node, ref)
        buttons.append(node)
    for i in range(0, len(buttons), 3):
        add_row(buttons[i:i+3])
    if profile["protocol"] == "manual":
        # Exact learned states remain automatable, without synthesising any
        # combinations. Collapse duplicate adjustment samples of the same state.
        seen = set()
        for i, step in enumerate(plan):
            if i+1 in profile["blocked"] or step["action"] == "swing":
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
            "pending": [name for name, ref in extras.items() if not ref]}
