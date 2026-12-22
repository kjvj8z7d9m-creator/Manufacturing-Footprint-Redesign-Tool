"""Starts the dashboard: API + built dashboard (frontend/dist, shipped in the repo — no Node.js needed).

Usage (from the repo root, with the virtual environment activated):
    python -m backend.api.run                 # opens http://127.0.0.1:8000 in the browser
    python -m backend.api.run --port 8001     # if port 8000 is already used
    python -m backend.api.run --no-browser
Stop it with Ctrl+C in the terminal.
"""
from __future__ import annotations

import argparse
import socket
import threading
import webbrowser

import uvicorn

from backend.paths import ENV_VAR, configured_data_dir, sub

from .app import ROOT, create_app


def _port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex((host, port)) != 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Footprint dashboard")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)
    if not _port_free(args.host, args.port):
        raise SystemExit(f"Port {args.port} is already used (another dashboard still running?). "
                         f"Stop it, or run: python -m backend.api.run --port {args.port + 1}")
    url = f"http://{args.host}:{args.port}"
    if not (ROOT / "frontend" / "dist" / "index.html").exists():
        print("WARNING: frontend/dist not found — sync the repo (or build: cd frontend && npm install && npm run build)")
    data, origin = configured_data_dir()
    print(f"Data folder: {data}" + ("" if origin == "default" else f"  (from {ENV_VAR if origin == 'env' else 'config/project.yaml'})"))
    if not (sub(data, "consolidated") / "consolidated.xlsx").exists():
        print("WARNING: no consolidated data yet — run the pipeline first (see README)")
    print(f"Dashboard: {url}   (API docs: {url}/docs)   — keep this terminal open, Ctrl+C to stop")
    if not args.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    # stop quickly on Ctrl+C even if the browser keeps a connection open (polling of a running job)
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="warning", timeout_graceful_shutdown=2)


if __name__ == "__main__":
    main()
