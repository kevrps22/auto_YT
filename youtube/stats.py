"""Releve les chiffres de la chaine pour l'appli mobile « Stats Shorts ».

    python youtube/stats.py            releve et publie stats.json (branche « stats »)
    python youtube/stats.py --local    releve et ecrit media/stats.json sans rien envoyer

L'appli lit https://raw.githubusercontent.com/<depot>/stats/stats.json : elle n'a
ainsi besoin d'aucune cle. Lance toutes les heures par clipper-stats.timer.

Ce qui est releve :
- vues, likes, commentaires de chaque Short, YouTube + Dailymotion, rapproches par
  le titre (Dailymotion recoit le titre YouTube sans « #Shorts ») ;
- un instantane par heure (48 h) : vues gagnees aujourd'hui, sur 24 h, par heure ;
- un point par jour et par clip (60 jours) : la courbe de chaque Short ;
- les vues quotidiennes de YouTube Analytics (exactes, mais avec 2-3 jours de retard) ;
- les derniers commentaires, et si la chaine y a deja repondu ;
- la source (l'invite) de chaque clip et son creneau de publication ;
- l'etat du Pi : stock, prochaines publications, sources restantes, disque, journal.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "clipper"))
sys.path.insert(0, str(RACINE / "youtube"))

import clipper as C          # noqa: E402
import github_io as G        # noqa: E402
import publier as P          # noqa: E402
import soir as S             # noqa: E402  (ajoute aussi campagnes/ au chemin)
import etat as E             # noqa: E402
import quotidien as Q        # noqa: E402

# La chaine par son identifiant, qui ne change jamais : le 13/10, le passage de
# @Attends_Quoi a @S1gularite a casse toutes les recherches par nom.
CHAINE_ID = os.environ.get("YT_CHANNEL_ID", "UCcuwgCwFjMv5Ow-FYy854mQ")

YT = "https://www.googleapis.com/youtube/v3"
DM = "https://api.dailymotion.com"
BRANCHE, FICHIER = "stats", "stats.json"
HEURES_GARDEES, JOURS_PAR_CLIP = 48, 60
CRENEAUX = (12, 19)
PLATEFORMES = ("youtube", "dailymotion", "instagram", "facebook")


def _nu(t: str) -> str:
    return S._nu(t.replace("#Shorts", "").replace("#shorts", ""))


def _local(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()


def _invite_desc(desc: str) -> str:
    """L'invite d'apres la description YouTube, pour les clips d'avant le Pi."""
    import re
    m = re.search(r"(?:interview|entretien) (?:de|d'|avec) ([^\n.,]+?) (?:par|sur|chez)", desc)
    return m.group(1).strip() if m else ""


# ------------------------------------------------------------------ plateformes
def youtube() -> tuple[dict, list[dict]]:
    cle = os.environ["YT_API_KEY"]
    response = requests.get(f"{YT}/channels", timeout=30, params={
        "part": "contentDetails,statistics,snippet", "key": cle,
        "id": CHAINE_ID
    })
    
    data = response.json()
    items = data.get("items")
    
    if not items:
        raise RuntimeError(f"Erreur API YouTube /channels : pas d'items trouvés. Réponse : {data}")
        
    ch = items[0]
    ids, page = [], None
    for _ in range(6):
        r = requests.get(f"{YT}/playlistItems", timeout=30, params={
            "part": "contentDetails", "maxResults": 50, "key": cle,
            "playlistId": ch["contentDetails"]["relatedPlaylists"]["uploads"],
            **({"pageToken": page} if page else {})}).json()
        ids += [i["contentDetails"]["videoId"] for i in r.get("items", [])]
        page = r.get("nextPageToken")
        if not page:
            break
    videos = []
    for i in range(0, len(ids), 50):
        for v in requests.get(f"{YT}/videos", timeout=30, params={
                "part": "snippet,statistics", "id": ",".join(ids[i:i + 50]),
                "key": cle}).json().get("items", []):
            s = v["statistics"]
            videos.append({"id": v["id"], "titre": v["snippet"]["title"],
                           "date": _local(v["snippet"]["publishedAt"]).isoformat(),
                           "url": f"https://youtube.com/shorts/{v['id']}",
                           "invite": _invite_desc(v["snippet"].get("description", "")),
                           "miniature": f"https://i.ytimg.com/vi/{v['id']}/mqdefault.jpg",
                           "vues": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)),
                           "commentaires": int(s.get("commentCount", 0))})
    chaine = {"id": ch["id"], "nom": ch["snippet"]["title"],
              "avatar": ch["snippet"]["thumbnails"]["default"]["url"],
              "abonnes": int(ch["statistics"].get("subscriberCount", 0))}
    return chaine, videos


