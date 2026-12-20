NAMES = {"sequence": "Sequence", "class": "Class", "component": "Component",
         "activity": "Activity", "state": "State Machine",
         "usecase": "Use Case", "deployment": "Deployment"}
HINTS = {
    "sequence": "sequenceDiagram. participant aliases, ->> and -->> arrows, optional alt/loop blocks.",
    "class": "classDiagram. Attributes/methods, relations <|--, *--, o--, -->.",
    "component": "flowchart LR. One subgraph per layer/component group; labelled arrows as interfaces.",
    "activity": "flowchart TD. Start/end as ((Start)), decisions {Q?}, actions [Action].",
    "state": "stateDiagram-v2. [*] start/end, 'A --> B : event'.",
    "usecase": "flowchart LR. Actors ((Actor)), use cases ([Use case]), one subgraph as system boundary.",
    "deployment": "flowchart TB. Subgraphs as environments/nodes, nodes as artifacts.",
}

def system_prompt(dtype: str) -> str:
    return (f"You are a senior software architect. Output ONLY valid Mermaid code for a UML "
            f"{NAMES[dtype]} diagram, no markdown fences, no commentary.\nSyntax rules: {HINTS[dtype]}\n"
            "At most ~20 nodes. Short ASCII labels; wrap any label containing spaces or special "
            "characters in double quotes. No HTML, no styling or click directives.")
