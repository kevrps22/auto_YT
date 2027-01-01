"""Les extraits de Thinkerview : ce que la chaine poste quand aucune campagne n'est ouverte.

Arretes le 24/12/2026 au profit des campagnes, revenus le 01/01/2027 en relais :
soir.py n'appelle publier() que si aucun clip de campagne n'a pu partir. La source est
envoyee a GitHub, qui la decoupe ; la reserve est tenue prete meme pendant une campagne,
puisqu'une marque peut fermer la sienne d'une heure a l'autre.
"""
from __future__ import annotations

import os
import shutil
from datetime import date
from pathlib import Path

import requests

import clipper as C
import github_io as G
import publier as P
import soir as S

CHAINE_SOURCE = "@thinkerview"
# Duree exploitable d'un entretien : sous 20 min il n'y a pas 4 bons moments,
# au-dela de 3 h le rendu approche la limite de 6 h des serveurs GitHub.
DUREE_MIN, DUREE_MAX = 20 * 60, 3 * 3600
# Les sources choisies a la main, une par ligne (identifiant ou lien), dans
# l'ordre ou les traiter. Vide ou absent : on retombe sur la plus vue.
SOURCES = S.RACINE / "sources.txt"


def sources_faites() -> set[str]:
    return {f.stem for f in C.OUT.glob("*.json")}


def candidates() -> list[dict]:
    """Les entretiens de la chaine source, en Creative Commons, jamais traites.

    On pioche dans tout le catalogue et pas seulement dans les nouveautes : a
    raison d'une source tous les trois jours, les seules nouvelles publications ne
    suffiraient pas. Les plus vues d'abord — c'est le seul indice de qualite
    disponible avant de les avoir ecoutees."""
    cle = os.environ["YT_API_KEY"]
    api = "https://www.googleapis.com/youtube/v3"
    ch = requests.get(f"{api}/channels", timeout=30, params={
        "part": "contentDetails", "forHandle": CHAINE_SOURCE, "key": cle}).json()["items"][0]
    playlist, ids, page = ch["contentDetails"]["relatedPlaylists"]["uploads"], [], None
    for _ in range(4):                      # 200 videos : largement de quoi tenir
        r = requests.get(f"{api}/playlistItems", timeout=30, params={
            "part": "contentDetails", "playlistId": playlist, "maxResults": 50,
            "key": cle, **({"pageToken": page} if page else {})}).json()
        ids += [i["contentDetails"]["videoId"] for i in r.get("items", [])]
        page = r.get("nextPageToken")
        if not page:
            break
    deja, out = sources_faites(), []
    for i in range(0, len(ids), 50):
        for v in requests.get(f"{api}/videos", timeout=30, params={
                "part": "snippet,status,contentDetails,statistics",
                "id": ",".join(ids[i:i + 50]), "key": cle}).json().get("items", []):
            if v["id"] in deja or v["status"]["license"] != "creativeCommon":
                continue
            if not DUREE_MIN <= _secondes(v["contentDetails"]["duration"]) <= DUREE_MAX:
                continue
            out.append({"id": v["id"], "titre": v["snippet"]["title"],
                        "vues": int(v["statistics"].get("viewCount", 0))})
    out.sort(key=lambda x: -x["vues"])
    # La plus vue ne fait pas la plus virale : Giraud (1,7 M de vues) a donne
    # des clips a 1 500, Ferrari des clips a 24 000. La liste choisie passe devant.
    rang = {v: i for i, v in enumerate(sources_choisies())}
    # une source deja en partie sur le disque passe en premier : sinon elle y resterait pour rien
    return sorted(out, key=lambda x: (not deja_recu(x["id"]), rang.get(x["id"], len(rang))))


def deja_recu(vid: str) -> int:
    """Octets de cette source deja sur le disque, apres un telechargement ou un envoi interrompu."""
    return sum(f.stat().st_size for f in C.SRC.glob(f"{vid}.*") if ".mp4" in f.name or ".m4a" in f.name)


