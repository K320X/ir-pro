"""Copy a saved remote without trusting signal data or profiles from the panel."""

from base64 import b64decode
from copy import deepcopy
from datetime import datetime
from uuid import uuid4

from . import guided, ir_signals, presets
from .errors import IRProError
from .studio import sync_studio
from .validation import signal_is_learned


def new_device(model, emitter, original, name, reserved):
    """Clone every editor identity, including nested actions and historical states."""
    remote = deepcopy(original)
    remote.update(id=uuid4().hex, name=name)
    identifiers = {}

    def fresh(old):
        if old not in identifiers:
            identifiers[old] = uuid4().hex
        return identifiers[old]

    occupied = set(reserved)
    occupied.update(fn["entity"] for e in model["emitters"] for d in e["devices"] for fn in d["functions"])
    domains = {"mode": "modo", "fan": "ventilador", "swing": "oscilacion"}
    for fn in remote["functions"]:
        effect = next(iter(fn.get("state_effect", {})), None)
        parts = [emitter["name"], name, domains.get(effect, ""), fn["name"]]
        suffix = presets.entity_slug(" ".join(parts))[:190].rstrip("_") or "funcion"
        stem = f'{fn["type"]}.{suffix}'
        entity, index = stem, 2
        while entity in occupied:
            entity = f"{stem}_{index}"
            index += 1
        occupied.add(entity)
        fn.update(key=fresh(fn["key"]), entity=entity, on=None)

    def visit(node):
        node["id"] = fresh(node["id"])
        for relation in ("cells", "children", "independentActions", "learnedActions"):
            for child in node.get(relation, []):
                if child:
                    visit(child)

    for row in remote["layout"]["rows"]:
        row["id"] = fresh(row["id"])
        row["cells"] = [fresh(key) if key else None for key in row["cells"]]
    studio = remote.get("studio")
    if studio:
        for node in studio["rows"] + studio["savedStates"]:
            visit(node)
    return remote


def _invalid_copy():
    raise IRProError("invalid_signal", "No se han podido leer todas las señales del mando original. No se ha creado una copia parcial.")


def _ir_command(code):
    """Accept an IR packet with a bounded payload and Broadlink zero padding."""
    if not isinstance(code, str) or not 8 <= len(code) <= 16384:
        _invalid_copy()
    try:
        packet = b64decode(code, validate=True)
    except ValueError:
        _invalid_copy()
    end = 4 + int.from_bytes(packet[2:4], "little")
    if (packet[:1] != b"\x26" or end <= 4 or not end <= len(packet) <= end + 16
            or any(packet[end:])):
        _invalid_copy()
    return "b64:" + code


async def attach_signals(hass, source, source_id, original, destination_id, target, records, *, native=False):
    """Bind fresh private records to the destination. No device I/O or Broadlink writes."""
    guide = original.get("studio", {}).get("guide")
    owners = {}
    for fn, clone in zip(original["functions"], target["functions"], strict=True):
        for side, ref in fn["signal_refs"].items():
            record = records.get(ref)
            if (not record or record["source_id"] != source_id or record["signal"] != side
                    or not signal_is_learned(record)):
                _invalid_copy()
            owners[ref] = clone["key"]
    for ref in (guide or {}).get("refs", []):
        if ref is None:  # A skipped step has no signal to copy.
            continue
        record = records.get(ref)
        if (not record or record["source_id"] != source_id or record["device_id"] != original["id"]
                or record["signal"] != "press" or not record.get("captured")):
            _invalid_copy()
        owners.setdefault(ref, uuid4().hex)

    # A native command name is only valid on the transmitter that learned it.
    # Take a local snapshot when crossing emitters, also for copies of copies.
    commands = {}
    if source_id != destination_id and owners:
        if (any(not records[ref]["command"].startswith(("b64:", ir_signals.RAW)) for ref in owners)
                and (not source or source.platform != "broadlink" or not source.entity_id.startswith("remote."))):
            _invalid_copy()
        codes = await guided.async_codes(hass, source, [records[key] for key in owners])
        for key, code in zip(owners, codes, strict=True):
            original_command = records[key]["command"]
            # Keep full timing precision and carrier between native endpoints.
            if native and original_command.startswith(ir_signals.RAW):
                commands[key] = original_command
            else:
                commands[key] = _ir_command(code)
            if native:
                try:
                    ir_signals.decode(commands[key])
                except ValueError:
                    _invalid_copy()

    refs = {ref: uuid4().hex for ref in owners}
    for ref, owner in owners.items():
        record = dict(records[ref], source_id=destination_id, device_id=target["id"], function_key=owner)
        if ref in commands:
            record.update(device="ir_pro_" + target["id"], command=commands[ref], tested=False,
                          verified=False, captured=True)
        records[refs[ref]] = record
    for fn, clone in zip(original["functions"], target["functions"], strict=True):
        clone["signal_refs"] = {side: refs[ref] for side, ref in fn["signal_refs"].items()}
        clone["signals"] = dict.fromkeys(clone["signal_refs"], True)
    if guide:
        target["studio"]["guide"] = guided.restore_profile({
            **guide, "refs": [refs[r] if r is not None else None for r in guide["refs"]]
        })
    if "studio" in target:
        sync_studio(target["studio"], target["functions"])


def _shape(device):
    """Match the actual function-to-control links, ignoring only per-copy data."""
    keys = {fn["key"]: i for i, fn in enumerate(device["functions"])}

    def normalize(value):
        if isinstance(value, list):
            return [normalize(item) for item in value]
        if not isinstance(value, dict):
            return value
        result = {k: normalize(v) for k, v in value.items()
                  if k not in ("id", "key", "on", "activeSide", "entity", "signals", "signal_refs", "signal")}
        if value.get("id") in keys:
            result["function_index"] = keys[value["id"]]
        return result

    studio = device["studio"]
    return (device["icon"], normalize(device["functions"]),
            normalize({k: v for k, v in studio.items() if k not in ("state", "guide")}))


def legacy_pairs(model, records):
    """Identify unambiguous cross-emitter copies made by the old panel."""
    devices = [(e["sourceId"], d) for e in model["emitters"] for d in e["devices"]]
    learned = {record["device_id"] for record in records.values()}
    originals = [(sid, d, _shape(d)) for sid, d in devices if d.get("studio", {}).get("guide")]
    if not originals:
        return
    for sid, target in devices:
        studio = target.get("studio", {})
        if ("guide" in studio or target["id"] in learned
                or any(fn["signal_refs"] for fn in target["functions"])):
            continue
        stamps = [s.get("createdAt") for s in studio.get("savedStates", [])]
        # A stock template, similar name or matching climate limits cannot
        # establish lineage. Require distinct, identical recording timestamps.
        if len(stamps) < 2 or not all(stamps) or len(set(stamps)) != len(stamps):
            continue
        try:
            if any(datetime.fromisoformat(stamp).tzinfo is None for stamp in stamps):
                continue
        except ValueError:
            continue
        shape = _shape(target)
        matches = [(origin, d) for origin, d, layout in originals if origin != sid and layout == shape]
        if len(matches) == 1:
            yield (*matches[0], sid, target)
