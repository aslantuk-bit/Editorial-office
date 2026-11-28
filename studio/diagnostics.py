"""Local-only record of a model answer the app could not use."""
import os
from datetime import datetime, timezone
from pathlib import Path

KEEP = 5
PREFIX = "model-output-"


def save_model_output(store, error):
    """Write error.model_output beside the database; never raises."""
    try:
        text = None
        for _ in range(5):  # the daily runner wraps pipeline errors with "from"
            text = getattr(error, "model_output", None)
            error = getattr(error, "__cause__", None)
            if text or error is None:
                break
        if not isinstance(text, str) or not text:
            return
        folder = Path(store.path).parent / "diagnostics"
        folder.mkdir(mode=0o700, exist_ok=True)
        os.chmod(folder, 0o700)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        target = folder / f"{PREFIX}{stamp}.txt"
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(target, 0o600)
        for old in sorted(folder.glob(PREFIX + "*.txt"), reverse=True)[KEEP:]:
            old.unlink(missing_ok=True)
    except Exception:
        pass
