# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
pytest config — applies to every test under tests/.

Sets enough environment to let `app.core.config` initialize without a real
DB / real secrets. Unit tests under tests/unit/ never touch the DB, so the
DB-related env vars just need to be present, not valid.
"""
import os
import sys
from pathlib import Path

# Ensure the project root is importable
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Minimal env for app.core.config to boot without a real prod config.
# Tests that need real config must set their own env / mock as needed.
os.environ.setdefault("SESSION_SECRET_KEY", "x" * 32 + "_test_only")
os.environ.setdefault("DB_ENCRYPTION_KEY",  "y" * 32 + "_test_only")
os.environ.setdefault("DB_ENCRYPTION_SALT", "salt_for_tests")
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("PLATFORM_DB_HOST", "localhost")
