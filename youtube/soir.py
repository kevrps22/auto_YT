"""Le pilote de l'Orange Pi : deux posts par jour. Campagne ouverte : un clip de campagne ;
sinon, un extrait de Thinkerview.

    python youtube/soir.py --approvisionner     (matin)        fait creer des clips s'il en manque
    python youtube/soir.py --publier            (12 h et 19 h) publie le meilleur clip accepte, et le soumet
    python youtube/soir.py --etat               ou en est la reserve
    python youtube/soir.py --recoler           marque comme publies les clips deja en ligne
    python youtube/soir.py --menage            supprime sources et clips devenus inutiles
    ... --simuler                               fait tout sauf les creations et les envois

Le travail est dans campagnes/quotidien.py et entretiens.py ; ici, le journal commun,
les verrous, le reseau et le menage.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "clipper"))
sys.path.insert(0, str(RACINE / "youtube"))
sys.path.insert(0, str(RACINE / "campagnes"))

import clipper as C          # noqa: E402

# La chaine par son identifiant, qui ne change jamais : le 13/10, le passage de
# @Attends_Quoi a @S1gularite a casse toutes les recherches par nom.
CHAINE_ID = os.environ.get("YT_CHANNEL_ID", "UCcuwgCwFjMv5Ow-FYy854mQ")

CLIPS_PAR_SOURCE = 4
JOURNAL = C.MEDIA / "publies.json"
LOG = C.MEDIA / "soir.log"


def trace(msg: str) -> None:
    # yt-dlp glisse un retour chariot et des couleurs dans ses erreurs : a l'ecran, le debut disparaissait
    msg = re.sub(r"\x1b\[[\d;]*m|[\r\n]+", " ", msg)
    ligne = f"{datetime.now():%Y-%m-%d %H:%M}  {msg}"
    print(ligne, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(ligne + "\n")


class Verrou:
    """Empeche deux executions de la MEME tache de se chevaucher. Un verrou de plus
    de 6 h est considere comme abandonne (coupure de courant en plein travail).

    Deux verrous et pas un : le 08/10, l'approvisionnement lance a 9 h (source a
    telecharger puis a rendre sur GitHub) tenait encore le verrou commun a midi,
    et la publication de 12 h a ete sautee. Les deux taches ne se genent pas : le
    menage ne touche qu'aux sources deja indexees, et la nouvelle ne l'est qu'a
    la toute fin de l'approvisionnement."""

    def __init__(self, tache: str):
        self.f = C.MEDIA / f"{tache}.lock"

    def __enter__(self):
        if self.f.exists() and time.time() - self.f.stat().st_mtime < 6 * 3600 and self._vivant():
            trace(f"{self.f.stem} deja en cours depuis "
                  f"{(time.time() - self.f.stat().st_mtime) / 60:.0f} min : on s'arrete")
            sys.exit(1)
        self.f.parent.mkdir(parents=True, exist_ok=True)
        self.f.write_text(str(os.getpid()), encoding="utf-8")
        return self

    def _vivant(self) -> bool:
        """Une connexion SSH coupee tue le programme sans enlever son verrou."""
        try:
            os.kill(int(self.f.read_text(encoding="utf-8")), 0)
        except ProcessLookupError:
            return False
        except (OSError, ValueError):
            pass
        return True

    def __exit__(self, *_):
        self.f.unlink(missing_ok=True)


# ------------------------------------------------------------------ etat du stock
def journal() -> dict:
    return json.loads(JOURNAL.read_text(encoding="utf-8")) if JOURNAL.exists() else {}


def ecrire_journal(jrn: dict) -> None:
    """media/ est hors depot : sur une machine fraiche, le dossier n'existe pas
    encore et l'ecriture du journal echouait avant meme la premiere publication."""
    JOURNAL.parent.mkdir(parents=True, exist_ok=True)
    JOURNAL.write_text(json.dumps(jrn, ensure_ascii=False, indent=1), encoding="utf-8")


