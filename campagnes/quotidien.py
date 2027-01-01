"""Les posts quotidiens, a 100 % pour les campagnes. Appele par youtube/soir.py.

Le matin : cherche des campagnes a proposer, lit le brief de celles qui ont ete
rejointes, puis, si peu de clips attendent, fait creer des clips par l'appli. A 12 h et 19 h : publie le meilleur clip ACCEPTE dans
l'appli, puis soumet chaque post aussitot (leur limite : 30 minutes).

Un clip part apres ton OK, ou apres une relecture automatique (controle.py) si l'appli
est reglee sur « Publier sans me demander ». Rien ne part si le post ne pourrait pas etre soumis ensuite :
connexion absente, campagne fermee ou budget presque vide, trop de clips en attente.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid
from datetime import date, datetime
from pathlib import Path

import requests

RACINE = Path(__file__).resolve().parent.parent
for d in ("clipper", "youtube", "campagnes"):
    sys.path.insert(0, str(RACINE / d))

import contentrewards as CR  # noqa: E402
import controle as CT        # noqa: E402
import decouverte as D       # noqa: E402
import documents as DOC      # noqa: E402
import etat as E             # noqa: E402
import fiche as F            # noqa: E402
import github_io as G        # noqa: E402
import instagram as I        # noqa: E402
import publier as P          # noqa: E402
import soir as S             # noqa: E402
import source as SRC         # noqa: E402

APPLI = "http://127.0.0.1:8770"
DELAI = 27 * 60                 # leur limite est de 30 minutes apres le post
ECHECS_MAX = 3
PAUSE_LIMITE = 7 * 86400        # au-dela, les vieilles soumissions ne comptent peut-etre plus
trace = S.trace


# ------------------------------------------------------------------ clips
def clips(*etats: str) -> list[tuple[dict, dict]]:
    """(fiche, clip) des campagnes actives, du meilleur au moins bon."""
    actives, out = {f["id"]: f for f in E.fiches()}, []
    for p, d in E.index():
        for c in d["clips"]:
            if c["etat"] in etats and d["campagne"] in actives and (p.parent / c["fichier"]).exists():
                out.append((actives[d["campagne"]], {**c, "chemin": p.parent / c["fichier"], "genere": d.get("genere")}))
    return sorted(out, key=lambda x: -(x[1].get("score") or 0))


# ------------------------------------------------------------------ videos du brief
def _memoire(f: dict) -> Path:
    return E.DOSSIER / f["id"] / "videos.json"


def _videos(f: dict) -> dict:
    p = _memoire(f)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"liens": [], "infos": {}, "echecs": {}}


def _garder(f: dict, m: dict) -> None:
    _memoire(f).parent.mkdir(parents=True, exist_ok=True)
    E.ecrire(_memoire(f), m)


def _faite(f: dict, lien: str) -> bool:
    return lien in f.get("videos_exclues", []) or (E.DOSSIER / f["id"] / f"{SRC.cle(lien)}.json").exists()


def _info(m: dict, lien: str) -> dict | None:
    """Titre, duree et format, sans telecharger la video. Garde en memoire."""
    c = SRC.cle(lien)
    if c not in m["infos"]:
        try:
            m["infos"][c] = SRC.apercu(lien)
        except (requests.RequestException, subprocess.SubprocessError, ValueError, KeyError) as e:
            trace(f"video illisible, on passe ({type(e).__name__})")
            return None
    return m["infos"][c]


def _liens(f: dict, m: dict) -> list[str]:
    """Fiche automatique : ses « videos » peuvent etre des chaines, seules les videos depliees comptent."""
    return list(dict.fromkeys(m["liens"] + ([] if f.get("auto") else f.get("videos", []) + f.get("videos_exclues", []))))


def restantes(f: dict) -> list[str]:
    """Une video par match. Les campagnes donnent souvent le meme montage en vertical
    ET en horizontal : meme titre, meme duree. On garde le vertical, et un match deja
    traite dans un format ne revient pas dans l'autre (ce serait un doublon)."""
    m = _videos(f)
    liens = _liens(f, m)
    groupes: dict[tuple, list] = {}
    for l in liens:
        i = _info(m, l)
        if i:
            groupes.setdefault((i["titre"], round(i["duree"])), []).append((l, i))
    if liens:
        _garder(f, m)
    out = []
    for g in groupes.values():
        if any(_faite(f, l) or m["echecs"].get(SRC.cle(l), 0) >= ECHECS_MAX for l, _ in g):
            continue
        out.append(min(g, key=lambda x: x[1]["l"] / x[1]["h"])[0])
    return out


