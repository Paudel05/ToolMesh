"""Regression comparison between two test runs of the same server."""

from __future__ import annotations

RANK = {"pass": 3, "warn": 2, "skip": 1, "info": 1, "fail": 0}


def _key(c: dict) -> str:
    return f"{c['id']}::{c.get('target') or ''}"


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
    new_checks = [{"id": c["id"], "name": c["name"], "target": c.get("target"), "after": c["status"]}
                  for k, c in hchecks.items() if k not in bchecks]
    removed_checks = [{"id": c["id"], "name": c["name"], "target": c.get("target"), "before": c["status"]}
                      for k, c in bchecks.items() if k not in hchecks]

    btools = {t["name"]: t for t in base.get("tools", [])}
    htools = {t["name"]: t for t in head.get("tools", [])}
    tools_added = sorted(set(htools) - set(btools))
    tools_removed = sorted(set(btools) - set(htools))
    schema_changed = []
    for n in sorted(set(btools) & set(htools)):
        b, h = btools[n], htools[n]
        if b.get("schema_hash") != h.get("schema_hash"):
            bi = (b.get("inputSchema") or {}).get("properties", {}) or {}
            hi = (h.get("inputSchema") or {}).get("properties", {}) or {}
            breq = set((b.get("inputSchema") or {}).get("required", []) or [])
            hreq = set((h.get("inputSchema") or {}).get("required", []) or [])
            schema_changed.append({
                "tool": n,
                "params_added": sorted(set(hi) - set(bi)),
                "params_removed": sorted(set(bi) - set(hi)),
                "newly_required": sorted(hreq - breq),
                "output_schema_changed": b.get("outputSchema") != h.get("outputSchema"),
                "breaking": bool((set(bi) - set(hi)) or (hreq - breq)),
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
        "tools_added": tools_added, "tools_removed": tools_removed, "schema_changed": schema_changed,
        "latency_changes": latency,
        "has_regressions": bool(regressions or tools_removed or any(s["breaking"] for s in schema_changed)),
    }