def stock() -> list[tuple[int, str, int, dict, dict]]:
    """Les clips rendus, jamais publies, triés du meilleur au moins bon.
    Chaque entree : (score, id source, numero, clip, index)."""
    jrn, dispo = journal(), []
    for f in sorted(C.OUT.glob("*.json")):
        idx = json.loads(f.read_text(encoding="utf-8"))
        if not C.publiable(idx):
            continue
        # Au-dela du 4e clip d'une meme source, les vues s'effondrent (chez Barrau :
        # 43k/3,7k/51k sur les trois premiers, 1,2k a 5,7k sur les quatre suivants).
        # La coupe s'applique ici et pas seulement au rendu : une source rendue en 8
        # clips n'en proposera que 4.
        for n, clip in enumerate(idx.get("clips", [])[:CLIPS_PAR_SOURCE], 1):
            if f"{idx['id']}_{n}" in jrn:
                continue
            if not (C.OUT / clip["fichier"]).exists():
                continue
            dispo.append((clip.get("score") or 0, idx["id"], n, clip, idx))
    return sorted(dispo, key=lambda x: -x[0])


def menage(simuler: bool = False) -> int:
    """Libere la place. Un entretien de deux heures pese 1,6 Go : sans menage, les
    15 Go de la carte SD sont pleins en trois semaines et le Pi s'arrete.

    La video source est gardee tant qu'un seul de ses clips reste a publier :
    l'habillage y reprend la voix et y relit les changements de plan. Les index
    JSON, eux, ne sont JAMAIS supprimes — ils pesent quelques kilo-octets, ils
    disent ce qui a deja ete publie, et ce sont eux qui empechent de retraiter une
    source deja exploitee."""
    jrn, libere = journal(), 0

    def jeter(p: Path) -> None:
        nonlocal libere
        if p.exists():
            libere += p.stat().st_size
            if not simuler:
                p.unlink()

    for f in sorted(C.OUT.glob("*.json")):
        idx = json.loads(f.read_text(encoding="utf-8"))
        clips = idx.get("clips", [])
        garde = min(len(clips), CLIPS_PAR_SOURCE)
        for n, clip in enumerate(clips, 1):
            # publie, ou au-dela de la coupe a 4 : dans les deux cas il ne servira plus
            if n <= garde and f"{idx['id']}_{n}" not in jrn:
                continue
            jeter(C.OUT / clip["fichier"])
            if clip.get("fichier_insta"):
                jeter(C.OUT / clip["fichier_insta"])
            jeter(C.OUT_HABILLE / (Path(clip["fichier"]).stem + "_explique.mp4"))
        if garde and all(f"{idx['id']}_{n}" in jrn for n in range(1, garde + 1)):
            src = C.SRC / f"{idx['id']}.mp4"   # source epuisee : plus rien a en tirer
            jeter(src)
            for ext in (".words.json", ".scenes.txt", ".clips.json", ".info.json"):
                jeter(src.with_suffix(ext))
            for p in sorted(C.SRC.glob(f"{idx['id']}.plan*.json")):
                jeter(p)
    if libere:
        trace(f"menage : {libere / 1e9:.2f} Go {'a liberer' if simuler else 'liberes'}")
    return libere


# ------------------------------------------------------------------ publication
def attendre_reseau(max_min: int = 45) -> bool:
    """Le Wi-Fi du Pi decroche par moments (signal a -74 dBm) : le 19/10, les deux
    creneaux sont tombes pile dans un trou et le clip n'est parti nulle part. On
    patiente jusqu'a ce que YouTube reponde, au lieu de rater le creneau."""
    for i in range(max_min * 2):
        try:
            requests.get("https://www.googleapis.com/generate_204", timeout=10)
            if i:
                trace(f"reseau revenu apres {i / 2:.0f} min d'attente")
            return True
        except requests.RequestException:
            if i == 0:
                trace("PAS DE RESEAU : on attend qu'il revienne")
            time.sleep(30)
    trace(f"RESEAU ABSENT depuis {max_min} min : creneau abandonne, nouvel essai au suivant")
    return False