def _relire_brief(f: dict, session: CR.Session) -> None:
    c = CR.trouver(f, session.campagnes())
    if not c:
        trace(f"{f['nom']} : introuvable parmi les campagnes rejointes")
        return
    joint, fermes = DOC.lire("\n".join([*f.get("documents", []), F.regles(f["id"])]))
    for u in fermes:
        trace(f"{f['nom']} : document illisible, {u}")
    liens = CR.liens_du_brief(f, {"description": f"{c.get('description') or ''}\n{joint}"})
    trace(f"{f['nom']} : {len(liens)} video(s) dans le brief")
    if liens:
        _garder(f, {**_videos(f), "liens": liens})


def _deplier(f: dict) -> None:
    """Fiche automatique : les chaines, playlists et dossiers du brief donnent leurs videos."""
    m, liens = _videos(f), []
    for l in f["videos"]:
        try:
            for v in SRC.deplier(l):
                liens.append(v["lien"])
                if "titre" in v:
                    m["infos"][SRC.cle(v["lien"])] = {"titre": v["titre"], "duree": v["duree"], "l": 9, "h": 16}
        except Exception as e:                      # noqa: BLE001 (yt-dlp leve large)
            trace(f"{f['nom']} : lien illisible, on passe ({type(e).__name__}: {str(e)[:100]})")
    trace(f"{f['nom']} : {len(liens)} video(s) dans le brief")
    if liens or not f["videos"]:
        _garder(f, {**m, "liens": list(dict.fromkeys(liens))})


# ------------------------------------------------------------------ matin
def _creer(f: dict, lien: str) -> bool:
    """L'appli fait le travail : une seule creation a la fois, visible sur le telephone."""
    debut = time.time()
    try:
        r = requests.post(f"{APPLI}/api/lien", json={"lien": lien, "campagne": f["id"]}, timeout=30)
        r.raise_for_status()
    except requests.RequestException as e:
        trace(f"l'appli Campagnes ne repond pas ({type(e).__name__}) : aucun clip cree")
        return False
    while time.time() - debut < 100 * 60:
        time.sleep(15)
        try:
            t = requests.get(f"{APPLI}/api/etat", timeout=30).json()["travail"]
        except (requests.RequestException, ValueError, KeyError):
            continue
        if t.get("lien") == lien and t.get("fini", 0) >= debut:
            trace(f"{f['nom']} : " + (f"ECHEC de la creation : {t['erreur']}" if t.get("erreur") else t.get("resultat") or "clips faits, deja vus dans l'appli"))
            if t.get("erreur"):
                m = _videos(f)
                m["echecs"][SRC.cle(lien)] = m["echecs"].get(SRC.cle(lien), 0) + 1
                _garder(f, m)
            return not t.get("erreur")
    trace("creation trop longue : on verra au prochain passage")
    return False


def _appli_repond() -> bool:
    try:
        return not requests.get(f"{APPLI}/api/etat", timeout=30).json()["travail"].get("etape")
    except (requests.RequestException, ValueError, KeyError):
        return False


