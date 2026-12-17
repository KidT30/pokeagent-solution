"""Canonical observation shared by the emulator API and its controller."""


def _position(value):
    if isinstance(value, dict):
        x, y = value.get("x"), value.get("y")
        if type(x) is int and type(y) is int:
            return {"x": x, "y": y}
    return None


def _mode(value):
    if value == "dialogue":
        return "dialog"
    return value if value in ("title", "overworld", "menu", "battle", "dialog") else None


def _map_id(value):
    if type(value) is int and 0 <= value <= 0xFFFF:
        return value
    if isinstance(value, str) and value:
        # The reader's stitched area ID is four uppercase hexadecimal digits.
        hex_id = value[2:] if value.startswith(("0x", "0X")) else value
        if len(hex_id) == 4 and all(c in "0123456789abcdefABCDEF" for c in hex_id):
            return int(hex_id, 16)
        return value if value.lower() != "unknown" else None
    return None


def scene_identity(state):
    """Return mode, map identity and local tile as JSON-ready values.

    Trust the producer's atomic control snapshot when provided. The fallback
    accepts older /state payloads and synthetic observations without inventing
    values for fields that were not observed.
    """
    if "control_scene" in state:
        scene = state["control_scene"] or {}
        return {
            "mode": _mode(scene.get("mode")),
            "map_id": _map_id(scene.get("map_id")),
            "position": _position(scene.get("position")),
        }

    game = state.get("game") or {}
    mode = _mode(game.get("game_state"))
    if game.get("is_in_battle") is True:
        mode = "battle"
    elif mode in (None, "overworld") and (game.get("dialogue_detected") or {}).get("has_dialogue") is True:
        mode = "dialog"

    map_data = state.get("map") or {}
    bank, number = map_data.get("map_bank"), map_data.get("map_number")
    if type(bank) is int and type(number) is int and 0 <= bank <= 0xFF and 0 <= number <= 0xFF:
        map_id = (bank << 8) | number
    else:
        stitched = (map_data.get("stitched_map_info") or {}).get("current_area") or {}
        map_id = next((value for key in (map_data.get("map_id"), map_data.get("id"), stitched.get("id"))
                       if (value := _map_id(key)) is not None), None)

    return {"mode": mode, "map_id": map_id, "position": _position((state.get("player") or {}).get("position"))}
