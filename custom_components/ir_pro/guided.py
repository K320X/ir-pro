"""Guided learning for AC remotes. Only the server can authorize synthesis."""

import json
from pathlib import Path
import re
from uuid import uuid4

from .errors import IRProError
from . import ac_extended, ac_profiles, ac_protocols, ir_signals, protocol_lg as lg

CLIMATE = ["power", "mode", "temperature", "fan"]


def invalid():
    raise IRProError("invalid_model", "El estado del mando no es válido.")


def options(data):
    """Bound the plan, including settings that do not fit the LG profile."""
    if not isinstance(data, dict) or not isinstance(data.get("mode"), str) or data["mode"] not in lg.MODES:
        invalid()
    config = {"mode": data["mode"], "limits": {}}
    for key, low, high in (("count", 1, 5), ("positions", 0, 6)):
        if type(data.get(key)) is not int or not low <= data[key] <= high:
            invalid()
        config[key] = data[key]
    for key in ("automatic", "continuous", "stop", "toggle", "split"):
        if type(data.get(key)) is not bool:
            invalid()
        config[key] = data[key]
    if config["toggle"] and (config["positions"] or not (config["continuous"] and config["stop"])):
        invalid()
    config["limits"] = validate_limits(data.get("limits"))
    if "modes" in data:
        modes = data["modes"]
        if (not isinstance(modes, list) or not 1 <= len(modes) <= len(lg.MODES)
                or not all(isinstance(m, str) and m in lg.MODES for m in modes)
                or config["mode"] not in modes or len(set(modes)) != len(modes)):
            invalid()
        config["modes"] = list(modes)
    return config


def validate_limits(limits):
    if not isinstance(limits, dict):
        invalid()
    clean = {}
    for mode in lg.MODES:
        rule = limits.get(mode)
        if not isinstance(rule, dict):
            invalid()
        low, high, step = (rule.get(k) for k in ("low", "high", "step"))
        if (type(low) is not int or type(high) is not int or not 1 <= low < high <= 99
                or type(step) not in (int, float) or step not in (0, 0.5, 1)
                or mode in ("dry", "fan") and step):
            invalid()
        clean[mode] = {"low": low, "high": high, "step": step}
    return clean


def apply_limits(studio):
    """Align the live target only. Never rewrite historical state entities."""
    state = studio["state"]
    rule = studio["limits"][state["mode"]]
    if step := rule["step"]:
        target = int(state["temperature"] / step + 0.5) * step
        state["temperature"] = max(rule["low"], min(rule["high"], target))


def build_plan(config: dict, fields: list) -> list:
    """One deterministic sequence. Swing can be independent or in the state."""
    if fields not in (CLIMATE, CLIMATE + ["swing"]):
        invalid()
    mode = config["mode"]
    limits = config["limits"][mode]
    step = limits["step"]
    target = min(limits["high"] - step, max(limits["low"], 24))
    base = {"power": True, "mode": mode, "fan": "low", "temperature": target}
    if "swing" in fields:
        base["swing"] = "off"
    plan = [{"action": "on", "state": base}]
    if step:
        plan.extend([
            {"action": "up", "state": {**base, "temperature": target + step}},
            {"action": "down", "state": base},
        ])
    speeds = lg.FAN_VALUES[1:config["count"]]
    tests = list(dict.fromkeys(speeds[:1] + speeds[-1:]))
    if config["automatic"]:
        tests.append("auto")
    for fan in tests:
        plan.append({"action": "fan", "state": {**base, "fan": fan}})
    last = plan[-1]["state"]
    swings = [f"position_{n+1}" for n in range(config["positions"])]
    if config["continuous"]:
        swings.append("auto")
    if config["stop"]:
        swings.append("off")
    for value in swings:
        plan.append({"action": "swing", "state": {**(last if "swing" in fields else {}), "swing": value}})
    plan.append({"action": "off", "state": {"power": False}})
    return plan


def validate_refs(refs, plan):
    """Keep a slot for every step. Only null can denote an explicit skip."""
    if not isinstance(refs, list) or len(refs) != len(plan):
        invalid()
    captured = [r for r in refs if r is not None]
    if (not captured or not all(isinstance(r, str) and re.fullmatch(r"[0-9a-f]{32}", r)
                                for r in captured) or len(set(captured)) != len(captured)):
        invalid()


async def plan_codes(hass, source, records):
    """Never look up a missing command, or shift later recordings into its slot."""
    codes = iter(await async_codes(hass, source, [r for r in records if r is not None]))
    return [next(codes) if r is not None else None for r in records]