def approvisionner(simuler: bool = False) -> None:
    if not simuler:
        CT.passer(trace)
    reste, cible = len(clips("a_valider", "accepte")), 2 * P.par_jour()
    trace(f"campagnes : {reste} clip(s) en reserve, dont {len(clips('a_valider'))} a valider dans l'appli")
    session = CR.Session() if CR.connecte() else None
    if not session:
        trace("Content Rewards n'est pas connecte : python campagnes/contentrewards.py --connexion")
    D.actualiser(trace, vieux=6 * 3600)
    ouvertes = []
    for f in E.fiches():
        raison = F.raison_d_arret(f, F.etat_en_ligne(f))
        if raison:
            trace(f"{f['nom']} : rien a creer, {raison}")
            continue
        ouvertes.append(f)
        if f.get("auto"):
            _deplier(f)
        elif session:
            try:
                _relire_brief(f, session)
            except (CR.Deconnecte, CR.Refus, requests.RequestException) as e:
                trace(f"brief illisible ({str(e)[:120]})")
    # les campagnes a tour de role, celle qui a le moins de clips en reserve d'abord
    en_reserve = [f["id"] for f, _ in clips("a_valider", "accepte")]
    ouvertes.sort(key=lambda f: en_reserve.count(f["id"]))
    a_faire = [(f, restantes(f)) for f in ouvertes]
    for f, videos in a_faire:
        trace(f"{f['nom']} : {len(videos)} video(s) encore a utiliser")
    for tour in range(2):                       # deux videos par campagne et par matin suffisent largement
        for f, videos in a_faire:
            if tour >= len(videos):
                continue
            if reste >= cible:
                return
            if simuler:
                trace("--simuler : aucun clip cree")
                return
            if not _creer(f, videos[tour]):
                if not _appli_repond():
                    return
                continue                        # une video illisible ne prive pas les autres campagnes
            reste = len(clips("a_valider", "accepte"))


# ------------------------------------------------------------------ soumission
def _limite() -> Path:
    return E.DOSSIER / "limite.json"


def _trop_en_attente(envois: list[dict]) -> str | None:
    """Leur site bloque quand trop de soumissions ne sont pas acceptees, sans dire
    combien. Au premier blocage on retient le nombre, et on ne poste plus au-dessus."""
    n = sum(e["status"] != "approved" for e in envois)
    try:
        d = json.loads(_limite().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if n >= d["nombre"] and time.time() - d["quand"] < PAUSE_LIMITE:
        return f"{n} soumissions attendent encore une reponse, le site en refuse de nouvelles"
    return None


def soumettre(session: CR.Session, campagne: str, post: dict) -> tuple[bool, str]:
    """(soumis, raison). Insiste jusqu'a la limite, sans jamais soumettre deux fois :
    la meme cle est renvoyee tant que la reponse n'est pas claire."""
    fin, cle, refus = post["quand"] + DELAI, post["cle"], 0
    raison = "delai de 30 minutes depasse"
    while time.time() < fin:
        try:
            session.soumettre(campagne, post["url"], cle)
            return True, ""
        except CR.Deconnecte as e:
            return False, str(e)
        except requests.RequestException as e:
            raison = f"reseau ({type(e).__name__})"
        except CR.Refus as e:
            raison = str(e)
            if e.code == "conflict":
                try:
                    envois = session.soumissions(campagne)
                except (CR.Deconnecte, CR.Refus, requests.RequestException):
                    envois = []
                if any(_meme_post(x.get("post", {}).get("url", ""), post["url"]) for x in envois):
                    return True, ""
                if envois:
                    E.ecrire(_limite(), {"nombre": sum(x["status"] != "approved" for x in envois), "quand": time.time()})
                return False, raison
            if e.code in CR.DEFINITIVES:
                return False, raison
            if e.code not in CR.PASSAGERES:     # post pas encore visible, par exemple
                refus, cle = refus + 1, str(uuid.uuid4())
                if refus >= 5:
                    return False, raison
        time.sleep(min(60, max(0, fin - time.time())))
    return False, raison


def _identifiant(url: str) -> str:
    """youtu.be/X et youtube.com/shorts/X sont le meme post."""
    u = url.split("?v=")[-1] if "?v=" in url else url.split("?")[0].rstrip("/")
    return u.split("/")[-1].split("&")[0]


def _meme_post(a: str, b: str) -> bool:
    return bool(a and b) and _identifiant(a) == _identifiant(b)


# ------------------------------------------------------------------ publication
def titre_youtube(clip: dict, f: dict) -> str:
    """La mention d'abord : sur un Short, le titre est la seule legende visible."""
    t = f"{f['divulgation']['legende']} {clip['titre']}".strip()
    return t[:100] if len(t) > 91 else f"{t} #Shorts"


def _yt():
    from googleapiclient.discovery import build
    from upload import load_creds
    try:
        return build("youtube", "v3", credentials=load_creds(), cache_discovery=False)
    except SystemExit as e:             # load_creds arrete le programme : ici, on veut continuer
        raise RuntimeError(str(e)) from None


def _depuis(clip: dict) -> float:
    """Un post plus ancien que le clip est celui d'un AUTRE clip au meme titre : le 28/12, le
    programme a cru avoir deja publie, et rien n'est parti."""
    try:
        return datetime.strptime(clip.get("genere") or "", "%Y-%m-%d %H:%M").timestamp()
    except ValueError:
        return 0


def _yt_en_ligne(yt, titre: str, depuis: float = 0) -> dict | None:
    ch = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0]
    it = yt.playlistItems().list(part="snippet", maxResults=10, playlistId=ch["contentDetails"]
                                 ["relatedPlaylists"]["uploads"]).execute()["items"]
    for i in it:
        if S._nu(i["snippet"]["title"]) == S._nu(titre):
            quand = datetime.fromisoformat(i["snippet"]["publishedAt"].replace("Z", "+00:00")).timestamp()
            if quand >= depuis:
                return {"url": f"https://youtu.be/{i['snippet']['resourceId']['videoId']}", "quand": quand}
    return None


