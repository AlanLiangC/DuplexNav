#!/usr/bin/env bash
# Matched, unmodified lab controls and scripted trials use the identical profile.
set -eu
cd "$(dirname "$0")/.."
group="${1:-text}"
gpu="${2:-0}"
tag="${3:-s42}"
case "$group" in
    text|control) ;;
    question)
        exec bash scripts/bench.sh run --mode duplex_lab --profile duplex --episodes 341 \
            --script configs/origin-question.json --gpus "$gpu" --name "lab-question-341-$tag";;
    all)
        for stage in control question text; do
            bash scripts/interventions.sh "$stage" "$gpu" "$tag"
        done
        exit 0;;
    *) echo "usage: $0 all|text|control|question GPU [TAG]" >&2; exit 2;;
esac
for n in 288 235 341 365 370; do
    opts=()
    if [[ "$group" = text ]]; then opts+=(--script "configs/interventions/$n.json"); fi
    bash scripts/bench.sh run --mode duplex_lab --profile duplex --episodes "$n" \
         --gpus "$gpu" --name "lab-${group}-$n-$tag" "${opts[@]}"
done
