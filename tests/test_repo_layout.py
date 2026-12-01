from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

REQUIRED_FILES = [
    "planning.md",
    "build.md",
    "CLAUDE.md",
    ".gitignore",
    ".env.example",
    "README.md",
    "LICENSE",
    "THIRD_PARTY_NOTICES",
]

REQUIRED_DIRS = ["bot", "backend", "research", "ui", "tests", "docs"]


def test_required_files_exist():
    missing = [name for name in REQUIRED_FILES if not (ROOT / name).is_file()]
    assert not missing, missing


def test_required_directories_exist():
    missing = [name for name in REQUIRED_DIRS if not (ROOT / name).is_dir()]
    assert not missing, missing
