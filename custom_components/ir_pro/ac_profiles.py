"""Server-only calibration and the shared set of selectable, encodable states."""

from . import ac_protocols as ac
from . import ac_extended as ext


def swings(config):
    values = [f"position_{n + 1}" for n in range(config["positions"])]
    if config["continuous"]:
        values.append("auto")
    if config["stop"]:
        values.append("off")
    return values


def capabilities(profile, limits):
    """The picker, the preset generator and the sender enforce the same limits."""
    key, config = profile["protocol"], profile["config"]
    variant = ac.VARIANTS[key]
    speeds = list(variant.fan_map(config))
    result = {}
    for mode in config.get("modes", ac.MODES):
        if variant.modes[ac.MODES.index(mode)] is None:
            continue
        rule = limits[mode]
        low, high = max(variant.bounds[0], rule["low"]), min(variant.bounds[1], rule["high"])
        step = rule["step"]
        fans = speeds
        if key in ac.EXTENDED:
            low, high, fans = ext.restrictions(key, mode, low, high, fans)
        if key == "gree64" and mode == "dry":
            fans = ["low"]
        if key == "samsung" and mode == "auto":
            fans = ["auto"] if config["automatic"] else []
        if key == "tcl112" and mode == "fan":
            fans = ["high"]
        if key == "gree64" and mode == "auto":
            low = high = 25
            if not rule["low"] <= low <= rule["high"]:
                continue
        if key == "sharp104" and mode == "auto":
            # A907 clears the entire temperature byte in Auto and Dry.
            step = 0
        elif mode not in ("fan", "dry") and (
                not step or low > high or step == .5 and not variant.half):
            continue
        if not fans:
            continue
        result[mode] = dict(low=low, high=high, step=step, fans=fans)
    return result


def _patch(key, config, template, action, state, vane):
    mode = state["mode"]
    fan = ac.VARIANTS[key].fan_map(config)[state["fan"]]
    if key == "samsung" and mode == "auto":
        fan = 6
    temperature = state.get("temperature", 24)
    if mode in ("fan", "dry"):
        # Degrees do not distinguish these presets. Never inherit a stale
        # target outside the hardware range from the most recent other mode.
        temperature = 27 if mode == "fan" and key == "panasonic216" else 24
    return ac.encode_state(key, template, action, mode, temperature, fan, vane)


def _intent(key, b, action):
    """Some units use the same power key in both directions."""
    if key in ext.TOGGLE_POWER:
        if key in ext.DG11 and (b[15] == 1) != (action in ("on", "off")):
            return False
        if key == "kelon168" and bool(b[18] & 16) != (action != "off"):
            return False
        return bool(b[2] & 4) == (action in ("on", "off"))
    if key in ext.FUJITSU_OFF and action != "off" and (len(b) <= 7 or bool(b[8] & 1) != (action == "on")):
        return False
    if key in ext.HAIER and action == "off" and b[12] & 31 != 5:
        return False
    if key in ext.HITACHI and action == "off" and b[11] != 19:
        return False
    if key == "sharp104" and b[5] >> 4 != {"on": 1, "off": 2}.get(action, 3):
        return False
    return ac.power(key, b) == (action != "off")


def calibrate(config, plan, frames):
    """Require one protocol, matching intents, reproducible bytes and real off."""
    if len(plan) != len(frames) or not frames or not all(frames) or len({pair[0] for pair in frames}) != 1:
        return None
    key, on = frames[0]
    variant = ac.VARIANTS[key]
    rule = config["limits"][config["mode"]]
    if (config["mode"] not in ("cool", "heat") or not rule["step"]
            or rule["step"] == .5 and not variant.half or not variant.fan_map(config)
            or config["toggle"] and key not in ext.SHARED_SWING):
        return None
    off = frames[-1][1]
    if ((key in ext.FUJITSU_OFF and on[:5] != off[:5])
            or (key in ext.TOSHIBA and on[:4] != off[:4])
            or (key in ext.HAIER and on[0] != off[0])):
        return None
    cap = capabilities({"protocol": key, "config": config}, config["limits"]).get(config["mode"])
    if not cap:
        return None
    adjust = frames[1][1]
    vanes = {}
    for step, (_, raw) in zip(plan, frames, strict=True):
        action, state = step["action"], step["state"]
        if ac.wire_for(key, action).length != len(raw) or not _intent(key, raw, action):
            return None
        if action == "off":
            continue
        if not cap["low"] <= state["temperature"] <= cap["high"]:
            return None
        vane = ac.vane(key, on)
        if action == "swing":
            if key not in ac._VANES:
                return None
            vane = ac.vane(key, raw)
            if (vane in vanes.values() or state["swing"] == "off" and vane != ac.vane(key, on)
                    or config["stop"] and state["swing"] != "off" and vane == ac.vane(key, on)):
                return None
            vanes[state["swing"]] = vane
        if not _matches(key, _patch(key, config, on if action == "on" else adjust, action, state, vane), raw):
            return None
    # Reject unexpected differences (e.g. timer, turbo, or model flags)
    # between the start packet and the first change of temperature.
    start = on[:7] + on[14:] if key == "samsung" else on
    if not _matches(key, _patch(key, config, start, "up", plan[1]["state"], ac.vane(key, on)), adjust):
        return None
    if not _valid_vanes(key, vanes):
        return None
    return {"protocol": key, "calibration": {"on": on.hex(), "adjust": adjust.hex(), "vanes": vanes}}


