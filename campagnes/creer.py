"""Cree des clips pour une campagne Content Rewards. NE PUBLIE RIEN.

    python campagnes/creer.py --liste                      les campagnes et leur budget
    python campagnes/creer.py nba-france "<lien video>"    prepare les clips
        --n 2              nombre maximum de clips (2 par defaut)
        --choix f.json     utilise ces moments au lieu de demander a Gemini

Resultat dans media/campagnes/<campagne>/ : les clips, et un index .json par video
source avec les legendes et les points a verifier. Etat « a_valider » : c'est a
l'humain de dire oui.
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import choix as CH      # noqa: E402
import etat as E        # noqa: E402
import fiche as F       # noqa: E402
import montage as M     # noqa: E402
import source as S      # noqa: E402

MEDIA = E.DOSSIER


def lister() -> None:
    for nom in F.noms():
        try:
            f = F.charger(nom)
        except (F.FicheInvalide, json.JSONDecodeError) as e:
            print(f"{nom:<20} FICHE INVALIDE : {e}")
            continue
        etat = F.etat_en_ligne(f)
        reste = f"{etat['reste']:.0f} $ sur {etat['total']:.0f} $" if etat["connu"] else "budget inconnu"
        print(f"{f['id']:<20} {reste:<22} {F.raison_d_arret(f, etat) or 'OK'}")


def creer(nom: str, lien: str, n: int = 2, fichier_choix: str | None = None,
          suivi=print) -> dict:
    f = F.charger(nom)
    raison = F.raison_d_arret(f, F.etat_en_ligne(f))
    if raison:
        raise RuntimeError(f"{f['nom']} : on ne cree rien, {raison}")
    dossier = MEDIA / f["id"]
    # un nouvel essai remplace l'ancien, sauf si un clip a deja ete accepte
    ancien = dossier / f"{S.cle(lien)}.json"
    if ancien.exists() and any(c["etat"] not in ("a_valider", "refuse") for c in
                               json.loads(ancien.read_text(encoding="utf-8"))["clips"]):
        raise RuntimeError("cette video a deja un clip accepte : on n'y touche pas")
    suivi("Téléchargement de la vidéo")
    video, titre = S.recuperer(f, lien, dossier / "src", lambda p: suivi(f"Téléchargement de la vidéo : {p} %"))
    info = S.sonder(video)
    print(f"{titre} ({info['duree']:.0f} s, {info['l']}x{info['h']})")
    suivi("Recherche des meilleurs moments")
    brut = (json.loads(Path(fichier_choix).read_text(encoding="utf-8")) if fichier_choix
            else CH.demander(f, video, titre, info["duree"], n))
    clips, rejets = CH.controler(f, brut, info["duree"])
    for r in rejets:
        print("ecarte :", r)
    index = {"campagne": f["id"], "source": lien, "titre_source": titre,
             "genere": time.strftime("%Y-%m-%d %H:%M"), "clips": []}
    for vieux in dossier.glob(f"{S.cle(lien)}_*.mp4"):
        vieux.unlink()
    for i, c in enumerate(clips[:n], 1):
        dst = dossier / f"{S.cle(lien)}_{i}.mp4"
        suivi(f"Montage du clip {i} sur {min(n, len(clips))}")
        duree = M.monter(f, video, info, c, dst)
        index["clips"].append({
            "fichier": dst.name, "titre": c["titre"], "score": c["score"], "duree": duree,
            "jeton": secrets.token_hex(6), "etat": "a_valider", "a_verifier": c["a_verifier"],
            "textes": [t["texte"] for t in c["textes"]],
            "legendes": {p: F.legende(f, p, c["titre"]) for p in f["plateformes"]}})
    E.ecrire(ancien, index)
    print(f"{len(index['clips'])} clip(s) a valider dans {dossier.relative_to(CH.RACINE)}")
    return index


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("campagne", nargs="?")
    p.add_argument("lien", nargs="?")
    p.add_argument("--n", type=int, default=2)
    p.add_argument("--choix")
    p.add_argument("--liste", action="store_true")
    a = p.parse_args()
    if a.liste:
        lister()
        return 0
    if not a.campagne or not a.lien:
        p.print_help()
        return 2
    try:
        creer(a.campagne, a.lien, a.n, a.choix)
        return 0
    except (F.FicheInvalide, ValueError, RuntimeError) as e:
        print(f"ERREUR : {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