def dailymotion() -> tuple[dict, list[dict]]:
    nom = os.environ.get("DM_CHANNEL")
    if not nom:
        return {}, []
    # L'API publique est en retard (le 08/10 : 2 vues et l'ancien titre, quand le
    # Studio en montrait 45) : avec la cle privee, on lit les chiffres du Studio.
    base, h = DM, {}
    try:
        import dailymotion as D
        if D.actif():
            base, h = D.API + "/rest", {"Authorization": f"Bearer {D._jeton()}"}
    except Exception as e:                       # noqa: BLE001
        print(f"Dailymotion : cle privee refusee ({type(e).__name__}), API publique")
    u = requests.get(f"{base}/user/{nom}", timeout=30, headers=h,
                     params={"fields": "followers_total"}).json()
    videos, page = [], 1
    while page and page <= 10:
        r = requests.get(f"{base}/user/{nom}/videos", timeout=30, headers=h, params={
            "fields": "id,title,created_time,views_total,likes_total",
            "limit": 100, "page": page}).json()
        for v in r.get("list", []):
            videos.append({"id": v["id"], "titre": v["title"],
                           "url": f"https://www.dailymotion.com/video/{v['id']}",
                           "date": datetime.fromtimestamp(v["created_time"]).astimezone().isoformat(),
                           "vues": int(v.get("views_total") or 0),
                           "likes": int(v.get("likes_total") or 0)})
        page = page + 1 if r.get("has_more") else None
    return {"abonnes": int(u.get("followers_total") or 0)}, videos


def instagram() -> tuple[dict, list[dict]]:
    """Abonnes et Reels du compte Instagram. Les vues d'un Reel demandent la
    permission « insights » : sans elle, on garde likes et commentaires."""
    import instagram as I
    if not I.actif():
        return {}, []
    tok = I.jeton()
    g = "https://graph.instagram.com/v23.0"
    moi = requests.get(f"{g}/me", timeout=30, params={
        "fields": "user_id,username,followers_count,media_count",
        "access_token": tok}).json()
    if "error" in moi:
        raise RuntimeError(moi["error"].get("message"))
    videos, url = [], f"{g}/me/media"
    params = {"fields": "id,caption,permalink,timestamp,like_count,comments_count,"
                        "media_product_type,thumbnail_url", "limit": 50, "access_token": tok}
    for _ in range(4):
        r = requests.get(url, timeout=30, params=params).json()
        for m in r.get("data", []):
            vues = None
            ins = requests.get(f"{g}/{m['id']}/insights", timeout=30, params={
                "metric": "views", "access_token": tok}).json()
            for x in ins.get("data", []):
                vues = (x.get("values") or [{}])[0].get("value", x.get("total_value", {}).get("value"))
            videos.append({"id": m["id"], "titre": (m.get("caption") or "").split("\n")[0],
                           "url": m.get("permalink", ""),
                           "date": _local(m["timestamp"].replace("+0000", "+00:00")).isoformat(),
                           "vues": int(vues or 0), "likes": int(m.get("like_count") or 0),
                           "commentaires": int(m.get("comments_count") or 0)})
        url, params = r.get("paging", {}).get("next"), {}
        if not url:
            break
    return {"abonnes": int(moi.get("followers_count") or 0),
            "compte": moi.get("username", "")}, videos