def read_codes(path, records):
    """Read only the native commands we know, keeping snapshots independent."""
    data = {}
    if path is not None:
        try:
            path = Path(path)
            with path.open("r", encoding="utf-8") as file:
                store = json.load(file)
            # Never migrate or repair files owned by another integration.
            if (isinstance(store, dict) and store.get("version", 1) == 1
                    and store.get("key", path.name) == path.name):
                data = store.get("data", {})
        except (OSError, ValueError, RecursionError):
            data = {}
    codes = []
    for record in records:
        command = record["command"]
        if command.startswith(ir_signals.RAW):
            try:
                codes.append(ir_signals.packet(command))
            except ValueError:
                codes.append(None)  # Keep the original key, never infer an unsupported carrier.
        elif command.startswith("b64:"):
            codes.append(command[4:])
        else:
            group = data.get(record["device"]) if isinstance(data, dict) else None
            code = group.get(command) if isinstance(group, dict) else None
            # An unknown storage format is not evidence of a protocol match.
            codes.append(code if isinstance(code, str) and code else None)
    return codes


async def async_codes(hass, source, records):
    """Never use a client-supplied path or read a file on the event loop."""
    identifier = getattr(source, "unique_id", "")
    if (not isinstance(identifier, str) or not re.fullmatch(r"[a-fA-F0-9]{12}", identifier)
            or getattr(source, "entity_id", "").startswith("infrared.")
            or all(r["command"].startswith(("b64:", ir_signals.RAW)) for r in records)):
        return read_codes(None, records)
    path = hass.config.path(".storage", f"broadlink_remote_{identifier}_codes")
    return await hass.async_add_executor_job(read_codes, path, records)


async def analyze(hass, source, config, fields, records, *, codes=None):
    """Validate all climate samples. Independent louvres use their own recordings."""
    plan = build_plan(config, fields)
    result = {"protocol": "manual", "mismatch": [], "total": len(plan)}
    if codes is None:
        codes = await plan_codes(hass, source, records)
    words = [lg.decode(code) for code in codes]
    compatible = (fields == CLIMATE and config["mode"] in ("cool", "heat")
                  and config["limits"][config["mode"]]["step"] == 1
                  and config["count"] in lg.FAN_CODES)
    comparable = 0
    skipped = [i for i, record in enumerate(records, 1) if record is None]
    unsafe = skipped.copy()
    for index, (sample, word) in enumerate(zip(plan, words, strict=True)):
        action = sample["action"]
        if action == "swing" and fields == CLIMATE:
            # Never copy a recognized power or mode packet into an independent slot.
            if word is not None:
                swing = sample["state"]["swing"]
                value = {"auto": 20, "off": 21}.get(swing)
                if value is None:
                    value = 3 + int(swing[-1])
                expected = 0x8813000 | (value << 4)
                is_toggle = word == 0x8810001 and swing in ("auto", "off")
                if not is_toggle and (word & ~15) != expected:
                    unsafe.append(index + 1)
            continue
        intent = action if action in ("on", "off") else "adjust"
        expected = lg.climate_word(sample["state"], intent, config)
        if word is None or word != expected:
            result["mismatch"].append(index + 1)
        if word is not None:
            comparable += 1
            if (intent == "off" and word != lg.OFF
                    or intent != "off" and (word >> 16 != 0x880 or bool(word & 0x8000) != (intent == "adjust"))):
                unsafe.append(index + 1)
    if not compatible or comparable < 2:
        result["mismatch"] = []
    elif not result["mismatch"]:
        result["protocol"] = "lg2"
    # Unknown packets can be saved as-is. Suppress conflicting decoded
    # packets, without rejecting unreadable but valid native captures.
    result["skipped"] = skipped
    result["blocked"] = sorted(set(unsafe + [i for i in result["mismatch"] if words[i-1] is not None]))
    return result


def make_profile(config, fields, refs, result):
    return {"config": config, "fields": fields, "refs": refs, "blocked": result.get("blocked", []),
            "protocol": result["protocol"], "enabled": True}


def restore_profile(profile):
    """Restore only the server-written fields, never client-supplied detection."""
    if not isinstance(profile, dict):
        invalid()
    config = options(profile.get("config"))
    fields = profile.get("fields")
    refs = profile.get("refs")
    exact_only = profile.get("protocol") == "manual" and "modes" in config and refs == []
    plan = build_plan(config, fields)
    if (profile.get("protocol") not in ("manual", "lg2", *ac_protocols.VARIANTS) or type(profile.get("enabled")) is not bool
            or not isinstance(refs, list)):
        invalid()
    if not exact_only:
        validate_refs(refs, plan)
    blocked = profile.get("blocked", [])
    if not isinstance(blocked, list) or not all(type(i) is int and 1 <= i <= len(refs) for i in blocked):
        invalid()
    for i, ref in enumerate(refs, 1):
        if ref is None and (i not in blocked or (profile["protocol"] != "manual"
                             and not (profile["protocol"] == "lg2" and plan[i-1]["action"] == "swing"))):
            invalid()
    clean = {**make_profile(config, fields, refs, profile), "enabled": profile["enabled"]}
    if clean["protocol"] in ac_protocols.VARIANTS:
        clean["calibration"] = profile.get("calibration")
        separate = config["toggle"] or clean["protocol"] in (*ac_extended.TOSHIBA, "lg28")
        if (fields != CLIMATE + (["swing"] if ac_profiles.swings(config) and not separate else [])
                or not ac_profiles.valid_profile(clean)):
            invalid()
    return clean