def _valid_vanes(key, vanes):
    if not isinstance(vanes, dict) or not all(type(v) is int and 0 <= v <= 255 for v in vanes.values()):
        return False
    values = set(vanes.values())
    if key in ac.EXTENDED:
        mask = sum(bits >> shift for _, bits, shift in ext.VANES.get(key, ()))
        if any(value & ~mask for value in values):
            return False
        # The same vane angle has a different code in heat and cool.
        if key in ("haier112", "haier176") and {2, 3} <= values:
            return False
    return len(values) == len(vanes)


def _matches(key, expected, raw):
    if key in ext.DG11:
        # A minute may elapse during setup. Only clock bits may differ.
        b = bytearray(expected)
        b[6] = (b[6] & 224) | (raw[6] & 31)
        b[7] = (b[7] & 192) | (raw[7] & 63)
        expected = ac._finish(key, b)
    return expected == raw


def valid_profile(profile):
    key, config, data = profile["protocol"], profile["config"], profile.get("calibration")
    if not isinstance(data, dict) or set(data) != {"on", "adjust", "vanes"}:
        return False
    if (not ac.VARIANTS[key].fan_map(config) or profile["blocked"]
            or config["toggle"] and key not in ext.SHARED_SWING):
        return False
    for action in ("on", "adjust"):
        value = data[action]
        if not isinstance(value, str) or len(value) != ac.wire_for(key, action).length * 2:
            return False
        try:
            frame = bytes.fromhex(value)
        except ValueError:
            return False
        if (len(frame) != ac.wire_for(key, action).length or not ac.valid(key, frame)
                or not _intent(key, frame, action)):
            return False
    vanes = data["vanes"]
    return (_valid_vanes(key, vanes)
            and set(vanes) == (set(swings(config)) if "swing" in profile["fields"] else set()))


def resolve(profile, state, action, limits):
    if action == "off":
        return {"ref": profile["refs"][-1]}
    cap = capabilities(profile, limits).get(state["mode"])
    if not cap or state["fan"] not in cap["fans"]:
        return None
    target = state["temperature"]
    if cap["step"] and (not cap["low"] <= target <= cap["high"] or (target - cap["low"]) % cap["step"]):
        return None
    key, data = profile["protocol"], profile["calibration"]
    template = bytes.fromhex(data["on" if action == "on" else "adjust"])
    vane = ac.vane(key, template)
    if data["vanes"]:
        vane = data["vanes"].get(state.get("swing"))
        if vane is None:
            return None
    if key in ("haier112", "haier176") and vane in (2, 3):
        vane = 3 if state["mode"] == "heat" else 2
    frame = _patch(key, profile["config"], template, action, state, vane)
    if not ac.valid(key, frame) or not _intent(key, frame, action) or ac.vane(key, frame) != vane:
        return None
    return {"command": "b64:" + ac.wire_for(key, action).encode(frame)}


def targets(studio):
    profile = studio["guide"]
    yield {"power": False}
    for mode, cap in capabilities(profile, studio["limits"]).items():
        if step := cap["step"]:
            temperatures = [x / 2 if x % 2 else x // 2
                            for x in range(cap["low"] * 2, cap["high"] * 2 + 1, int(step * 2))]
        else:
            temperatures = [None]
        for temperature in temperatures:
            for fan in cap["fans"]:
                for swing in profile["calibration"]["vanes"] or [None]:
                    state = {"power": True, "mode": mode, "fan": fan}
                    if temperature is not None:
                        state["temperature"] = temperature
                    if swing is not None:
                        state["swing"] = swing
                    yield state