def facebook() -> tuple[dict, list[dict]]:
    """Abonnes et Reels de la Page Facebook (partages depuis Instagram).

    Il faut dans le .env : FB_PAGE_ID et FB_PAGE_TOKEN (jeton de Page, sans
    expiration s'il vient d'un jeton utilisateur longue duree)."""
    tok = os.environ.get("FB_PAGE_TOKEN")
    if not tok:
        return {}, []
    g = "https://graph.facebook.com/v23.0"
    # Un jeton de Page designe sa Page : « me », c'est elle. L'identifiant de
    # l'adresse facebook.com/profile.php?id=… n'est pas celui de l'API (le 10/10 :
    # « Object with ID … does not exist ») ; FB_PAGE_ID n'est qu'un secours.
    # Jeton utilisateur (le cas le plus courant, sorti de l'explorateur) : on
    # demande a Facebook le jeton de la Page qu'il gere. Un jeton de Page, lui,
    # n'a pas de « me/accounts » : on le garde tel quel.
    pages = requests.get(f"{g}/me/accounts", timeout=30, params={
        "fields": "id,name,access_token", "access_token": tok}).json().get("data", [])
    if pages:
        voulue = os.environ.get("FB_PAGE_ID", "")
        choix = ([p for p in pages if p["id"] == voulue]
                 or [p for p in pages if "singularit" in p["name"].lower()] or pages[:1])
        tok = choix[0]["access_token"]
    elif os.environ.get("FB_PAGE_ID"):
        # Nouvelles Pages : « me/accounts » reste parfois vide alors que la Page
        # est autorisee (le 10/10). On demande alors son jeton a la Page elle-meme,
        # par son identifiant API (celui de la fenetre d'autorisation, pas de l'URL).
        r = requests.get(f"{g}/{os.environ['FB_PAGE_ID']}", timeout=30, params={
            "fields": "access_token,name", "access_token": tok}).json()
        if r.get("access_token"):
            tok = r["access_token"]
    if not pages:
        moi = requests.get(f"{g}/me", timeout=30, params={
            "fields": "id,name", "access_token": tok}).json()
        if "error" not in moi and "singularit" not in moi.get("name", "").lower():
            raise RuntimeError(
                f"le jeton de {moi.get('name')} ne donne acces a aucune Page : le regenerer "
                "avec pages_show_list, pages_read_engagement et read_insights, en cochant la Page")
    page = requests.get(f"{g}/me", timeout=30, params={
        "fields": "id,name,followers_count,fan_count", "access_token": tok}).json()
    pid = page.get("id")
    if "error" in page:
        raise RuntimeError(page["error"].get("message"))
    videos, url = [], f"{g}/{pid}/video_reels"
    params = {"fields": "id,description,permalink_url,created_time,"
                        "likes.summary(true).limit(0),comments.summary(true).limit(0)",
              "limit": 50, "access_token": tok}
    for _ in range(4):
        r = requests.get(url, timeout=30, params=params).json()
        if "error" in r:
            raise RuntimeError(r["error"].get("message"))
        for v in r.get("data", []):
            vues = 0
            ins = requests.get(f"{g}/{v['id']}/video_insights", timeout=30, params={
                "metric": "blue_reels_play_count", "access_token": tok}).json()
            for x in ins.get("data", []):
                vues = (x.get("values") or [{}])[0].get("value", 0) or 0
            lien = v.get("permalink_url", "")
            videos.append({"id": v["id"], "titre": (v.get("description") or "").split("\n")[0],
                           "url": lien if lien.startswith("http") else f"https://www.facebook.com{lien}",
                           "date": _local(v["created_time"].replace("+0000", "+00:00")).isoformat(),
                           "vues": int(vues),
                           "likes": int(v.get("likes", {}).get("summary", {}).get("total_count", 0)),
                           "commentaires": int(v.get("comments", {}).get("summary", {})
                                               .get("total_count", 0))})
        url, params = r.get("paging", {}).get("next"), {}
        if not url:
            break
    return {"abonnes": int(page.get("followers_count") or page.get("fan_count") or 0),
            "nom": page.get("name", "")}, videos


