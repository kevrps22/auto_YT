"""L'argent gagne, d'apres le compte Content Rewards. Reste sur le Pi : jamais sur GitHub.

Leurs montants sont ceux de leur page « Revenus », apres frais. Ils ne donnent pas le
gain par semaine : on garde donc le total de chaque jour, et on compare.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import date, timedelta
from pathlib import Path

import contentrewards as CR
import etat as E

_seul = threading.Lock()
VIDE = {"quand": 0, "jours": {}, "etat": None, "erreur": None}


def _fichier() -> Path:
    return E.DOSSIER / "gains.json"


def lire() -> dict:
    try:
        return {**VIDE, **json.loads(_fichier().read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        return dict(VIDE)


def calculer(versements: list[dict], envois: list[dict], solde: dict, noms: dict, jours: dict, auj: date) -> dict:
    """Tout est en cents."""
    comptes = [v for v in versements if v["status"] in ("paid", "pending")]
    total = sum(v["amount"]["value"] for v in comptes)

    def depuis(n: int) -> int:
        limite = str(auj - timedelta(days=n))
        avant = [j for j in jours if j <= limite]
        # pas encore de releve aussi ancien : ce qui a ete cree avant cette date
        base = jours[max(avant)] if avant else sum(v["amount"]["value"] for v in comptes if v["created_at"][:10] < limite)
        return max(0, total - base)
    par_envoi: dict = {}
    for v in comptes:
        par_envoi[v.get("submission")] = par_envoi.get(v.get("submission"), 0) + v["amount"]["value"]
    return {"total": total, "semaine": depuis(7), "mois": depuis(30),
            "verse": sum(v["amount"]["value"] for v in comptes if v["status"] == "paid"),
            "a_venir": sum(v["amount"]["value"] for v in comptes if v["status"] == "pending"),
            "retirable": solde["available"]["value"],
            "acceptes": sum(e["status"] == "approved" for e in envois), "attente": sum(e["status"] == "pending" for e in envois),
            "refuses": sum(e["status"] == "rejected" for e in envois),
            "posts": [{"url": e["post"].get("url"), "plateforme": e["post"].get("platform"), "vues": e["post"].get("views") or 0,
                       "etat": e["status"], "date": e["created_at"], "campagne": noms.get(e["campaign"]),
                       "gain": par_envoi.get(e["id"], 0)} for e in envois[:30]]}


def utile() -> bool:
    """Pas plus d'une fois par heure, et sans renouveler l'acces expres, sauf apres 20 h sans chiffres."""
    age = time.time() - lire()["quand"]
    return CR.connecte() and (age > 20 * 3600 or (age > 3600 and CR.frais()))


def relever() -> None:
    """Interroge leur site. Une panne garde les derniers chiffres."""
    with _seul:
        d = lire()
        try:
            s, but = CR.Session(), "Show my own earnings in my private dashboard"
            versements, envois = s._tout("list_my_payouts", but), s._tout("list_my_submissions", but)
            solde, noms = s.outil("get_my_balance", but), {c["id"]: c["name"] for c in s.campagnes()}
            auj = date.today()
            d["etat"] = calculer(versements, envois, solde, noms, d["jours"], auj)
            d["jours"] = {**{j: v for j, v in d["jours"].items() if j >= str(auj - timedelta(days=400))}, str(auj): d["etat"]["total"]}
            d["erreur"], d["quand"] = None, time.time()
        except CR.Deconnecte:
            d["erreur"] = "Content Rewards n'est plus connecté sur le Pi."
        except CR.Refus as e:
            d["erreur"] = "Le Pi n'a pas le droit de lire tes gains : refais sa connexion à Content Rewards." \
                if e.code in ("insufficient_scope", "permission_denied") else f"Content Rewards : {e}"
        except Exception as e:                  # noqa: BLE001 (reseau, format change : l'appli continue)
            d["erreur"] = f"Gains illisibles pour l'instant ({type(e).__name__})."
        E.DOSSIER.mkdir(parents=True, exist_ok=True)
        E.ecrire(_fichier(), d)
