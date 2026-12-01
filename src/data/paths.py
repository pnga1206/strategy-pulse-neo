"""Canonical repository-relative paths for the CLI and dashboard."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESEARCH_DB = ROOT / "strategy_pulse.sqlite3"
UNIVERSE_PATH = Path(__file__).with_name("vn100_20261116.json")
DASHBOARD_PATH = ROOT / "src" / "app" / "app.py"
