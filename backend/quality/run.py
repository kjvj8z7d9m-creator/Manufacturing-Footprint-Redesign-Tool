"""Point d'entrée du contrôle qualité.

Usage (depuis la racine du repo, après l'ingestion) :
    python -m backend.quality.run
"""
from .report import main

if __name__ == "__main__":
    main()