def commentaires(chaine_id: str, titres: dict[str, str]) -> list[dict]:
    """Les 100 derniers fils de commentaires de la chaine (API publique)."""
    r = requests.get(f"{YT}/commentThreads", timeout=30, params={
        "part": "snippet,replies", "allThreadsRelatedToChannelId": chaine_id,
        "maxResults": 100, "order": "time", "textFormat": "plainText",
        "key": os.environ["YT_API_KEY"]}).json()
    out = []
    for t in r.get("items", []):
        top = t["snippet"]["topLevelComment"]
        s = top["snippet"]
        reponses = [{"auteur": x["snippet"]["authorDisplayName"],
                     "texte": x["snippet"]["textDisplay"],
                     "date": _local(x["snippet"]["publishedAt"]).isoformat(),
                     "chaine": x["snippet"].get("authorChannelId", {}).get("value") == chaine_id}
                    for x in t.get("replies", {}).get("comments", [])]
        out.append({"id": top["id"], "video": t["snippet"]["videoId"],
                    "titre": titres.get(t["snippet"]["videoId"], ""),
                    "auteur": s["authorDisplayName"],
                    "avatar": s.get("authorProfileImageUrl", ""),
                    "texte": s["textDisplay"], "likes": s.get("likeCount", 0),
                    "date": _local(s["publishedAt"]).isoformat(),
                    "nb_reponses": t["snippet"].get("totalReplyCount", 0),
                    "repondu": any(x["chaine"] for x in reponses),
                    "reponses": sorted(reponses, key=lambda x: x["date"])})
    return out


def analytics() -> list[dict]:
    """Vues et abonnes par jour selon YouTube Analytics (90 jours). Exact mais en
    retard de 2-3 jours : l'appli le complete avec ses propres releves."""
    try:
        from googleapiclient.discovery import build
        from upload import load_creds
        fin = date.today()
        r = build("youtubeAnalytics", "v2", credentials=load_creds(),
                  cache_discovery=False).reports().query(
            ids="channel==MINE", startDate=str(fin - timedelta(days=90)), endDate=str(fin),
            metrics="views,estimatedMinutesWatched,subscribersGained,subscribersLost,likes",
            dimensions="day", sort="day").execute()
        cols = [c["name"] for c in r["columnHeaders"]]
        return [dict(zip(cols, l)) for l in r.get("rows", [])]
    except (Exception, SystemExit) as e:        # noqa: BLE001 (jeton expire, quota...)
        print(f"Analytics indisponible ({type(e).__name__}: {str(e)[:80]})")
        return []


def analytics_detail() -> dict:
    """Retention par Short, provenance des vues, audience (age, sexe, pays)."""
    try:
        from googleapiclient.discovery import build
        from upload import load_creds
        rep = build("youtubeAnalytics", "v2", credentials=load_creds(),
                    cache_discovery=False).reports()
        fin = date.today()

        def q(jours: int, **kw) -> list[dict]:
            r = rep.query(ids="channel==MINE", startDate=str(fin - timedelta(days=jours)),
                          endDate=str(fin), **kw).execute()
            cols = [c["name"] for c in r["columnHeaders"]]
            return [dict(zip(cols, l)) for l in r.get("rows", [])]

        videos = q(365, dimensions="video", metrics="views,averageViewPercentage,"
                   "averageViewDuration", sort="-views", maxResults=200)
        return {
            "retention": {v["video"]: {"pourcentage": round(v["averageViewPercentage"], 1),
                                       "duree": round(v["averageViewDuration"])}
                          for v in videos},
            "trafic": q(28, dimensions="insightTrafficSourceType", metrics="views",
                        sort="-views"),
            "age_sexe": q(90, dimensions="ageGroup,gender", metrics="viewerPercentage"),
            "pays": q(28, dimensions="country", metrics="views", sort="-views", maxResults=8),
        }
    except (Exception, SystemExit) as e:        # noqa: BLE001
        print(f"Analytics detaille indisponible ({type(e).__name__}: {str(e)[:80]})")
        return {}


