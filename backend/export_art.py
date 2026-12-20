"""Export feedback-scored generation runs as ART-compatible JSONL trajectories.

From backend/: python export_art.py > trajectories.jsonl
"""
import json

import db
from art_integration import calculate_reward, trajectory_record
from ir import ir_system


def _legacy_rows():
    current = {(row["user_id"], row["ir_version"]) for row in db.art_trajectory_all()}
    grouped = {}
    for feedback in db.feedback_all():
        version = feedback.get("ir_version")
        key = (feedback["user_id"], version)
        if version is None or key in current:
            continue
        grouped.setdefault(key, []).append(feedback)

    for (user_id, version), feedbacks in grouped.items():
        row = db.ir_get(user_id, version)
        if not row:
            continue
        ratings = [float(item["reward"]) for item in feedbacks]
        repairs = sum(int(item["syntax_repairs"] or 0) for item in feedbacks)
        reward, breakdown = calculate_reward(
            sum(ratings) / len(ratings), repairs, True, False, None,
        )
        metadata = {
            "user": user_id,
            "user_id": user_id,
            "diagram_type": row["types"],
            "version": version,
            "ir_version": version,
            "model": row.get("model") or next(
                (item.get("model") for item in feedbacks if item.get("model")),
                "unknown",
            ),
            "had_human_edit": any(item.get("corrected_output") is not None for item in feedbacks),
            "feedback_count": len(feedbacks),
            "rubric_score": row.get("rubric_score"),
            "quality": row.get("quality"),
            "reward_breakdown": {**breakdown, "feedback_count": len(feedbacks),
                                 "syntax_repairs_total": repairs},
            "feedback": [
                {"diagram_type": item["diagram_type"], "rating": item["reward"],
                 "comment": item.get("comment") or ""} for item in feedbacks
            ],
            "legacy": True,
        }
        yield {
            "user_id": user_id,
            "ir_version": version,
            "system_message": ir_system(row["types"]),
            "user_message": row["gen_user"],
            "assistant_message": json.dumps(row["ir"], ensure_ascii=False),
            "reward": reward,
            "metadata": metadata,
            "reward_breakdown": metadata["reward_breakdown"],
        }


def build(rows=None):
    """Yield one ART trajectory for each generation run with user feedback."""
    if rows is None:
        rows = list(db.art_trajectory_all()) + list(_legacy_rows())
    for row in rows:
        metadata = dict(row["metadata"])
        metadata["user"] = metadata.get("user_id", row["user_id"])
        metadata["version"] = metadata.get("ir_version", row["ir_version"])
        metadata.setdefault("rubric_score", row.get("rubric_score"))
        metadata.setdefault("quality", row.get("quality"))
        metadata["reward_breakdown"] = row["reward_breakdown"]
        yield trajectory_record(
            row["system_message"], row["user_message"], row["assistant_message"],
            row["reward"], metadata,
        )


if __name__ == "__main__":
    db.init()
    for trajectory in build():
        print(json.dumps(trajectory, ensure_ascii=False))
