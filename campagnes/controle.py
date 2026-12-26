"""Publier sans demander : une seconde lecture par Gemini remplace le OK dans l'appli.

Il regarde le clip FINI, tel qu'il sera publie, avec les regles de la campagne. Un clip
qui a un vrai probleme est ecarte. Sans reponse de Gemini, le clip attend : rien ne part
sans avoir ete relu, ni par toi, ni par lui.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import choix as CH
import etat as E

_seul = threading.Lock()


def _reglages() -> Path:
    return E.DOSSIER / "reglages.json"


def automatique() -> bool:
    try:
        return json.loads(_reglages().read_text(encoding="utf-8")).get("auto") is not False
    except (OSError, ValueError, AttributeError):
        return True


def regler(auto: bool) -> None:
    E.DOSSIER.mkdir(parents=True, exist_ok=True)
    E.ecrire(_reglages(), {"auto": bool(auto)})


def _demande(f: dict, c: dict) -> str:
    puces = lambda l: "\n".join(f"- {x}" for x in l) or "- rien de particulier"
    return f"""Voici un clip pret a etre publie pour la campagne « {f['nom']} ». Son titre : « {c['titre']} ».
Tu es le dernier controle avant la publication. Regarde-le en entier.

Textes affiches :
{puces(c.get('textes', []))}
Points signales comme a verifier :
{puces(c.get('a_verifier', []))}
Regles de la campagne :
{puces(f['consignes'])}
Interdits :
{puces(f.get('interdits', []))}

Refuse le clip SEULEMENT si tu constates un vrai probleme : un nom, un score ou un fait affiche ou
dans le titre que l'image ou le son contredit, un nom affiche sur une autre personne, un interdit enfreint,
un texte illisible ou coupe, une image noire ou figee, une langue autre que : {f['langue']}.
Ne te fie jamais a ta memoire pour dire qui joue dans quelle equipe, ni pour un resultat ou une date : tes
connaissances datent et les joueurs changent d'equipe. Seuls l'image et le son de CE clip font foi.
Une simple question de gout, ou un detail que la video ne permet pas de verifier, ne suffit pas.
Reponds UNIQUEMENT par : {{"ok": true ou false, "raison": "si false : le probleme precis, en francais, 150 caracteres maximum"}}"""


def relire(f: dict, chemin: Path, c: dict) -> tuple[bool, str]:
    client, leger = CH._client(300), CH.alleger(chemin)
    try:
        envoi = client.files.upload(file=str(leger))
        try:
            for _ in range(40):
                if envoi.state.name != "PROCESSING":
                    break
                time.sleep(3)
                envoi = client.files.get(name=envoi.name)
            if envoi.state.name != "ACTIVE":
                raise RuntimeError(f"video illisible ({envoi.state.name})")
            r = CH._generer(client, [envoi, _demande(f, c)])
        finally:
            client.files.delete(name=envoi.name)
    finally:
        leger.unlink(missing_ok=True)
    if isinstance(r, list) and len(r) == 1:
        r = r[0]
    if not isinstance(r, dict) or not isinstance(r.get("ok"), bool):
        raise RuntimeError("reponse incomprehensible")
    return r["ok"], " ".join(str(r.get("raison") or "").split())[:200]


def passer(trace=print) -> None:
    """Relit tout ce qui attend un OK, si « publier sans me demander » est actif."""
    if not automatique():
        return
    with _seul:
        for p, d in E.index():
            f = E.fiche(d["campagne"])
            for c in d["clips"]:
                if not f or c["etat"] != "a_valider" or not (p.parent / c["fichier"]).exists():
                    continue
                try:
                    ok, raison = relire(f, p.parent / c["fichier"], c)
                except Exception as e:          # noqa: BLE001 (reseau, quota... : on reessaiera)
                    trace(f"controle remis a plus tard ({type(e).__name__}: {str(e)[:120]})")
                    return
                if not automatique():           # change dans l'appli pendant la relecture
                    return
                E.modifier(c["jeton"], si="a_valider", etat="accepte" if ok else "refuse", motif=raison, relu=True)
                trace(f"controle : {c['titre'][:50]} -> " + ("accepte" if ok else f"ecarte, {raison}"))
