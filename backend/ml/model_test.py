"""report artifact availability; model evaluation is explicitly deferred."""

# file flow:
# read installed artifact metadata -> check whether weights exist -> report their recorded
# evaluation status.

import json
from pathlib import Path


def artifact_status(root=None):
    root = Path(root) if root else Path(__file__).resolve().parents[1] / "artifacts"
    metadata = json.loads((root / "model_metadata.json").read_text(encoding="utf-8"))
    return {
        "training_status": metadata["training_status"],
        "artifact_present": (root / "model.joblib").is_file(),
        "evaluation_status": metadata.get("evaluation_status", "not_implemented"),
        "model_version": metadata.get("model_version"),
    }


if __name__ == "__main__":
    print(json.dumps(artifact_status(), indent=2))
