"""Quality control entry point.

Usage (from the repo root, after ingestion):
    python -m backend.quality.run
"""
from .report import main

if __name__ == "__main__":
    main()
