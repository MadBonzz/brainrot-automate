"""Blender entry point for filming the valid setups after an individually rejected take."""

import json
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "film"))
sys.path.insert(1, str(root))
from film import ensemble_render
from film.planning import save

if __name__ == "__main__":
    path = Path(sys.argv[-1])
    data = json.loads(path.read_text(encoding="utf8"))
    for index, shot in enumerate(data["shots"], 1):
        receipt = path.parent / f"setup-{index:03}.json"
        if Path(shot["clip"]).is_file() or receipt.is_file():
            continue
        try:
            ensemble_render.run(dict(data, shots=[shot]))
        except (ValueError, KeyError, RuntimeError) as error:
            save(receipt, {"beat": index, "reason": str(error)})
            print("Requires new take", index, str(error), flush=True)
