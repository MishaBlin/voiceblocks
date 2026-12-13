"""Resolve the model selected in the mounted runtime configuration."""
import os
import re
from pathlib import Path


def resolve_model(config, root=None):
    name = config.get("model", "ru-small")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name):
        raise ValueError('config.json: "model" must be a folder name, e.g. ru-small or ru-large')
    models = Path(root) if root is not None else Path(os.environ.get("MODEL_ROOT", Path(__file__).resolve().parent.parent / "models"))
    path = models / name
    missing = [part for part in ("am/final.mdl", "conf/model.conf") if not (path / part).is_file()]
    if missing:
        raise ValueError(f'Model "{name}" is missing or incomplete in {path}; missing: {", ".join(missing)}. Check config.json and the models mount.')
    return path
