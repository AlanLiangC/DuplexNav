"""Read-only stream extension for the pinned local owner.

No scoring, action handling, scheduling, budget, physics or rendering code is
replaced. The sole additional RPC reads the SDK's existing public RGB queue.
"""

from local400 import owner
from local400.driver import public

dispatch = owner.dispatch


def dispatch_with_rgb(resident, operation, payload):
    if operation != "public_rgb":
        return dispatch(resident, operation, payload)
    page = resident.current.published.rgb_frames(
        after=payload["after"], timeout=payload["wait"], decisions_only=False
    )
    return dict(
        done=page["done"],
        frames=[
            dict(
                sequence=f["sequence"],
                observation=public(f["observation"]),
                decisions=f.get("decisions") or [f.get("decision") or {}],
            )
            for f in page["frames"]
        ],
    )


if __name__ == "__main__":
    owner.dispatch = dispatch_with_rgb
    owner.main()
