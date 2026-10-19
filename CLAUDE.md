# CLAUDE.md — règles du projet footprint-optimizer

Ce fichier s'adresse à l'IA qui code (Claude Code, GitHub Copilot). Lis-le avant toute modification.

## Contexte
Outil de redesign d'empreinte industrielle (bottling de spiritueux). Il enchaîne :
ingestion → contrôle qualité → contraintes et hypothèses → optimisation (Pyomo + HiGHS) → dashboard (FastAPI + React).
La spec de référence est `docs/specs/00_cadrage.md`. En cas de doute, c'est elle qui fait foi.

## Règles non négociables
1. **Données fictives uniquement.** Ne jamais ajouter de nom de client, de marque réelle ni de site réel.
2. **Contrats entre modules.** Chaque module lit et écrit les schémas définis dans `backend/model/schemas.py`. On ne change pas un schéma sans mettre à jour la spec et les tests.
3. **Traçabilité.** Toute valeur de l'Excel consolidé porte `source` et `comment`. Aucune imputation silencieuse.
4. **Contraintes.** Le solveur ne lit que les contraintes `status: validated` de `config/constraints.yaml`. Le chatbot ne peut que *proposer* (`status: proposed`).
5. **Configuration > code.** Les mappings, hypothèses et paramètres vivent dans `config/`, jamais en dur dans le code.
6. **Chatbot optionnel.** L'outil doit fonctionner sans clé API LLM (variable `LLM_ENABLED=false`).
7. **Tests.** Chaque phase ajoute ses tests dans `tests/`. `pytest` doit passer avant tout commit.

## Stack
- Python 3.11+ : pandas, pydantic, pandera, pyomo, highspy, fastapi, openpyxl.
- Frontend : React + Vite + TypeScript, avec carte (deck.gl ou react-leaflet).
- Solveur : HiGHS (open source).

## Conventions
- Identifiants : `BTL_xxx` (bottling), `DST_xxx` (distillerie), `DC_xxx`, `PRD_xxx`, `MKT_<ISO>`.
- Unités : bouteilles, litres, euros, km. Les conversions se font **uniquement** dans `backend/ingestion/`.
- Commentaires et docstrings en français ; noms de code en anglais.
