"""La fiche d'une campagne : tout ce qui change d'une campagne a l'autre.

Le code ne connait aucune campagne en particulier. Les fiches des campagnes rejointes
s'ecrivent seules (decouverte.py) ; celles de campagnes/fiches/, faites a la main, priment.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

FICHES = Path(__file__).resolve().parent / "fiches"
AUTO = FICHES.parent.parent / "media" / "fiches_auto"
OBLIGATOIRES = ("id", "nom", "url", "langue", "sources_autorisees", "consignes", "duree",
                "divulgation", "plateformes", "budget_min_restant")
PLATEFORMES = {"youtube", "instagram", "facebook", "tiktok", "x"}


class FicheInvalide(ValueError):
    pass


def verifier(f: dict) -> dict:
    """Une fiche incomplete doit s'arreter ici, pas au moment de publier."""
    manque = [k for k in OBLIGATOIRES if k not in f]
    if manque:
        raise FicheInvalide(f"il manque : {', '.join(manque)}")
    if not re.fullmatch(r"[a-z0-9-]+", f["id"]):
        raise FicheInvalide("« id » : minuscules, chiffres et tirets seulement")
    inconnues = set(f["plateformes"]) - PLATEFORMES
    if inconnues or not f["plateformes"]:
        raise FicheInvalide(f"plateformes inconnues ou absentes : {', '.join(inconnues) or 'aucune'}")
    mini, maxi = f["duree"]
    if not 5 <= mini < maxi <= 180:
        raise FicheInvalide("« duree » : [minimum, maximum] en secondes, entre 5 et 180")
    # contenu paye : la mention est obligatoire a l'image ET dans la legende
    if not f["divulgation"].get("ecran") or not f["divulgation"].get("legende"):
        raise FicheInvalide("« divulgation » : il faut la mention a l'ecran et dans la legende")
    return f


def regles(nom: str) -> str:
    """Les regles copiees depuis la page de la campagne et collees dans l'appli : l'acces
    officiel ne donne que le resume, ni les regles detaillees ni les liens des videos."""
    p = AUTO / f"{nom}.txt"
    return p.read_text(encoding="utf-8") if re.fullmatch(r"[a-z0-9-]+", nom) and p.exists() else ""


def noms() -> list[str]:
    return sorted({p.stem for d in (FICHES, AUTO) for p in d.glob("*.json")})


def charger(nom: str) -> dict:
    chemin = next((p for p in (FICHES / f"{nom}.json", AUTO / f"{nom}.json") if p.exists()), None)
    if not re.fullmatch(r"[a-z0-9-]+", nom) or not chemin:
        dispo = ", ".join(noms())
        raise FicheInvalide(f"campagne inconnue : {nom} (disponibles : {dispo})")
    return verifier(json.loads(chemin.read_text(encoding="utf-8")))


def source_autorisee(f: dict, lien: str) -> bool:
    """Seules les videos fournies par la campagne sont permises."""
    u = urlparse(lien)
    hote = (u.hostname or "").lower()
    return u.scheme == "https" and any(
        hote == d or hote.endswith("." + d) for d in f["sources_autorisees"])


def legende(f: dict, plateforme: str, titre: str) -> str:
    """Ecrite par le code et non par l'IA : une mention oubliee fait refuser le clip."""
    p = f["plateformes"][plateforme]
    return "\n".join(l for l in (
        f"{f['divulgation']['legende']} {titre}".strip(),
        f.get("appel", ""),
        " ".join(p.get("mentions", [])),
        " ".join(p.get("hashtags", f.get("hashtags", []))),
    ) if l)


def lire_etat(page: str) -> dict:
    m = re.search(r"(?:Platforms: ([\w, ]+)\. )?\$([\d,.]+) of \$([\d,.]+) budget left\. Status: ([A-Za-z ]+)", page)
    if not m:
        return {"connu": False}
    nombre = lambda t: float(t.strip(".").replace(",", ""))
    # une plateforme dont la part de budget est vide disparait de leur liste
    ouvertes = {"plateformes": [p.strip().lower() for p in m[1].split(",")]} if m[1] else {}
    return {"connu": True, "reste": nombre(m[2]), "total": nombre(m[3]),
            "ouverte": m[4].strip().lower().startswith("accepting"), **ouvertes}


def raison_d_arret(f: dict, etat: dict) -> str | None:
    """Pourquoi ne pas travailler pour cette campagne maintenant, ou None.
    On s'arrete AVANT la fin du budget : passe ce point, les vues des clips deja
    acceptes risquent de ne jamais etre payees. Etat illisible = on s'arrete aussi."""
    if not f.get("active", True):
        return f.get("note") or "fiche desactivee"
    if f.get("fermee"):
        return "campagne terminee, en pause, ou quittee"
    if not etat.get("connu"):
        return "etat de la campagne illisible sur sa page"
    if not etat["ouverte"]:
        return "la campagne n'accepte plus de clips"
    if etat["reste"] < f["budget_min_restant"]:
        return f"budget presque epuise : {etat['reste']:.0f} $ restants, limite {f['budget_min_restant']} $"
    if "plateformes" in etat and not set(etat["plateformes"]) & set(f["plateformes"]):
        return "plus de budget pour tes plateformes"
    return None


def etat_en_ligne(f: dict, pause: float = 5) -> dict:
    """Leur site coupe parfois la connexion : trois essais avant d'abandonner."""
    for essai in range(3):
        if essai:
            time.sleep(pause)
        try:
            r = requests.get(f["url"], timeout=30)
        except requests.RequestException:
            continue
        etat = lire_etat(r.text) if r.ok else {"connu": False}
        if etat["connu"]:
            return etat
    return {"connu": False}
