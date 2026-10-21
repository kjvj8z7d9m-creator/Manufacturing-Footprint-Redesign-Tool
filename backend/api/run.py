"""Starts the dashboard API (and the built dashboard, if `frontend/dist` exists).

Usage (from the repo root):
    python -m backend.api.run                 # http://127.0.0.1:8000
    python -m backend.api.run --port 8001
"""
from __future__ import annotations

import argparse

import uvicorn

from .app import create_app


def main(argv=None):
    ap = argparse.ArgumentParser(description="Footprint dashboard API")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)
    print(f"Dashboard: http://{args.host}:{args.port}   (API docs: http://{args.host}:{args.port}/docs)")
    uvicorn.run(create_app(), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
