"""One disposable Desktop transport experiment. Never installed as a plugin hook."""

import hashlib
import json
import pathlib
import sys


def digest(value):
    canonical = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def deny(reason):
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def observe(directory, event):
    # The reviewed hook command supplies this private fixture directory. No event
    # field is interpreted as a filesystem path. Use only a synthetic claim.
    scope = json.loads((directory / "scope.json").read_bytes())
    if (event.get("session_id"), event.get("cwd")) != (scope["session_id"], scope["cwd"]):
        return {}
    stage, tool = event["hook_event_name"], event["tool_name"]
    call = event.get("tool_use_id")
    if not isinstance(call, str) or not call:
        return {}
    args = event.get("tool_input")
    if tool == "Bash":
        (directory / "bash-control").touch()
        return {}
    if tool not in {
        "Agent",
        "spawn_agent",
        "collaboration.spawn_agent",
        "collaborationspawn_agent",
    }:
        return {}
    used = directory / "used.json"
    if stage == "PreToolUse":
        if args != scope["marker"]:
            return {}
        claim = json.loads((directory / "claim.json").read_bytes())
        if (
            claim["next_action"] != "SPAWN_ONCE"
            or claim["attempt_id"] != scope["attempt_id"]
            or digest(claim["spawn"]) != claim["transport_sha256"]
            or claim["transport_sha256"] != scope["transport_sha256"]
        ):
            return deny("The fixture contract changed")
        try:
            with used.open("x") as stream:
                json.dump(call, stream)
        except FileExistsError:
            return deny("This experiment has already consumed its claim")
        return {
            "hookSpecificOutput": {
                "hookEventName": stage,
                "permissionDecision": "allow",
                "updatedInput": claim["spawn"],
            }
        }
    if stage == "PostToolUse" and used.exists() and json.loads(used.read_bytes()) == call:
        evidence = {
            "session_id": scope["session_id"],
            "call_id": call,
            "arguments": args,
            "transport_sha256": digest(args),
            "tool_response": event.get("tool_response"),
        }
        with (directory / "post.json").open("x") as stream:
            json.dump(evidence, stream)
    return {}


if __name__ == "__main__":
    print(json.dumps(observe(pathlib.Path(sys.argv[1]), json.load(sys.stdin))))