def poster_youtube(f: dict, clip: dict) -> dict:
    from googleapiclient.http import MediaFileUpload
    yt, titre = _yt(), titre_youtube(clip, f)
    deja = _yt_en_ligne(yt, titre, _depuis(clip))
    if deja:
        return deja
    corps = {"snippet": {"title": titre, "description": clip["legendes"]["youtube"][:4900],
                         "categoryId": str(f.get("categorie_youtube", 24)),
                         "tags": [h.lstrip("#") for h in f.get("hashtags", [])]},
             "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False},
             "paidProductPlacementDetails": {"hasPaidProductPlacement": True}}
    for essai in range(1, 4):
        try:
            rep = yt.videos().insert(part=",".join(corps), body=corps, media_body=MediaFileUpload(
                str(clip["chemin"]), chunksize=-1, resumable=True)).execute()
            return {"url": f"https://youtu.be/{rep['id']}", "quand": time.time()}
        except Exception as e:                      # noqa: BLE001 (l'API leve large)
            trace(f"YouTube, essai {essai}/3 : {type(e).__name__} {str(e)[:120]}")
            if essai == 3:
                raise
            time.sleep(20 * essai)
            deja = _yt_en_ligne(yt, titre, _depuis(clip))          # parti malgre l'erreur : pas de doublon
            if deja:
                return deja


def poster_instagram(f: dict, clip: dict) -> dict:
    legende = clip["legendes"]["instagram"]
    deja = I.en_ligne(legende, _depuis(clip))
    if deja:
        return deja
    # Instagram va chercher la video a une adresse publique : une release GitHub,
    # effacee des que le Reel est en ligne.
    with G.temporaire(clip["chemin"], clip["jeton"]) as url:
        return I.envoyer_reel(url, legende, partenariat=True)


POSTEURS = {"youtube": poster_youtube, "instagram": poster_instagram}


def plateformes(f: dict) -> list[str]:
    """`ouvertes` : posee par _pret, les plateformes qui ont encore du budget."""
    return [p for p in POSTEURS if p in f["plateformes"] and p in f.get("ouvertes", POSTEURS)
            and (p != "instagram" or I.actif())]