# ------------------------------------------------------------------ cote Pi
def sources_par_clip() -> dict[str, dict]:
    """Titre normalise -> source (invite, id). Tous les index du Pi, publies ou non."""
    # les clips faits sur le PC, avant le Pi : le Pi n'a pas leurs index
    connues = RACINE / "youtube" / "sources_connues.json"
    out = {_nu(t): v for t, v in json.loads(connues.read_text(encoding="utf-8")).items()
           } if connues.exists() else {}
    for f in sorted(C.OUT.glob("*.json")):
        try:
            idx = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        src = {"id": idx.get("id", f.stem),
               "invite": C.invite(idx.get("titre", "")) or idx.get("titre", "")[:40]}
        for c in idx.get("clips", []):
            out[_nu(c.get("titre", ""))] = src
    for _, d in E.index():              # clips de campagne : le nom de la campagne
        f = E.fiche(d["campagne"])
        for c in d["clips"] if f else []:
            out[_nu(Q.titre_youtube(c, f))] = {"id": f["id"], "invite": f["nom"]}
    return out


def etat_pi() -> dict:
    # ce qui va vraiment partir : les clips de campagne si l'une est ouverte, puis Thinkerview
    campagne = Q.ouverte()
    stock = [{"titre": c["titre"], "score": c.get("score", 0), "source": f["nom"]}
             for f, c in Q.clips("accepte")] if campagne else []
    stock += [{"titre": c.get("titre", ""), "score": sc, "source": C.invite(idx.get("titre", "")) or vid}
              for sc, vid, _, c, idx in S.stock()]
    # Thinkerview : apres la liste choisie, tout le catalogue libre. Le compte n'aurait pas de sens.
    restantes = Q.sources_restantes() if campagne else None
    # prochains creneaux : les deux heures fixes, en sautant ce qui est deja passe
    maintenant, prochaines = datetime.now(), []
    for j in range(3):
        for h in CRENEAUX:
            t = (maintenant + timedelta(days=j)).replace(hour=h, minute=0, second=0, microsecond=0)
            if t > maintenant and len(prochaines) < len(stock) and len(prochaines) < 4:
                prochaines.append({"heure": t.isoformat(timespec="minutes"),
                                   "titre": stock[len(prochaines)]["titre"]})
    temp = None
    try:
        temp = int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000
    except (OSError, ValueError):
        pass
    disque = shutil.disk_usage(C.MEDIA if C.MEDIA.exists() else RACINE)
    journal = S.LOG.read_text(encoding="utf-8").splitlines()[-15:] if S.LOG.exists() else []
    return {"stock": stock, "prochaines": prochaines,
            "a_valider": len(Q.clips("a_valider")), "sources_restantes": restantes, "campagne_ouverte": campagne, "format": P.format_publie(),
            "par_jour": P.par_jour(), "temperature": temp,
            "disque_libre_go": round(disque.free / 1e9, 1),
            "disque_total_go": round(disque.total / 1e9, 1), "journal": journal}


