"""L'etat des clips de campagne, partage par la creation et l'appli.

a_valider -> accepte -> soumis        (ou refuse)
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import fiche as F

DOSSIER = Path(__file__).resolve().parent.parent / "media" / "campagnes"
SUITES = {"a_valider": ("accepte", "refuse"), "accepte": ("soumis",)}
_verrou = threading.RLock()


def ecrire(chemin: Path, donnees: dict) -> None:
    """Ecriture atomique : une coupure de courant ne laisse pas un fichier tronque."""
    tmp = chemin.with_suffix(".tmp")
    tmp.write_text(json.dumps(donnees, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, chemin)


def index() -> list[tuple[Path, dict]]:
    out = []
    for p in sorted(DOSSIER.glob("*/*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(d, dict) and "clips" in d and "campagne" in d:
            out.append((p, d))
    return out


def trouver(jeton: str) -> tuple[Path, dict, dict] | None:
    for p, d in index():
        for c in d["clips"]:
            if c.get("jeton") == jeton:
                return p, d, c
    return None


def changer(jeton: str, etat: str) -> dict | None:
    """Le clip mis a jour, ou None si ce passage n'est pas (ou plus) possible."""
    with _verrou:
        t = trouver(jeton)
        if not t or etat not in SUITES.get(t[2]["etat"], ()):
            return None
        chemin, d, clip = t
        clip.update(etat=etat, maj=time.strftime("%Y-%m-%dT%H:%M"))
        ecrire(chemin, d)
        return clip


def fiche(nom: str) -> dict | None:
    try:
        return F.charger(nom)
    except (F.FicheInvalide, json.JSONDecodeError):
        return None


def fiches() -> list[dict]:
    """Les campagnes actives."""
    toutes = [fiche(p.stem) for p in sorted(F.FICHES.glob("*.json"))]
    return [f for f in toutes if f and f.get("active", True)]
