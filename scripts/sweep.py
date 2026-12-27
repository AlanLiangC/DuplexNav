"""Lock the configurations before starting the six-episode sensitivity study."""

import argparse
import subprocess
import sys

from contracts.messages import RunSpec
from evaluation.runner import create_run

PANEL = (1, 235, 288, 341, 365, 370)
CONDITIONS = (
    (0.55, "hybrid"),
    (0.55, "event"),
    (0.55, "periodic"),
    (0.55, "off"),
    (0.25, "hybrid"),
    (0.90, "hybrid"),
)


def launch(tag, gpus):
    runs = []
    for arc, observer in CONDITIONS:
        spec = RunSpec(
            mode="home10_eval",
            episode_ids=list(PANEL),
            policy_profile="duplex",
            arc_limit_m=arc,
            observer=observer,
            seed=42,
        )
        runs.append(create_run(spec, run_id=f"sensitivity-{observer}-{round(arc * 100):03}-{tag}"))
    for root in runs:
        print(root, flush=True)
        code = subprocess.call(
            [sys.executable, "-u", "-m", "evaluation.runner", "resume", str(root), "--gpus", gpus]
        )
        if code:
            print(f"review {root} before resuming, exit {code}", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--gpus", default="0,1")
    p.add_argument("--tag", default="s42")
    args = p.parse_args()
    launch(args.tag, args.gpus)