def sources_choisies() -> list[str]:
    import re
    if not SOURCES.exists():
        return []
    ids = []
    for ligne in SOURCES.read_text(encoding="utf-8").splitlines():
        ligne = ligne.split("#")[0].strip()
        m = re.search(r"(?:v=|youtu\.be/)?([\w-]{11})$", ligne)
        if m:
            ids.append(m.group(1))
    return ids


def _secondes(iso: str) -> int:
    """PT1H55M12S -> secondes. Ne lire que les minutes annoncait 55 min pour 1 h 55."""
    import re
    n = {u: int(v) for v, u in re.findall(r"(\d+)([HMS])", iso)}
    return n.get("H", 0) * 3600 + n.get("M", 0) * 60 + n.get("S", 0)


def approvisionner(simuler: bool = False) -> None:
    reste = len(S.stock())
    S.trace(f"Thinkerview : {reste} clip(s) en reserve")
    if reste > P.par_jour():
        S.trace("rien a faire, le stock tient encore")
        return
    choix = G.insister(candidates)
    if not choix:
        S.trace("AUCUNE source disponible : catalogue epuise ou API injoignable")
        return
    src = choix[0]
    # Une source de deux heures pese jusqu'a 2 Go, et le rendu en ajoute autant en
    # fichiers temporaires. Mieux vaut ne rien commencer que remplir la carte et
    # planter en plein travail.
    libre = shutil.disk_usage(C.MEDIA if C.MEDIA.exists() else C.ROOT).free + deja_recu(src["id"])
    if libre < 5e9:
        S.trace(f"ESPACE INSUFFISANT : {libre / 1e9:.1f} Go libres, il en faut 5")
        return
    S.trace(f"nouvelle source : {src['titre'][:60]} ({src['vues']} vues)")
    if simuler:
        S.trace("--simuler : la source n'est ni telechargee ni envoyee")
        return
    # Le 08/10, un plantage ici n'a laisse aucune trace dans le journal : le stock
    # est tombe a un clip sans que rien ne le signale. Toute erreur est notee.
    try:
        vid = G.envoyer(f"https://www.youtube.com/watch?v={src['id']}", S.CLIPS_PAR_SOURCE)
        run = G.suivre(vid)
        if run["conclusion"] != "success":
            S.trace(f"ECHEC du rendu GitHub : {run['conclusion']}")
            return
        index = G.recuperer(vid)
    except Exception as e:                      # noqa: BLE001
        S.trace(f"ECHEC de l'approvisionnement ({type(e).__name__}: {str(e)[:160]})")
        raise
    S.trace(f"{len(index['clips'])} clips recuperes")
    if P.format_publie() == "brut":
        # En format brut, la source ne sert plus a rien une fois les clips rendus :
        # on publie les extraits tels quels. La garder jusqu'a la derniere
        # publication immobilisait 2,8 Go pendant deux jours sur une carte de 15.
        # (Les formats montes, eux, reprennent sa bande-son : ils la conservent.)
        source = C.SRC / f"{vid}.mp4"
        if source.exists():
            taille = source.stat().st_size
            source.unlink()
            S.trace(f"source supprimee apres recuperation : {taille / 1e9:.2f} Go liberes")


def deja_en_ligne(titre: str) -> bool:
    """Le titre est-il deja sur la chaine ? Seul garde-fou contre le cas ou le
    courant saute APRES l'envoi et AVANT l'ecriture du journal : la video serait
    en ligne sans trace locale, et le lendemain on la republierait."""
    try:
        cle = os.environ["YT_API_KEY"]
        api = "https://www.googleapis.com/youtube/v3"
        ch = requests.get(f"{api}/channels", timeout=30, params={
            "part": "contentDetails", "id": S.CHAINE_ID,
            "key": cle}).json()["items"][0]
        it = requests.get(f"{api}/playlistItems", timeout=30, params={
            "part": "snippet", "maxResults": 15, "key": cle,
            "playlistId": ch["contentDetails"]["relatedPlaylists"]["uploads"]}).json()["items"]
    except Exception as e:                  # sans reseau on ne bloque pas la soiree
        S.trace(f"verification de la chaine impossible ({type(e).__name__})")
        return False
    vu = {S._nu(i["snippet"]["title"]) for i in it}
    return S._nu(titre) in vu