def _nu(t: str) -> str:
    """Titre normalise : YouTube retouche la ponctuation, « physique : L'effet »
    devient « physique L'effet »."""
    import unicodedata
    t = unicodedata.normalize("NFD", t.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def recoler(simuler: bool = False) -> None:
    """Marque comme publies les clips deja en ligne sur la chaine.

    A lancer UNE FOIS avant de laisser le Pi travailler seul : les publications
    faites a la main ne sont pas dans le journal, et sans ce recollement le Pi
    reprendrait la serie depuis le debut."""
    cle = os.environ["YT_API_KEY"]
    api = "https://www.googleapis.com/youtube/v3"
    ch = requests.get(f"{api}/channels", timeout=30, params={
        "part": "contentDetails", "id": CHAINE_ID,
        "key": cle}).json()["items"][0]
    playlist, en_ligne, page = ch["contentDetails"]["relatedPlaylists"]["uploads"], {}, None
    for _ in range(2):
        r = requests.get(f"{api}/playlistItems", timeout=30, params={
            "part": "snippet,contentDetails", "playlistId": playlist, "maxResults": 50,
            "key": cle, **({"pageToken": page} if page else {})}).json()
        for i in r.get("items", []):
            en_ligne[_nu(i["snippet"]["title"])] = (
                i["contentDetails"]["videoId"], i["snippet"]["publishedAt"][:10])
        page = r.get("nextPageToken")
        if not page:
            break
    jrn, ajoutes = journal(), 0
    for f in sorted(C.OUT.glob("*.json")):
        idx = json.loads(f.read_text(encoding="utf-8"))
        for n, clip in enumerate(idx.get("clips", []), 1):
            cle_clip = f"{idx['id']}_{n}"
            trouve = en_ligne.get(_nu(clip.get("titre", "")))
            if not trouve or cle_clip in jrn:
                continue
            vid_yt, quand = trouve
            jrn[cle_clip] = {"date": quand, "url": f"https://youtu.be/{vid_yt}",
                             "titre": clip.get("titre", ""), "fichier": clip["fichier"],
                             "note": "publie a la main, retrouve sur la chaine"}
            ajoutes += 1
            trace(f"deja en ligne : [{n}] {clip.get('titre', '')[:46]}  ({quand})")
    if simuler:
        trace(f"--simuler : {ajoutes} clip(s) auraient ete marques")
        return
    ecrire_journal(jrn)
    trace(f"{ajoutes} clip(s) marques comme publies, {len(stock())} restent en stock")


def etat() -> None:
    import quotidien
    print(f"{len(journal())} clip(s) publie(s)\n")
    quotidien.etat()
    print(f"\nThinkerview : {len(stock())} clip(s) en reserve")
    for score, vid, n, clip, _ in stock():
        print(f"  score {score:>3}  {vid} #{n}  {clip.get('titre', '')[:52]}")
    if LOG.exists():
        print("\nderniers evenements :")
        for l in LOG.read_text(encoding="utf-8").splitlines()[-6:]:
            print("  " + l)


def main() -> int:
    C.charger_env()
    simuler = "--simuler" in sys.argv
    if "--etat" in sys.argv:
        etat()
    elif "--menage" in sys.argv:
        with Verrou("publier"):
            menage(simuler)
    elif "--recoler" in sys.argv:
        with Verrou("publier"):
            recoler(simuler)
    elif "--approvisionner" in sys.argv:
        with Verrou("approvisionner"):
            import entretiens
            import quotidien
            menage(simuler)
            try:
                quotidien.approvisionner(simuler)
            except Exception as e:                  # noqa: BLE001 (un souci de campagne ne prive pas du relais)
                trace(f"campagnes : ECHEC de la preparation ({type(e).__name__}: {str(e)[:140]})")
            entretiens.approvisionner(simuler)
    elif "--publier" in sys.argv:
        with Verrou("publier"):
            import entretiens
            import quotidien
            if not quotidien.publier(simuler):
                trace("aucun clip de campagne ne peut partir : Thinkerview prend le creneau")
                entretiens.publier(simuler)
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