# ------------------------------------------------------------------ assemblage
def relever(ancien: dict) -> dict:
    yt_ch, yt = youtube()
    try:
        dm_ch, dm = dailymotion()
    except Exception as e:                       # noqa: BLE001
        print(f"Dailymotion injoignable ({type(e).__name__}) : releve YouTube seule")
        dm_ch, dm = {}, []
    try:
        ig_ch, ig = instagram()
    except Exception as e:                       # noqa: BLE001
        print(f"Instagram injoignable ({type(e).__name__}: {str(e)[:80]})")
        ig_ch, ig = {}, []
    try:
        fb_ch, fb = facebook()
    except Exception as e:                       # noqa: BLE001
        print(f"Facebook injoignable ({type(e).__name__}: {str(e)[:80]})")
        fb_ch, fb = {}, []
    # L'API YouTube renvoie parfois une liste incomplete (le 09/10 a 6 h : 50
    # Shorts sur 59, le total a paru chuter de 9 700 vues). Un Short absent garde
    # ses derniers chiffres connus plutot que de disparaitre.
    vus = {v["id"] for v in yt}
    for c in ancien.get("clips", []):
        if c.get("youtube") and c.get("id") not in vus:
            yt.append({**c["youtube"], "id": c["id"], "titre": c["titre"], "date": c["date"],
                       **({"miniature": c["miniature"]} if c.get("miniature") else {})})
    sources = sources_par_clip()
    clips: dict[str, dict] = {}
    for plateforme, liste in (("youtube", yt), ("dailymotion", dm), ("instagram", ig), ("facebook", fb)):
        for v in liste:
            cle = _nu(v["titre"])
            c = clips.setdefault(cle, {
                "id": v["id"], "titre": v["titre"].replace("#Shorts", "").strip(),
                "date": v["date"]})
            c[plateforme] = {k: v[k] for k in v
                             if k not in ("titre", "date", "miniature", "invite")}
            if v.get("invite"):
                c["source"] = {"id": "", "invite": v["invite"]}
            if "miniature" in v:
                c["miniature"] = v["miniature"]
            if plateforme == "youtube":
                c["id"], c["date"] = v["id"], v["date"]
    for cle, c in clips.items():
        c["vues"] = sum(c.get(p, {}).get("vues", 0) for p in PLATEFORMES)
        c["likes"] = sum(c.get(p, {}).get("likes", 0) for p in PLATEFORMES)
        if cle in sources:
            c["source"] = sources[cle]
        h = _local(c["date"]).hour
        c["creneau"] = "12 h" if 11 <= h < 15 else "19 h" if 17 <= h < 22 else "autre"

    maintenant = datetime.now()
    totaux = {"youtube": sum(v["vues"] for v in yt), "dailymotion": sum(v["vues"] for v in dm),
              "instagram": sum(v["vues"] for v in ig), "facebook": sum(v["vues"] for v in fb)}
    stats = {"version": 2, "maj": maintenant.isoformat(timespec="minutes"),
             "chaine": {"nom": yt_ch["nom"], "avatar": yt_ch["avatar"], "id": yt_ch["id"],
                        "youtube": {"abonnes": yt_ch["abonnes"]}, "dailymotion": dm_ch, "instagram": ig_ch, "facebook": fb_ch},
             "totaux": totaux}

    # --- instantanes horaires, et ce qu'on en deduit (aujourd'hui, 24 h)
    inst = [i for i in ancien.get("instantanes", [])
            if datetime.fromisoformat(i["t"]) > maintenant - timedelta(hours=HEURES_GARDEES)]
    # un releve ou le total recule est un rate de l'API (les vues ne baissent pas
    # de 1 % en une heure) : on l'ecarte, il fausserait l'heure et la journee
    propres = []
    for i in inst:
        tot = i.get("youtube", 0) + i.get("dailymotion", 0)
        if propres and tot < 0.99 * (propres[-1].get("youtube", 0) + propres[-1].get("dailymotion", 0)):
            continue
        propres.append(i)
    inst = propres
    inst.append({"t": stats["maj"], **totaux, "abonnes": yt_ch["abonnes"],
                 "clips": {c["id"]: c["vues"] for c in clips.values()}})
    stats["instantanes"] = inst
    minuit = maintenant.replace(hour=0, minute=0, second=0, microsecond=0)
    avant_minuit = [i for i in inst if datetime.fromisoformat(i["t"]) < minuit]
    il_y_a_24h = [i for i in inst
                  if datetime.fromisoformat(i["t"]) <= maintenant - timedelta(hours=23, minutes=30)]
    hist = [h for h in ancien.get("historique", []) if h["date"] < str(minuit.date())]
    # reference de minuit : le dernier instantane d'hier, a defaut le dernier jour connu
    ref = avant_minuit[-1] if avant_minuit else (hist[-1] if hist else None)
    # une plateforme absente du releve de minuit (Instagram, ajoute le 09/10) compte 0
    # ce jour-la, au lieu de faire passer tout le compte pour des vues du jour
    stats["aujourdhui"] = {p: totaux[p] - ref[p] if p in ref else 0 for p in totaux} if ref else None
    if ref and "abonnes" in ref:
        stats["aujourdhui"]["abonnes"] = yt_ch["abonnes"] - ref["abonnes"]
    ref24 = il_y_a_24h[-1] if il_y_a_24h else None
    for c in clips.values():
        if ref and "clips" in ref:
            c["aujourdhui"] = c["vues"] - ref["clips"].get(c["id"], 0)
        if ref24:
            c["gain24"] = c["vues"] - ref24["clips"].get(c["id"], 0)

    # --- un point par jour : la chaine (365 j) et chaque clip (60 j)
    jour = str(maintenant.date())
    stats["historique"] = (hist + [{"date": jour, **totaux, "abonnes": yt_ch["abonnes"]}])[-365:]
    series = ancien.get("series", {})
    limite = str(maintenant.date() - timedelta(days=JOURS_PAR_CLIP))
    for c in clips.values():
        s = [p for p in series.get(c["id"], []) if p[0] != jour and p[0] >= limite]
        series[c["id"]] = s + [[jour, c["vues"]]]
    stats["series"] = {k: v for k, v in series.items() if k in {c["id"] for c in clips.values()}}

    stats["clips"] = sorted(clips.values(), key=lambda c: c["date"], reverse=True)
    stats["analytics"] = analytics() or ancien.get("analytics", [])
    stats["detail"] = analytics_detail() or ancien.get("detail", {})
    import dm_revenus
    stats["dm_revenus"] = dm_revenus.releve()
    try:
        stats["commentaires"] = commentaires(yt_ch["id"], {c["id"]: c["titre"]
                                                           for c in clips.values()})
    except Exception as e:                       # noqa: BLE001
        print(f"Commentaires indisponibles ({type(e).__name__})")
        stats["commentaires"] = ancien.get("commentaires", [])
    try:
        stats["pi"] = etat_pi()
    except Exception as e:                       # noqa: BLE001
        print(f"Etat du Pi indisponible ({type(e).__name__}: {e})")
    return stats