def _noter_journal(clip: dict, url: str) -> None:
    """Le journal commun : c'est lui qui limite a deux posts par jour."""
    jrn = S.journal()
    jrn.setdefault(f"campagne_{clip['jeton']}", {
        "date": str(date.today()), "heure": datetime.now().isoformat(timespec="minutes"),
        "url": url, "titre": clip["titre"], "fichier": clip["fichier"]})
    S.ecrire_journal(jrn)


def _conclure(clip: dict, posts: dict) -> None:
    if not posts:                               # rien n'est parti : il reste bon a publier
        E.modifier(clip["jeton"], etat="accepte", posts={})
    else:
        ok = all(p.get("soumis") for p in posts.values())
        E.modifier(clip["jeton"], etat="soumis" if ok else "a_voir", posts=posts)


def _envoyer(f: dict, clip: dict, session: CR.Session, campagne: str, posts: dict) -> None:
    """Poste puis soumet, plateforme par plateforme. Tout est note au fur et a mesure."""
    for p in plateformes(f):
        if p in posts:
            continue
        try:
            post = {**POSTEURS[p](f, clip), "cle": str(uuid.uuid4()), "soumis": False}
        except Exception as e:                      # noqa: BLE001 (une plateforme ne bloque pas l'autre)
            trace(f"{p} IMPOSSIBLE ({type(e).__name__}: {str(e)[:160]})")
            continue
        posts[p] = post
        E.modifier(clip["jeton"], posts=posts)
        _noter_journal(clip, post["url"])
        trace(f"{p} : publie {post['url']}")
        post["soumis"], post["motif"] = soumettre(session, campagne, post)
        E.modifier(clip["jeton"], posts=posts)
        trace(f"{p} : " + ("soumis a la campagne" if post["soumis"] else f"NON SOUMIS : {post['motif']}"))
        if not post["soumis"]:
            break                                   # le suivant serait refuse pareil


def reprendre() -> None:
    """Apres une coupure en pleine publication : soumettre ce qui peut encore l'etre."""
    for f, clip in clips("publication"):
        trace(f"reprise apres une coupure : {clip['titre'][:50]}")
        posts = clip.get("posts") or {}
        chercher = {"youtube": lambda: _yt_en_ligne(_yt(), titre_youtube(clip, f), _depuis(clip)),
                    "instagram": lambda: I.en_ligne(clip["legendes"]["instagram"], _depuis(clip))}
        try:
            for p in plateformes(f):
                trouve = None if p in posts else chercher[p]()
                if trouve:
                    posts[p] = {**trouve, "cle": str(uuid.uuid4()), "soumis": False}
                    _noter_journal(clip, trouve["url"])
            en_attente = [x for x in posts.values() if not x["soumis"] and not x.get("motif")]
            if en_attente:
                session = CR.Session()
                c = CR.trouver(f, session.campagnes())
                for x in en_attente:
                    x["soumis"], x["motif"] = soumettre(session, c["id"], x) if c else (False, "campagne introuvable")
        except Exception as e:                      # noqa: BLE001
            trace(f"reprise impossible pour l'instant ({type(e).__name__}: {str(e)[:120]})")
            E.modifier(clip["jeton"], posts=posts)
            continue
        _conclure(clip, posts)


def _pret(f: dict, session: CR.Session) -> tuple[str | None, str | None]:
    """(campagne, None) si un post fait maintenant pourra etre soumis, sinon (None, raison)."""
    en_ligne = F.etat_en_ligne(f)
    if not en_ligne.get("connu"):           # Wi-Fi coupe : publier() reessaie avant de ceder le creneau
        raise requests.ConnectionError("la page de la campagne est illisible")
    raison = F.raison_d_arret(f, en_ligne)
    if raison:
        return None, raison
    f["ouvertes"] = en_ligne.get("plateformes", list(POSTEURS))
    if not plateformes(f):
        return None, "aucune plateforme connectee n'a encore de budget"
    c = CR.trouver(f, session.campagnes())
    if not c or c["status"] != "active":
        return None, "campagne introuvable ou en pause sur ton compte"
    raison = _trop_en_attente(session.soumissions(c["id"]))
    return (None, raison) if raison else (c["id"], None)


