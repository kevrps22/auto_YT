"""Gemini regarde et ecoute la video, puis propose des clips selon la fiche.

Tout ce qu'il renvoie est controle ici : horodatages, ordre, duree, textes.
Les mentions obligatoires, elles, ne passent jamais par lui (voir fiche.legende).
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "clipper"))
import clipper as C  # noqa: E402

PLAN_MIN, PLANS_MAX, TEXTE_MAX = 1.0, 8, 42
ACCROCHE_S = 3.0            # le temps fort doit tomber avant : au-dela, on a deja fait defiler


def consigne(f: dict, titre: str, duree: float, n: int) -> str:
    puces = lambda l: "\n".join(f"- {x}" for x in l) or "- (rien)"
    mini, maxi = f["duree"]
    ordre = ("Les plans d'un clip suivent OBLIGATOIREMENT l'ordre de la video."
             if f.get("ordre_chronologique", True) else "Les plans peuvent etre reordonnes.")
    return f"""Tu es monteur de videos courtes verticales. Regarde ET ecoute cette video
(« {titre} », {duree:.0f} secondes), fournie pour la campagne « {f['nom']} ».

Propose jusqu'a {n} clips, du meilleur au moins bon. Mieux vaut un seul bon clip.

CONSIGNES DE LA CAMPAGNE
{puces(f['consignes'])}

INTERDIT
{puces(f.get('interdits', []))}

REGLES DE MONTAGE
- Un clip = UNE idee claire, racontee par 1 a {PLANS_MAX} plans, {mini} a {maxi} secondes au total.
- Le premier plan contient le moment le plus fort, et commence 2 a {ACCROCHE_S:.0f} secondes avant lui.
  « temps_fort » = l'instant exact ou il se produit (le ballon entre, la phrase choc est dite...).
- Ne coupe jamais une phrase au milieu. {ordre}
- Textes a l'ecran : langue {f['langue']}, {TEXTE_MAX} caracteres maximum, 2 a 4 secondes chacun,
  jamais deux en meme temps. « fort » = true seulement pour le ou les temps forts.
- N'ecris un nom, un chiffre ou un score QUE si tu le vois ou l'entends dans la video.
  Un nom ne s'affiche que pendant que CETTE personne est a l'image, du debut a la fin du
  texte. Si d'autres sont montres, attends le plan ou elle apparait, ou n'ecris pas de nom.
- Textes courts et parles, 3 a 6 mots, comme un ami qui commente. Pas de phrase de journaliste.
- N'ajoute ni publicite, ni hashtag, ni appel a l'action : le programme s'en charge.

