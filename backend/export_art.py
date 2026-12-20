"""Feedback -> trajectories for the IR-generator policy (the model that is actually trained).
Usage: python export_art.py > trajectories.jsonl   (verify field names against your ART version)"""
import json
import db
from ir import ir_system

def build():
    for f in db.feedback_all():
        if not f.get("ir_version"):
            continue                       # legacy rows without IR link cannot be replayed
        row = db.ir_get(f["user_id"], f["ir_version"])
        if not row:
            continue
        yield {"messages_and_choices": [
                  {"role": "system", "content": ir_system(row["types"])},
                  {"role": "user", "content": row["gen_user"]},
                  {"role": "assistant", "content": json.dumps(row["ir"])}],
               "reward": float(f["reward"]) - 0.25 * (f["syntax_repairs"] or 0),
               "metadata": {"user_id": f["user_id"], "diagram_type": f["diagram_type"], "comment": f["comment"],
                            "model": f["model"], "ir_version": f["ir_version"],
                            "had_human_edit": bool(f["corrected_output"])}}

if __name__ == "__main__":
    db.init()
    for t in build():
        print(json.dumps(t))
