from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from .paths import data_root

DEFAULT_SITE = "Sigma"


@dataclass(frozen=True)
class SiteIdentity:
    base_url: str
    name: str = DEFAULT_SITE
    maker: str = ""
    x_profile: str = ""
    picks_label: str = "User picks"
    operator: str = ""
    analytics: bool = False


def load(path: Path | None = None, base_url: str | None = None) -> SiteIdentity:
    """The site identity in site.json. The public origin comes from `base_url`, SIGMA_BASE_URL or the file, and must be set."""
    config_path = Path(path) if path else Path(os.environ.get("SIGMA_SITE_CONFIG") or data_root() / "site.json")
    try:
        values = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        values = {}
    if not isinstance(values, dict) or set(values) - {"site_name", "base_url", "maker", "x_profile", "picks_label", "operator", "analytics"}:
        raise ValueError(f"invalid site identity config: {config_path}")
    base_url = str(base_url or os.environ.get("SIGMA_BASE_URL") or values.get("base_url") or "").rstrip("/")
    if not base_url:
        raise ValueError(f"no site base_url: set base_url in {config_path} or SIGMA_BASE_URL")
    if not base_url.startswith(("https://", "http://localhost")):
        raise ValueError("site base_url must use HTTPS or localhost")
    x_profile = str(values.get("x_profile") or "")
    if x_profile and not x_profile.startswith("https://"):
        raise ValueError("site x_profile must use HTTPS")
    return SiteIdentity(
        name=str(values.get("site_name") or DEFAULT_SITE), base_url=base_url,
        maker=str(values.get("maker") or ""), x_profile=x_profile,
        picks_label=str(values.get("picks_label") or "User picks"),
        operator=str(values.get("operator") or ""), analytics=values.get("analytics") is True,
    )


if __name__ == "__main__":
    print(load().base_url)