Tous les temps sont en secondes depuis le debut de la VIDEO (ex. 262.5), pas du clip.
Reponds UNIQUEMENT par ce JSON :
[{{"titre": "titre accrocheur en {f['langue']}, 70 caracteres maximum",
  "score": 0-100,
  "temps_fort": 265.2,
  "plans": [{{"debut": 262.0, "fin": 270.4}}],
  "textes": [{{"debut": 262.0, "fin": 265.0, "texte": "...", "fort": false}}],
  "a_verifier": ["phrase courte en francais, sans horodatage : un nom, chiffre ou score affiche, et comment tu l'as su"]}}]"""


def controler(f: dict, propositions: list, duree: float) -> tuple[list[dict], list[str]]:
    """(clips gardes, raisons des rejets)."""
    bons, rejets = [], []
    mini, maxi = f["duree"]
    if isinstance(propositions, dict):
        propositions = propositions.get("clips", [propositions])
    for i, c in enumerate(propositions, 1):
        try:
            plans = [(float(p["debut"]), float(p["fin"])) for p in c["plans"]]
            fort = float(c["temps_fort"]) if c.get("temps_fort") is not None else None
            titre = str(c["titre"]).strip()
            textes = [{"debut": float(t["debut"]), "fin": float(t["fin"]),
                       "texte": " ".join(str(t["texte"]).split()), "fort": bool(t.get("fort"))}
                      for t in c.get("textes", [])]
        except (KeyError, TypeError, ValueError) as e:
            rejets.append(f"clip {i} : reponse mal formee ({e})")
            continue
        # Gemini demarre souvent trop tot : on rogne l'attente avant le temps fort
        if fort is not None and plans and plans[0][0] + ACCROCHE_S < fort < plans[0][1]:
            plans[0] = (fort - ACCROCHE_S, plans[0][1])
        total = sum(b - a for a, b in plans)
        if not titre or len(titre) > 90:
            raison = "titre absent ou trop long"
        elif not 1 <= len(plans) <= PLANS_MAX:
            raison = f"{len(plans)} plans"
        elif any(a < 0 or b > duree + 0.05 or b - a < PLAN_MIN for a, b in plans):
            raison = "plan hors de la video ou trop court"
        elif f.get("ordre_chronologique", True) and any(
                plans[k + 1][0] < plans[k][1] for k in range(len(plans) - 1)):
            raison = "plans pas dans l'ordre de la video"
        elif fort is not None and not plans[0][0] <= fort <= plans[0][0] + ACCROCHE_S + 0.01:
            raison = "le temps fort n'est pas au debut"
        elif not mini - 2 <= total <= maxi + 2:
            raison = f"duree {total:.0f} s au lieu de {mini} a {maxi}"
        else:
            raison = None
        if raison:
            rejets.append(f"clip {i} : {raison}")
            continue
        # chaque texte est ramene dans SON plan : il ne deborde jamais sur le suivant
        gardes, fin_prec = [], {}
        for t in sorted(textes, key=lambda t: t["debut"]):
            # le plan qu'il recouvre le plus : un debut rogne le decale sans le supprimer
            commun = [min(t["fin"], b) - max(t["debut"], a) for a, b in plans]
            k = commun.index(max(commun))
            if commun[k] <= 0 or not t["texte"] or len(t["texte"]) > TEXTE_MAX:
                continue
            a = max(t["debut"], plans[k][0], fin_prec.get(k, 0))
            b = min(t["fin"], plans[k][1])
            if b - a >= 0.8:
                fin_prec[k] = b
                gardes.append({**t, "plan": k, "debut": a, "fin": b})
        bons.append({"titre": titre, "score": int(c.get("score") or 0), "plans": plans,
                     "textes": gardes, "duree": round(total, 1),
                     "a_verifier": [str(x) for x in c.get("a_verifier", [])]})
    return sorted(bons, key=lambda c: -c["score"]), rejets


def alleger(video: Path) -> Path:
    """Copie legere pour l'analyse : Gemini n'a pas besoin de 700 Mo en 1080p."""
    dst = video.with_suffix(".analyse.mp4")
    if not dst.exists():
        tmp = dst.with_name(dst.stem + ".tmp.mp4")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-vf",
                        "scale='if(gt(iw,ih),-2,480)':'if(gt(iw,ih),480,-2)',fps=10", "-c:v", "libx264",
                        "-preset", "veryfast", "-crf", "30", "-c:a", "aac", "-b:a", "64k", "-ac", "1",
                        str(tmp)], check=True)
        tmp.replace(dst)
    return dst


def _client(patience: int):
    """`patience` : secondes par modele. Un modele sature peut sinon ne jamais repondre."""
    if not os.getenv("GEMINI_API_KEY"):
        raise RuntimeError("GEMINI_API_KEY absente du .env")
    from google import genai
    from google.genai import types
    return genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=types.HttpOptions(timeout=patience * 1000))


def _generer(client, contenu: list):
    """La reponse JSON du premier modele disponible."""
    for m in C.GEMINI_MODELS:
        try:
            r = client.models.generate_content(model=m, contents=contenu)
            print(f"[choix] modele {m}")
            return C._json(r.text)
        except Exception as e:                      # noqa: BLE001 (l'API leve large)
            if "Timeout" in type(e).__name__ or any(x in str(e) for x in ("RESOURCE_EXHAUSTED", "DEADLINE", "504", "429", "NOT_FOUND", "404",
                                         "UNAVAILABLE", "503", "INTERNAL", "500")):
                print(f"[choix] {m} indispo -> suivant")
                continue
            raise
    raise RuntimeError("Tous les modeles Gemini sont epuises.")


def interroger(texte: str):
    """Une question sans video. Toute panne de Gemini devient une RuntimeError."""
    try:
        return _generer(_client(100), [texte])
    except Exception as e:                          # noqa: BLE001
        raise RuntimeError(f"Gemini : {str(e)[:200]}") from None


def demander(f: dict, video: Path, titre: str, duree: float, n: int) -> list:
    client = _client(900)
    envoi = client.files.upload(file=str(alleger(video)))
    try:
        for _ in range(60):
            if envoi.state.name != "PROCESSING":
                break
            time.sleep(5)
            envoi = client.files.get(name=envoi.name)
        if envoi.state.name != "ACTIVE":
            raise RuntimeError(f"Gemini n'a pas pu lire la video ({envoi.state.name})")
        return _generer(client, [envoi, consigne(f, titre, duree, n)])
    finally:
        client.files.delete(name=envoi.name)            # la video ne reste pas chez Google
