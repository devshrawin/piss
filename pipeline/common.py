"""Paths, config, time, and atomic file helpers."""
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PKT = timezone(timedelta(hours=5))  # Asia/Karachi has no daylight saving time


@lru_cache
def config():
    return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def pkt_date(s):
    return parse_iso(s).astimezone(PKT).date()


def digest(text, n):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:n]


def norm_title(title):
    return " ".join(re.findall(r"[a-z0-9]+", title.lower()))


def canonical_publisher(name):
    name = " ".join((name or "").split()).strip("|-: ")
    alias = config()["publisher_aliases"].get(name.lower())
    return alias or _known_names().get(name.replace(" ", "").lower(), name)


@lru_cache
def _known_names():
    """One spelling per outlet: "samaa tv", "Samaa TV" and "24NewsHD" match the configured names."""
    names = [*config()["publisher_aliases"].values(), *config()["tier1"], *config()["domestic_publishers"]]
    return {n.replace(" ", "").lower(): n for n in names}


def write_atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def read_jsonl(path):
    path = Path(path)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def read_json(path, default):
    path = Path(path)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_jsonl(path, rows):
    write_atomic(path, "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows))