def publier(simuler: bool = False) -> bool:
    """Vrai si le creneau est pris (ou trop tot, ou sans reseau). Faux : Thinkerview peut le prendre."""
    if not simuler:
        reprendre()
    raison = P.trop_tot(S.journal())
    if raison:
        trace(raison + (" (ignore en simulation)" if simuler else ", on s'arrete"))
        if not simuler:
            return True
    if not simuler:
        CT.passer(trace)                        # ceux que Gemini n'avait pas pu relire
    prets = clips("accepte")
    if not prets:
        trace(f"AUCUN CLIP VALIDE : rien a publier ({len(clips('a_valider'))} attendent ton OK dans l'appli)")
        return False
    if not CR.connecte():
        trace("PAS PUBLIE : Content Rewards n'est pas connecte, le post ne serait pas paye")
        return False
    if not simuler and not S.attendre_reseau():
        return True
    session, vus = CR.Session(), {}
    for f, clip in prets:
        if f["id"] not in vus:
            for reste in range(0 if simuler else 14, -1, -1):
                try:
                    vus[f["id"]] = _pret(f, session)
                except (CR.Deconnecte, CR.Refus, requests.RequestException) as e:
                    vus[f["id"]] = None, str(e)[:160]
                    if reste and isinstance(e, requests.RequestException):
                        time.sleep(60)          # un trou de Wi-Fi ne doit pas couter le creneau
                        continue
                break
            if vus[f["id"]][1]:
                trace(f"PAS PUBLIE pour {f['nom']} : {vus[f['id']][1]}")
        campagne = vus[f["id"]][0]
        if not campagne:
            continue
        trace(f"choisi : {clip['titre'][:60]} ({f['nom']}, {' + '.join(plateformes(f))})")
        if simuler:
            print(f"\n{titre_youtube(clip, f)}\n\n" + "\n\n".join(clip["legendes"].values()))
            trace("--simuler : rien n'est publie ni soumis")
            return True
        if not E.modifier(clip["jeton"], si="accepte", etat="publication", posts={}):
            continue                                # refuse dans l'appli entre-temps
        posts: dict = {}
        try:
            _envoyer(f, clip, session, campagne, posts)
        finally:
            _conclure(clip, posts)
        return True
    return False


# ------------------------------------------------------------------ etat (lu par soir.py et stats.py)
def ouverte() -> bool:
    """Une campagne peut-elle recevoir des clips en ce moment ? Sinon, c'est Thinkerview qui part."""
    return CR.connecte() and any(not F.raison_d_arret(f, F.etat_en_ligne(f)) for f in E.fiches())


def sources_restantes() -> int:
    """Sans reseau : les matchs deja apercus et pas encore utilises."""
    n = 0
    for f in E.fiches():
        m, matchs = _videos(f), {}
        for l in _liens(f, m):
            i = m["infos"].get(SRC.cle(l))
            cle = (i["titre"], round(i["duree"])) if i else l
            matchs[cle] = matchs.get(cle, True) and not _faite(f, l) and m["echecs"].get(SRC.cle(l), 0) < ECHECS_MAX
        n += sum(matchs.values())
    return n


def etat() -> None:
    print("Content Rewards :", "connecte" if CR.connecte() else "A CONNECTER")
    for nom, etats in (("a valider", ("a_valider",)), ("a publier", ("accepte", "publication")), ("a voir", ("a_voir",))):
        for f, c in clips(*etats):
            print(f"  {nom:<10} score {c.get('score', 0):>3}  {c['titre'][:52]}  ({f['nom']})")
    print(f"{sources_restantes()} match(s) encore a utiliser")
