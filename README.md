# Manufacturing Footprint Redesign Tool

Outil d'optimisation d'empreinte industrielle (bottling de spiritueux) : ingestion → qualité des données → contraintes → optimisation (Pyomo + HiGHS) → dashboard React.

Version d'entraînement — **données 100 % fictives** (groupe inventé « Maison Arventis Spirits »).

- Spec : [`docs/specs/00_cadrage.md`](docs/specs/00_cadrage.md)
- Règles pour l'IA qui code : [`CLAUDE.md`](CLAUDE.md)

## Avancement
- [x] P0 — Cadrage
- [x] P1 — Données fictives + ingestion
- [x] P2 — Qualité des données
- [ ] P3 — Contraintes, hypothèses, coûts
- [ ] P4 — Optimisation
- [ ] P5 — API + dashboard
- [ ] P6 — Chatbot

## Installation (une seule fois)
Dans le terminal de VS Code, à la racine du projet :
```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows : .venv\Scripts\activate
pip install -r requirements.txt
```

## Lancer
```bash
python -m demo_data_generator.messy   # (re)génère les fichiers client fictifs dans data/raw et data/templates
python -m backend.ingestion.run       # produit data/consolidated/consolidated.xlsx
python -m backend.quality.run         # ajoute les onglets QA_synthese / QA_anomalies + qa_report.json
pytest                                # vérifie que tout fonctionne
```
Pour une visite guidée : ouvrir `notebooks/01_ingestion.ipynb` puis `notebooks/02_qualite.ipynb` dans VS Code.

## Organisation
| Dossier | Contenu |
|---|---|
| `config/` | Tout ce qui change d'un client à l'autre : `mapping.yaml` (quel fichier → quelle table), `assumptions.yaml`, `aliases.yaml`, vocabulaire et référentiel pays |
| `backend/model/schemas.py` | Le contrat de données : les tables de l'Excel consolidé |
| `backend/ingestion/` | Lecture, normalisation, fusion des sources, traçabilité |
| `backend/quality/` | Contrôles qualité (seuils et sévérités dans `config/quality.yaml`) |
| `demo_data_generator/` | Génération des données fictives (« vérité » puis version « salie ») |
| `data/raw`, `data/templates` | Ce que le client envoie |
| `data/consolidated` | L'Excel consolidé |
| `data/truth` | La vérité, réservée aux tests |
| `notebooks/` | Démonstrations pas à pas (le code reste dans `backend/`) |
| `tests/` | Tests automatiques |
