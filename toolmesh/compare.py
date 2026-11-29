"""Regression comparison between two test runs of the same server."""

from __future__ import annotations

RANK = {"pass": 3, "warn": 2, "skip": 1, "info": 1, "fail": 0}
SCHEMA_METADATA_KEYS = {"title", "description", "default", "examples", "deprecated"}


def _key(c: dict) -> str:
    return f"{c['id']}::{c.get('target') or ''}"


def _schema_contract(schema: dict) -> dict:
    """Return root schema constraints, excluding child properties and descriptive fields."""
    return {
        key: value
        for key, value in schema.items()
        if key not in SCHEMA_METADATA_KEYS | {"properties", "required"}
    }


def _property_contract(schema: object) -> object:
    if not isinstance(schema, dict):
        return schema
    return {key: value for key, value in schema.items() if key not in SCHEMA_METADATA_KEYS}


def compare(base: dict, head: dict) -> dict:
    """base = older run result, head = newer run result."""
    bchecks = {_key(c): c for c in base.get("checks", [])}
    hchecks = {_key(c): c for c in head.get("checks", [])}
    regressions, fixes, changed = [], [], []
    for k, hc in hchecks.items():
        bc = bchecks.get(k)
        if not bc or bc["status"] == hc["status"]:
            continue
        row = {"id": hc["id"], "name": hc["name"], "target": hc.get("target"), "before": bc["status"],
               "after": hc["status"], "message": hc.get("message"), "before_message": bc.get("message")}
        if RANK.get(hc["status"], 1) < RANK.get(bc["status"], 1) and hc["status"] in ("fail", "warn"):
            regressions.append(row)
        elif RANK.get(hc["status"], 1) > RANK.get(bc["status"], 1) and bc["status"] in ("fail", "warn"):
            fixes.append(row)
        else:
            changed.append(row)
    new_checks = [{"id": c["id"], "name": c["name"], "target": c.get("target"), "after": c["status"],
                   "message": c.get("message")}
                  for k, c in hchecks.items() if k not in bchecks]
    removed_checks = [{"id": c["id"], "name": c["name"], "target": c.get("target"), "before": c["status"]}
                      for k, c in bchecks.items() if k not in hchecks]
    new_failures = [
        {"id": c["id"], "name": c["name"], "target": c.get("target"), "before": "not present",
         "after": c["status"], "message": c.get("message")}
        for key, c in hchecks.items() if key not in bchecks and c["status"] == "fail"
    ]
    regressions.extend(new_failures)

    btools = {t["name"]: t for t in base.get("tools", [])}
    htools = {t["name"]: t for t in head.get("tools", [])}
    tools_added = sorted(set(htools) - set(btools))
    tools_removed = sorted(set(btools) - set(htools))
    schema_changed, tools_changed = [], []
    for n in sorted(set(btools) & set(htools)):
        b, h = btools[n], htools[n]
        description_changed = b.get("description") != h.get("description")
        annotations_changed = (b.get("annotations") or {}) != (h.get("annotations") or {})
        if description_changed or annotations_changed:
            tools_changed.append({
                "tool": n,
                "description_changed": description_changed,
                "annotations_changed": annotations_changed,
            })
        raw_before_input = b.get("inputSchema")
        raw_after_input = h.get("inputSchema")
        schema_changed_for_tool = (
            raw_before_input != raw_after_input or b.get("outputSchema") != h.get("outputSchema")
        )
        if schema_changed_for_tool:
            before_input = raw_before_input if isinstance(raw_before_input, dict) else {}
            after_input = raw_after_input if isinstance(raw_after_input, dict) else {}
            before_properties = before_input.get("properties")
            after_properties = after_input.get("properties")
            bi = before_properties if isinstance(before_properties, dict) else {}
            hi = after_properties if isinstance(after_properties, dict) else {}
            breq = {name for name in before_input.get("required", []) or [] if isinstance(name, str)}
            hreq = {name for name in after_input.get("required", []) or [] if isinstance(name, str)}
            params_removed = sorted(set(bi) - set(hi))
            newly_required = sorted(hreq - breq)
            changed_parameters = sorted(
                name for name in set(bi) & set(hi) if bi[name] != hi[name]
            )
            breaking_parameters = sorted(
                name for name in changed_parameters
                if _property_contract(bi[name]) != _property_contract(hi[name])
            )
            input_root_changed = _schema_contract(before_input) != _schema_contract(after_input)
            output_schema_changed = b.get("outputSchema") != h.get("outputSchema")
            schema_changed.append({
                "tool": n,
                "params_added": sorted(set(hi) - set(bi)),
                "params_removed": params_removed,
                "newly_required": newly_required,
                "changed_parameters": changed_parameters,
                "breaking_parameters": breaking_parameters,
                "input_schema_changed": before_input != after_input,
                "input_root_changed": input_root_changed,
                "output_schema_changed": output_schema_changed,
                "breaking": bool(
                    params_removed or newly_required or breaking_parameters or input_root_changed
                    or output_schema_changed
                ),
            })
            if output_schema_changed:
                tools_changed.append({
                    "tool": n,
                    "description_changed": False,
                    "annotations_changed": False,
                    "output_schema_changed": True,
                })

    bex = {e["tool"]: e for e in base.get("tool_executions", []) if e.get("latency_ms") is not None}
    latency = []
    for e in head.get("tool_executions", []):
        b = bex.get(e["tool"])
        if b and e.get("latency_ms") is not None:
            d = e["latency_ms"] - b["latency_ms"]
            if abs(d) >= 100 and b["latency_ms"] > 0 and abs(d) / b["latency_ms"] >= 0.5:
                latency.append({"tool": e["tool"], "before_ms": b["latency_ms"], "after_ms": e["latency_ms"],
                                "slower": d > 0})

    bs, hs = base.get("summary", {}), head.get("summary", {})
    return {
        "base_started_at": base.get("started_at"), "head_started_at": head.get("started_at"),
        "score_before": bs.get("score"), "score_after": hs.get("score"),
        "protocol_before": base.get("protocol_version"), "protocol_after": head.get("protocol_version"),
        "server_version_before": (base.get("server_info") or {}).get("version"),
        "server_version_after": (head.get("server_info") or {}).get("version"),
        "regressions": regressions, "fixes": fixes, "changed": changed,
        "new_checks": new_checks, "removed_checks": removed_checks,
        "tools_added": tools_added, "tools_removed": tools_removed, "tools_changed": tools_changed,
        "schema_changed": schema_changed,
        "latency_changes": latency,
        "has_regressions": bool(
            regressions or tools_removed or any(s["breaking"] for s in schema_changed)
        ),
    }
