"""
Configurable tenant behavior policy loader.
Loads markdown policy files from backend/prompts/ so each tenant (e.g., XylusThemes)
can have its own behavior instructions without affecting other tenants.
"""
import logging
import os
from functools import lru_cache
from typing import Optional

logger = logging.getLogger(__name__)

PROMPTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "prompts"))

# Map normalized website name / domain keywords to policy filenames
TENANT_POLICY_MAP = {
    "xylusthemes": "xylus_assistant_policy.md",
    "xylus": "xylus_assistant_policy.md",
}


@lru_cache(maxsize=16)
def _read_policy_file(filepath: str) -> str:
    if not os.path.isfile(filepath):
        return ""
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception as e:
        logger.warning(f"Failed to read policy file '{filepath}': {e}")
        return ""


def load_tenant_policy(website_name: Optional[str] = None, policy_filename: Optional[str] = None) -> str:
    """
    Load the behavior policy markdown for a given tenant.
    Returns empty string if no policy file is configured for that tenant.
    """
    if policy_filename:
        safe_name = os.path.basename(policy_filename)
        return _read_policy_file(os.path.join(PROMPTS_DIR, safe_name))

    name_lower = (website_name or "").strip().lower()
    for key, filename in TENANT_POLICY_MAP.items():
        if key in name_lower:
            return _read_policy_file(os.path.join(PROMPTS_DIR, filename))
    return ""