def groups(studio):
    def visit(node):
        if node and node.get("type") == "group":
            yield node
            if node["group"] == "custom":
                for child in node.get("children", []):
                    yield from visit(child)
    for row in studio["rows"]:
        for node in row.get("cells", []):
            yield from visit(node)


def configure_folders(device, profile, language):
    """Fill empty independent slots only. Keep hidden options and their identities."""
    config = profile["config"]
    plan = build_plan(config, profile["fields"])
    indexes = {fn["key"]: fn for fn in device["functions"]}
    for folder in groups(device["studio"]):
        if folder["group"] == "fan":
            folder.update(fanSpeedCount=config["count"], fanAuto=config["automatic"])
        if folder["group"] != "swing":
            continue
        folder.update(swingPositionCount=config["positions"], swingAuto=config["continuous"],
                      swingOff=config["stop"])
        if folder.get("sendMode") != "independent":
            continue
        children = folder.setdefault("independentActions", [])
        for i, (sample, ref) in enumerate(zip(plan, profile["refs"], strict=True), 1):
            if sample["action"] != "swing" or i in profile["blocked"]:
                continue
            value = sample["state"]["swing"]
            child = next((node for node in children if node["value"] == value), None)
            if child is None:
                key = uuid4().hex
                names = ({"auto": "Oscilación", "off": "Desactivado"} if language == "es"
                         else {"auto": "Swing", "off": "Off"})
                name = names.get(value, ("Posición " if language == "es" else "Position ") + value[-1])
                visual = {"name": name, "icon": "swing", "color": folder["color"],
                          "showName": True, "state_effect": {"swing": value}, "type": "button"}
                child = dict(visual, id=key, action="learned", value=value)
                children.append(child)
                fn = dict(visual, key=key, entity="button.ir_pro_" + key, signal_refs={})
                device["functions"].append(fn)
                indexes[key] = fn
                device["layout"]["rows"].append({"id": "layout-" + key, "columns": 1,
                                                   "height": 2, "cells": [key]})
            indexes[child["id"]]["signal_refs"].setdefault("press", ref)


def active(studio, fields):
    profile = studio.get("guide")
    if not profile or not profile["enabled"] or profile["fields"] != fields:
        return False
    config = profile["config"]
    if "calibration" in profile:
        if any((f["swingPositionCount"], f["swingAuto"], f["swingOff"]) !=
               (config["positions"], config["continuous"], config["stop"])
               for f in groups(studio) if f["group"] == "swing"):
            return False
    return all((f["fanSpeedCount"], f["fanAuto"]) == (config["count"], config["automatic"])
               for f in groups(studio) if f["group"] == "fan")


def resolve(profile, state, action, limits):
    """Exact samples work even for unknown protocols. Never interchange on and adjust."""
    if action not in ("on", "off", "up", "down", "mode", "fan", "swing", "adjust"):
        invalid()
    if state["power"] != (action != "off"):
        invalid()
    config = profile["config"]
    if state["power"] and state["mode"] not in config.get("modes", lg.MODES):
        return None
    if "calibration" in profile:
        return ac_profiles.resolve(profile, state, action, limits)
    if state["power"]:
        rule = limits[state["mode"]]
        target = state["temperature"]
        if rule["step"] and (not rule["low"] <= target <= rule["high"] or (target - rule["low"]) % rule["step"]):
            return None
    # New partial setups store each usable sample as a normal editable state.
    # This ensures deleting or relearning a button immediately affects playback.
    if profile["protocol"] == "manual" and not profile["refs"]:
        return None
    plan = build_plan(config, profile["fields"])
    for i, (sample, ref) in enumerate(zip(plan, profile["refs"], strict=True), 1):
        if i in profile["blocked"] or sample["action"] != action or "power" not in sample["state"]:
            continue
        if all(state[k] == v for k, v in sample["state"].items()
               if k != "temperature" or config["limits"][state["mode"]]["step"] or limits[state["mode"]]["step"]):
            return {"ref": ref}
    if profile["protocol"] == "lg2" and profile["fields"] == CLIMATE:
        intent = action if action in ("on", "off") else "adjust"
        word = lg.climate_word(state, intent, {**config, "limits": limits})
        if word is not None:
            return {"command": "b64:" + lg.encode(word)}
    return None
