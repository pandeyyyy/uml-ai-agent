"""Manually train an open-weights architecture model from exported ART JSONL.

This script is never imported or launched by the application. Example:
    python scripts/train_art.py backend/trajectories.jsonl --base-model Qwen/Qwen2.5-7B-Instruct
"""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def load_trajectories(path):
    rows = []
    with open(path, encoding="utf-8") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                messages = row["messages_and_choices"]
                if ([message.get("role") for message in messages] != ["system", "user", "assistant"]
                        or not isinstance(row.get("reward"), (int, float))):
                    raise ValueError("expected system, user, assistant messages and numeric reward")
                rows.append(row)
            except (KeyError, TypeError, json.JSONDecodeError, ValueError) as exc:
                raise ValueError(f"Invalid trajectory on line {line_number}: {exc}") from exc
    return rows


def deduplicate_and_remove_conflicts(rows):
    grouped = {}
    for row in rows:
        key = _canonical(row["messages_and_choices"])
        grouped.setdefault(key, []).append(row)
    kept, conflicts = [], 0
    for duplicates in grouped.values():
        rewards = {round(float(row["reward"]), 6) for row in duplicates}
        if len(rewards) != 1:
            conflicts += len(duplicates)
            continue
        kept.append(duplicates[0])
    return kept, conflicts


def split_holdout(rows, fraction=0.2):
    if not 0 < fraction < 1:
        raise ValueError("holdout fraction must be between 0 and 1")
    prompt_hashes = sorted({
        hashlib.sha256(_canonical(row["messages_and_choices"][:2]).encode("utf-8")).hexdigest()
        for row in rows
    })
    if len(prompt_hashes) < 2:
        raise ValueError("At least two distinct prompts are required for a held-out set.")
    count = min(len(prompt_hashes) - 1, max(1, round(len(prompt_hashes) * fraction)))
    heldout_hashes = set(prompt_hashes[:count])
    train, heldout = [], []
    for row in rows:
        prompt_hash = hashlib.sha256(
            _canonical(row["messages_and_choices"][:2]).encode("utf-8")
        ).hexdigest()
        (heldout if prompt_hash in heldout_hashes else train).append(row)
    return train, heldout


def write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as output:
        for row in rows:
            output.write(_canonical(row) + "\n")


def _groups(art, rows):
    grouped = {}
    for row in rows:
        prompt = _canonical(row["messages_and_choices"][:2])
        trajectory = art.Trajectory(
            messages_and_choices=row["messages_and_choices"],
            reward=float(row["reward"]),
            metadata=row.get("metadata", {}),
        )
        grouped.setdefault(prompt, []).append(trajectory)
    return [art.TrajectoryGroup(trajectories) for trajectories in grouped.values()]


async def train(args, train_rows):
    try:
        import art
        from art.local import LocalBackend
    except ImportError as exc:
        raise RuntimeError(
            "Training requires the optional package: pip install "
            "'openpipe-art[backend,langgraph]>=0.5.9'"
        ) from exc
    base_model = args.base_model
    # ART optimizes open-weights policies; Gemini is a hosted API, not an ART-trainable policy.
    if "gemini" in base_model.lower():
        raise ValueError("Gemini is not trainable by ART; --base-model must name open weights.")
    groups = _groups(art, train_rows)
    trainable_groups = [group for group in groups if len(group) >= 2]
    excluded = len(groups) - len(trainable_groups)
    if not trainable_groups:
        raise ValueError(
            "ART's GRPO trainer needs at least two distinct completions for one training prompt. "
            "Collect more non-conflicting feedback trajectories and retry."
        )
    if excluded:
        print(f"excluded {excluded} single-trajectory prompts; ART requires grouped comparisons")
    backend = LocalBackend(path=str(args.art_dir))
    model = art.TrainableModel(
        project=args.project,
        name=args.run_name,
        run_name=args.run_name,
        base_model=base_model,
    )
    await model.register(backend)
    for step in range(args.steps):
        result = await backend.train(model, trainable_groups, learning_rate=args.learning_rate)
        if hasattr(model, "log"):
            await model.log(trainable_groups, metrics=result.metrics, step=result.step, split="train")
        print(f"training step {step + 1}/{args.steps}: ART step={result.step}")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="JSONL generated by backend/export_art.py")
    parser.add_argument("--base-model", default=os.environ.get(
        "ART_MODEL_NAME", "Qwen/Qwen2.5-7B-Instruct"))
    parser.add_argument("--project", default="uml-chat")
    parser.add_argument("--run-name", default="uml-architecture")
    parser.add_argument("--art-dir", type=Path, default=Path(".art"))
    parser.add_argument("--steps", type=int, default=1)
    parser.add_argument("--learning-rate", type=float, default=1e-5)
    parser.add_argument("--holdout-fraction", type=float, default=0.2)
    parser.add_argument("--holdout-output", type=Path)
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.steps < 1 or args.learning_rate <= 0:
        raise ValueError("--steps must be positive and --learning-rate must be positive.")
    rows = load_trajectories(args.input)
    deduplicated, conflicts = deduplicate_and_remove_conflicts(rows)
    if not deduplicated:
        raise ValueError("No non-conflicting trajectories remain for training.")
    train_rows, heldout_rows = split_holdout(deduplicated, args.holdout_fraction)
    holdout_path = args.holdout_output or args.input.with_suffix(args.input.suffix + ".heldout.jsonl")
    write_jsonl(holdout_path, heldout_rows)
    print(f"loaded={len(rows)} deduplicated={len(deduplicated)} conflicting={conflicts} "
          f"train={len(train_rows)} heldout={len(heldout_rows)}")
    print(f"held-out trajectories written to {holdout_path}")
    asyncio.run(train(args, train_rows))


if __name__ == "__main__":
    main()