def publier(simuler: bool = False) -> None:
    jrn = S.journal()
    auj = str(date.today())
    raison = P.trop_tot(jrn)
    if raison:
        # en simulation rien n'est envoye : s'arreter ici empecherait de tester
        # la chaine le jour meme d'une publication faite a la main
        S.trace(raison + (" (ignore en simulation)" if simuler else ", on s'arrete"))
        if not simuler:
            return
    dispo = S.stock()
    if not dispo:
        S.trace("STOCK VIDE : rien a publier ce soir")
        return
    score, vid, n, clip, idx = dispo[0]
    S.trace(f"choisi : [{n}] score {score} — {clip.get('titre', '')[:50]} ({vid})")

    habille = C.OUT_HABILLE / (Path(clip["fichier"]).stem + "_explique.mp4")
    if P.format_publie() == "brut":
        S.trace("format brut : l'extrait part tel quel, sans habillage")
    elif not habille.exists():
        S.trace("habillage en cours (compter 20 a 30 min sur le Pi)")
        if simuler:
            S.trace("--simuler : habillage saute")
        else:
            # Un habillage impossible ne doit pas faire sauter la soiree : il manque
            # parfois la source ou sa transcription (clip rendu ailleurs, fichiers
            # effaces). On publie alors le clip brut, comme avant l'habillage.
            try:
                import habiller as H
                H.habiller(vid, n)
                S.trace(f"habille : {habille.name}")
            except Exception as e:                  # noqa: BLE001
                S.trace(f"HABILLAGE IMPOSSIBLE ({type(e).__name__}: {str(e)[:120]})")
                S.trace("-> publication du clip brut")

    if not simuler and not S.attendre_reseau():
        return
    if deja_en_ligne(clip.get("titre", "")):
        S.trace("ce titre est DEJA en ligne : publication annulee, journal mis a jour")
        if not simuler:
            jrn[f"{vid}_{n}"] = {"date": auj, "url": "", "titre": clip.get("titre", ""),
                                 "fichier": habille.name, "note": "retrouve sur la chaine"}
            S.ecrire_journal(jrn)
        return
    # Une coupure en plein envoi faisait mourir le service sans un mot au journal.
    for essai in (1, 2, 3):
        try:
            url = P.publier(vid, n, simuler=simuler)
            break
        except Exception as e:                  # noqa: BLE001
            S.trace(f"ECHEC de l'envoi YouTube, essai {essai}/3 ({type(e).__name__}: {str(e)[:120]})")
            if essai == 3 or not S.attendre_reseau():
                raise
            if deja_en_ligne(clip.get("titre", "")):    # parti malgre l'erreur : pas de doublon
                S.trace("la video est pourtant en ligne : on n'envoie pas une seconde fois")
                return
    S.trace("publication terminee")
    # Dailymotion en bonus, AVANT le menage qui efface le clip. Son echec ne
    # doit jamais faire croire que la soiree a rate : YouTube est deja parti.
    import dailymotion as D
    if D.actif() and (url or simuler):
        try:
            D.publier(vid, n, simuler=simuler)
            S.trace("dailymotion : " + ("simule" if simuler else "publie"))
        except Exception as e:                      # noqa: BLE001
            S.trace(f"DAILYMOTION IMPOSSIBLE ({type(e).__name__}: {str(e)[:120]})")
    import instagram as I
    if I.actif() and (url or simuler):
        try:
            I.publier(vid, n, simuler=simuler)
            S.trace("instagram : " + ("simule" if simuler else "publie"))
        except Exception as e:                      # noqa: BLE001
            S.trace(f"INSTAGRAM IMPOSSIBLE ({type(e).__name__}: {str(e)[:120]})")
    import facebook as F
    if F.actif() and (url or simuler):
        try:
            F.publier(vid, n, simuler=simuler)
            S.trace("facebook : " + ("simule" if simuler else "publie"))
        except Exception as e:                      # noqa: BLE001
            S.trace(f"FACEBOOK IMPOSSIBLE ({type(e).__name__}: {str(e)[:120]})")
    S.menage(simuler)          # le clip publie et sa version habillee ne servent plus
