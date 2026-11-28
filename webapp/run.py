"""Lancement local :  python webapp/run.py   puis ouvrir http://localhost:5000"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from webapp.app import app  # noqa: E402

if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    print(f"[WEB] IMMOBILE web : http://localhost:{port}")
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
