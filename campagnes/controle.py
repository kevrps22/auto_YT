"""Publier sans demander : une seconde lecture par Gemini remplace le OK dans l'appli.

Il regarde le clip FINI, tel qu'il sera publie, avec les regles de la campagne. Un clip
qui a un vrai probleme est ecarte. Sans reponse de Gemini, le clip attend : rien ne part
sans avoir ete relu, ni par toi, ni par lui.
"""
from __future__ import annotations

import difflib
import json
import re
import threading
import time
import unicodedata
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
Reponds UNIQUEMENT par : {{"ok": true ou false, "noms_contestes": [les noms du titre ou des textes que tu
juges faux, recopies], "autre_probleme": true s'il y a aussi un probleme sans rapport avec ces noms, "raison": "si false : le probleme precis, en francais, 150 caracteres maximum"}}"""


# Le titre n'y est pas : sinon il « entendrait » le nom qu'on lui souffle.
NOMS = """Releve les noms de personnes presents dans cette video, sans rien deduire.
N'identifie personne a son visage, a son numero ou a son equipe, et n'utilise pas ta memoire.
Pour chaque nom : "nom" recopie tel quel, et "origine" :
- "voix" : tu l'entends prononce par un commentateur
- "maillot" : tu le lis sur un maillot
- "ecran" : tu le lis dans l'habillage de la chaine de television ou de la salle
- "montage" : tu le lis dans un gros texte ajoute au montage
et "action" : true seulement si le commentateur dit que cette personne fait l'action montree,
ou si c'est le nom lisible sur le maillot de celui qui la fait.
Reponds UNIQUEMENT par la liste JSON de ces objets, vide s'il n'y en a pas."""


def _mots(t: str) -> list[str]:
    t = unicodedata.normalize("NFKD", str(t)).encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z]{4,}", t)


def _noms_confirmes(c: dict, contestes, releve) -> bool:
    """Les noms contestes sont-ils dits ou ecrits dans la video, pour cette action ? Gemini juge les
    equipes sur des souvenirs perimes : fin decembre, il a ecarte Morant, Flemings, Sexton et James a
    tort. Au moindre doute, le refus tient."""
    if not isinstance(contestes, list) or not isinstance(releve, list):
        return False
    affiches = set(_mots(" ".join([c["titre"], *c.get("textes", [])])))
    entendus = {m for x in releve if isinstance(x, dict) and x.get("action") is True
                and x.get("origine") in ("voix", "maillot", "ecran") for m in _mots(x.get("nom", ""))}
    proche = lambda m, ou: bool(difflib.get_close_matches(m, ou, 1, .8))
    familles = [[m for m in _mots(n) if m in affiches][-1:] for n in contestes]
    return all(x and proche(x[0], entendus) for x in familles)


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
            r = r[0] if isinstance(r, list) and len(r) == 1 else r
            if isinstance(r, dict) and r.get("ok") is False and r.get("autre_probleme") is False \
                    and r.get("noms_contestes") and _noms_confirmes(c, r["noms_contestes"], CH._generer(client, [envoi, NOMS])):
                r = {"ok": True}
        finally:
            client.files.delete(name=envoi.name)
    finally:
        leger.unlink(missing_ok=True)
    if not isinstance(r, dict) or not isinstance(r.get("ok"), bool):
        raise RuntimeError("reponse incomprehensible")
    return r["ok"], " ".join(str(r.get("raison") or "").split())[:200]


def _nu(titre: str) -> str:
    return " ".join(re.findall(r"\w+", titre.casefold()))


def _deja(campagne: str, sauf: str) -> set[str]:
    """Deux resumes du meme match donnent parfois la meme action."""
    return {_nu(c["titre"]) for _, d in E.index() if d["campagne"] == campagne for c in d["clips"]
            if c["jeton"] != sauf and c["etat"] in ("accepte", "publication", "soumis", "a_voir")}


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
                if _nu(c["titre"]) in _deja(d["campagne"], c["jeton"]):
                    E.modifier(c["jeton"], si="a_valider", etat="refuse", motif="Un clip au même titre est déjà fait.", relu=True)
                    trace(f"controle : {c['titre'][:50]} -> ecarte, deja fait")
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
