"""Server-only calibration and the shared set of selectable, encodable states."""

from . import ac_protocols as ac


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
        rule = limits[mode]
        low, high = max(variant.bounds[0], rule["low"]), min(variant.bounds[1], rule["high"])
        step = rule["step"]
        fans = speeds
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
        if not fans or (mode not in ("fan", "dry") and
                        (not step or low > high or step == .5 and not variant.half)):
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


def calibrate(config, plan, frames):
    """Require one protocol, matching intents, reproducible bytes and real off."""
    if len(plan) != len(frames) or not frames or not all(frames) or len({pair[0] for pair in frames}) != 1:
        return None
    key, on = frames[0]
    variant = ac.VARIANTS[key]
    rule = config["limits"][config["mode"]]
    if (config["mode"] not in ("cool", "heat") or not rule["step"]
            or rule["step"] == .5 and not variant.half or not variant.fan_map(config)
            or not ac.power(key, on) or ac.power(key, frames[-1][1])
            or config["toggle"] and key != "midea48"):
        return None
    adjust = frames[1][1]
    vanes = {}
    for step, (_, raw) in zip(plan, frames, strict=True):
        action, state = step["action"], step["state"]
        if ac.wire_for(key, action).length != len(raw):
            return None
        if action == "off":
            continue
        if not ac.power(key, raw) or not variant.bounds[0] <= state["temperature"] <= variant.bounds[1]:
            return None
        vane = ac.vane(key, on)
        if action == "swing":
            if key == "midea48":
                return None
            vane = ac.vane(key, raw)
            if (vane in vanes.values() or state["swing"] == "off" and vane != ac.vane(key, on)
                    or config["stop"] and state["swing"] != "off" and vane == ac.vane(key, on)):
                return None
            vanes[state["swing"]] = vane
        if _patch(key, config, on if action == "on" else adjust, action, state, vane) != raw:
            return None
    # Reject unexpected differences (e.g. timer, turbo, or model flags)
    # between the start packet and the first change of temperature.
    start = on[:7] + on[14:] if key == "samsung" else on
    if _patch(key, config, start, "up", plan[1]["state"], ac.vane(key, on)) != adjust:
        return None
    return {"protocol": key, "calibration": {"on": on.hex(), "adjust": adjust.hex(), "vanes": vanes}}


def valid_profile(profile):
    key, config, data = profile["protocol"], profile["config"], profile.get("calibration")
    if not isinstance(data, dict) or set(data) != {"on", "adjust", "vanes"}:
        return False
    if (not ac.VARIANTS[key].fan_map(config) or profile["blocked"]
            or config["toggle"] and key != "midea48"):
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
                or not ac.power(key, frame)):
            return False
    vanes = data["vanes"]
    return (isinstance(vanes, dict) and set(vanes) == (set() if config["toggle"] else set(swings(config)))
            and all(type(v) is int and 0 <= v <= 255 for v in vanes.values())
            and len(set(vanes.values())) == len(vanes))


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
    frame = _patch(key, profile["config"], template, action, state, vane)
    if not ac.valid(key, frame) or not ac.power(key, frame) or ac.vane(key, frame) != vane:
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
