"""Resident requests, release boundaries and access to published tools."""

from copy import deepcopy

from . import program, rules, timing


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
    required = {"approved": "proposed", "rejected": "proposed", "disabling": "released", "enabling": "disabled"}
    if not project or project["stage"] != required[decision]:
        raise ValueError(f"{ref} 不能执行此审核操作")
    if decision == "disabling":
        project["disable_reason"] = reason
    elif decision == "enabling":
        transition(world, ref, "approved", reason)
    else:
        transition(world, ref, decision, reason)


def publish(world):
    """Called before the first decision of a new day, never mid-round."""
    for ref, project in world.get("projects", {}).items():
        if "disable_reason" in project:
            transition(world, ref, "disabled", project.pop("disable_reason"))
        elif project["stage"] == "approved":
            project.setdefault("records", {})
            project.update(version=1, released_day=world["day"])
            timing.released(world, project)
            transition(world, ref, "released", project["spec"]["description"])
            if "source" in project["spec"]:
                world["extension_events"][-1].update(
                    source=project["spec"]["source"], tests=len(project["tests"]),
                    review=project["review"], operations=project["spec"]["operations"])


def live(world):
    return {p["spec"]["name"]: p for p in world.get("projects", {}).values()
            if p["stage"] == "released"}


def catalogue(world, actor):
    tools = {}
    for name, project in live(world).items():
        spec, records = project["spec"], project["records"]
        code = "source" in spec
        keys = ("description", "inputs") if code else ("description", "from", "to", "by", "inputs")
        operations = {op: {k: rule[k] for k in keys} for op, rule in spec["operations"].items()}
        # A burst of unrelated activity must not bury someone's invitation.
        roles = {"owner"} if code else {op["by"] for op in operations.values()} - {"any", "owner"}
        relevant = [key for key, row in records.items()
                    if any(row.get(role) == actor for role in roles)]
        recent = list(records)[-8:] + relevant[-8:]
        tools[name] = {"description": spec["description"], "operations": operations,
                       "runtime": "python" if code else "rules",
                       "released_day": project["released_day"],
                       "records": {key: records[key] for key in recent}}
        if actor in project.get("requesters", {}):
            tools[name]["your_request"] = project["need"]
    return deepcopy(tools)


def invoke(tools, action, event, active, day, touched, *, world, available, locked):
    name, operation, args = action.get("name"), action.get("operation"), action.get("args")
    event["details"] = details = {"name": name, "operation": operation, "args": args}
    if not isinstance(name, str) or name not in tools:
        return "unknown_extension"
    project = tools[name]
    details["version"] = project["version"]
    key = args.get("id") if isinstance(args, dict) else None
    if isinstance(key, str) and (name, key) in touched:
        return "record_busy"
    if "source" in project["spec"]:
        try:
            details.update(program.apply(world, project, event["actor"], action, active, available, locked))
        except program.Refusal as exc:
            details["result"] = str(exc)
            return "tool_refused"
    else:
        if "device" in action or "pack" in action:
            return "invalid_arguments"
        details["changes"] = rules.apply(project["spec"], project["records"], operation, args,
                                         actor=event["actor"], day=day, site=event["site"], active=active)
    touched.add((name, key))
    return ""
