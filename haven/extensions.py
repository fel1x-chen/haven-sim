"""Resident requests, release boundaries and access to published tools."""

from copy import deepcopy

from .rules import apply, RuleError


def collect(world, events):
    for event in events:
        need = event.get("need")
        if not need:
            continue
        projects = world.setdefault("projects", {})
        key = " ".join(need.split()).casefold()
        duplicate = next((ref for ref, p in projects.items()
                          if " ".join(p["need"].split()).casefold() == key), None)
        if duplicate:
            event["duplicate_of"] = duplicate
            projects[duplicate]["requesters"][event["actor"]] = event["id"]
            continue
        projects[event["id"]] = {"need": need, "stage": "pending", "day": world["day"],
                                 "requesters": {event["actor"]: event["id"]}}


def transition(world, ref, stage, text):
    project = world["projects"][ref]
    project.update(stage=stage, note=text)
    event = {"kind": "extension", "ref": ref, "stage": stage, "text": text,
             "name": project.get("spec", {}).get("name", "")}
    if "version" in project:
        event["version"] = project["version"]
    world.setdefault("extension_events", []).append(event)


def take_updates(world):
    updates = world.pop("extension_events", [])
    for index, event in enumerate(updates, world.get("next_event_id", 1)):
        event["id"] = f"E{index}"
        world["next_event_id"] = index + 1
    return updates


def review(world, ref, decision, reason):
    project = world.get("projects", {}).get(ref)
    required = {"approved": "proposed", "rejected": "proposed", "disabling": "released"}
    if not project or project["stage"] != required[decision]:
        raise ValueError(f"{ref} 不能执行此审核操作")
    if decision == "disabling":
        project["disable_reason"] = reason
    else:
        transition(world, ref, decision, reason)


def publish(world):
    """Called before the first decision of a new day, never mid-round."""
    for ref, project in world.get("projects", {}).items():
        if "disable_reason" in project:
            transition(world, ref, "disabled", project.pop("disable_reason"))
        elif project["stage"] == "approved":
            project.update(version=1, records={}, released_day=world["day"])
            transition(world, ref, "released", project["spec"]["description"])


def live(world):
    return {p["spec"]["name"]: p for p in world.get("projects", {}).values()
            if p["stage"] == "released"}


def catalogue(world, actor):
    tools = {}
    for name, project in live(world).items():
        spec, records = project["spec"], project["records"]
        operations = {op: {k: rule[k] for k in ("description", "from", "to", "by", "inputs")}
                      for op, rule in spec["operations"].items()}
        # A burst of unrelated activity must not bury someone's invitation.
        roles = {op["by"] for op in operations.values()} - {"any", "owner"}
        relevant = [key for key, row in records.items()
                    if any(row.get(role) == actor for role in roles)]
        recent = list(records)[-8:] + relevant[-8:]
        tools[name] = {"description": spec["description"], "operations": operations,
                       "released_day": project["released_day"],
                       "records": {key: records[key] for key in recent}}
        if actor in project.get("requesters", {}):
            tools[name]["your_request"] = project["need"]
    return deepcopy(tools)


def invoke(tools, action, event, active, day, touched):
    name, operation, args = action.get("name"), action.get("operation"), action.get("args")
    event["details"] = details = {"name": name, "operation": operation, "args": args}
    if not isinstance(name, str) or name not in tools:
        return "unknown_extension"
    project = tools[name]
    details["version"] = project["version"]
    key = args.get("id") if isinstance(args, dict) else None
    if isinstance(key, str) and (name, key) in touched:
        return "record_busy"
    try:
        changes = apply(project["spec"], project["records"], operation, args,
                        actor=event["actor"], day=day, site=event["site"], active=active)
    except RuleError as exc:
        return str(exc)
    details["changes"] = changes
    touched.add((name, key))
    return ""