# ------------------------------------------------------------------ GitHub
def lire_ancien() -> tuple[dict, str | None]:
    if G._api("GET", f"/branches/{BRANCHE}").status_code == 404:
        sha = G._api("GET", "/git/ref/heads/main").json()["object"]["sha"]
        G._api("POST", "/git/refs",
               json={"ref": f"refs/heads/{BRANCHE}", "sha": sha}).raise_for_status()
    r = G._api("GET", f"/contents/{FICHIER}", params={"ref": BRANCHE})
    if r.status_code != 200:
        return {}, None
    d = r.json()
    if not d.get("content"):             # au-dela d'1 Mo, l'API ne renvoie pas le contenu
        d["content"] = base64.b64encode(requests.get(d["download_url"], timeout=60).content)
    return json.loads(base64.b64decode(d["content"])), d["sha"]


def publier(stats: dict, sha: str | None) -> None:
    corps = {"message": f"stats {stats['maj']}", "branch": BRANCHE,
             "content": base64.b64encode(json.dumps(stats, ensure_ascii=False,
                                                    separators=(",", ":")).encode()).decode()}
    if sha:
        corps["sha"] = sha
    G._api("PUT", f"/contents/{FICHIER}", json=corps).raise_for_status()


def main() -> int:
    C.charger_env()
    local = "--local" in sys.argv
    f_local = C.MEDIA / FICHIER
    if local:
        ancien = json.loads(f_local.read_text(encoding="utf-8")) if f_local.exists() else {}
        sha = None
    else:
        ancien, sha = lire_ancien()
    stats = relever(ancien)
    a = stats.get("aujourdhui") or {}
    print(f"{len(stats['clips'])} clips — YouTube {stats['totaux']['youtube']:,} vues "
          f"(+{a.get('youtube', '?')} aujourd'hui), Dailymotion {stats['totaux']['dailymotion']:,} "
          f"— {len(stats['commentaires'])} commentaires".replace(",", " "))
    if local:
        f_local.write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
        return 0
    publier(stats, sha)
    print(f"publie sur la branche « {BRANCHE} »")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
