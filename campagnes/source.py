"""Recupere une video fournie par une campagne, depuis son lien."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import requests

import fiche as F

TAILLE_MAX = 3e9
CLIPRO = "https://prod-eus2.clipro.tv/api/download/public/player/"


def cle(lien: str) -> str:
    return hashlib.sha256(lien.encode()).hexdigest()[:12]


def _clipro(lien: str) -> tuple[str, str]:
    """Lecteur WSC Sports (NBA) : l'identifiant du lien donne l'adresse du fichier."""
    ident = parse_qs(urlparse(lien).query).get("publishJobID", [""])[0]
    if not ident:
        raise ValueError("lien clipro sans publishJobID")
    r = requests.get(CLIPRO, params={"publishjobid": ident}, timeout=30)
    r.raise_for_status()
    d = r.json()
    hote = urlparse(d["contentUrl"]).hostname or ""
    if not d["contentUrl"].startswith("https://") or not hote.endswith(".clipro.tv"):
        raise ValueError(f"adresse de video inattendue : {hote}")
    return d["contentUrl"], d.get("contentTitle", "")


def apercu(lien: str) -> dict:
    """Titre, duree et format d'une video, sans la telecharger."""
    u = urlparse(lien)
    if (u.hostname or "").endswith("clipro.tv"):
        url, titre = _clipro(lien)
    elif u.path.lower().endswith(".mp4"):
        url, titre = lien, ""
    else:                                       # page YouTube, Drive... : le lien suffit a la reconnaitre
        return {"titre": lien, "duree": 0, "l": 9, "h": 16}
    i = sonder(url)
    return {"titre": titre or lien, "duree": i["duree"], "l": i["l"], "h": i["h"]}


def _direct(url: str, dst: Path) -> None:
    """Telechargement en flux, qui reprend ou il en etait : le Wi-Fi du Pi decroche
    souvent, et un match pese 700 Mo. On abandonne apres 12 essais sans rien recevoir."""
    tmp, marque, attendu, vides = dst.with_suffix(".part"), "", 0, 0
    tmp.unlink(missing_ok=True)
    try:
        while True:
            recu = tmp.stat().st_size if tmp.exists() else 0
            if attendu and recu == attendu:
                break
            try:
                with requests.get(url, stream=True, timeout=60, headers={
                        "Accept-Encoding": "identity",
                        **({"Range": f"bytes={recu}-"} if recu and attendu else {}),
                        **({"If-Range": marque} if recu and attendu and marque else {})}) as r:
                    r.raise_for_status()
                    reprise = r.status_code == 206
                    if reprise and r.headers.get("Content-Range") != f"bytes {recu}-{attendu - 1}/{attendu}":
                        raise ValueError("la video a change pendant le telechargement")
                    recu = recu if reprise else 0           # fichier change, ou reprise refusee : depuis le debut
                    attendu = recu + int(r.headers.get("Content-Length") or 0)
                    if attendu == recu:
                        attendu = 0                         # taille inconnue
                    e = r.headers.get("ETag", "")
                    marque = e if e.startswith('"') else r.headers.get("Last-Modified", "")
                    if attendu > TAILLE_MAX:
                        raise ValueError(f"video trop lourde : {attendu / 1e9:.1f} Go")
                    if shutil.disk_usage(dst.parent).free < attendu - recu + 1e9:
                        raise ValueError("plus assez de place sur le disque")
                    with tmp.open("ab" if reprise else "wb") as f:
                        for bloc in r.iter_content(1 << 18):
                            recu, vides = recu + len(bloc), 0
                            if recu > TAILLE_MAX:
                                raise ValueError("video trop lourde")
                            f.write(bloc)
                if not attendu:
                    break
                if recu > attendu:
                    raise ValueError(f"telechargement incoherent : {recu} octets sur {attendu}")
                if recu < attendu:
                    raise requests.ConnectionError("coupure")
            except requests.RequestException as e:
                code = e.response.status_code if e.response is not None else 0
                vides += 1
                if 400 <= code < 500 or vides >= 12:
                    raise
                time.sleep(min(60, 5 * vides))
        tmp.replace(dst)
    finally:
        tmp.unlink(missing_ok=True)


def recuperer(f: dict, lien: str, dossier: Path) -> tuple[Path, str]:
    """(fichier, titre). Deja telecharge : on ne recommence pas."""
    if not F.source_autorisee(f, lien):
        raise ValueError("cette video ne vient pas d'une source fournie par la campagne")
    dossier.mkdir(parents=True, exist_ok=True)
    dst = dossier / f"{cle(lien)}.mp4"
    info = dst.with_suffix(".json")
    if dst.exists() and info.exists():
        return dst, json.loads(info.read_text(encoding="utf-8"))["titre"]
    hote = (urlparse(lien).hostname or "").lower()
    if hote.endswith("clipro.tv"):
        url, titre = _clipro(lien)
        _direct(url, dst)
    elif urlparse(lien).path.lower().endswith(".mp4"):
        titre = Path(urlparse(lien).path).stem
        _direct(lien, dst)
    else:                                       # YouTube, Google Drive, Vimeo...
        import yt_dlp
        opts = {"format": "bv*[height<=1920][ext=mp4]+ba[ext=m4a]/b", "quiet": True,
                "merge_output_format": "mp4", "outtmpl": str(dst.with_suffix(".%(ext)s")),
                "noplaylist": True, "max_filesize": int(TAILLE_MAX)}
        with yt_dlp.YoutubeDL(opts) as y:
            titre = y.extract_info(lien, download=True).get("title", "")
        if not dst.exists():
            raise ValueError("yt-dlp n'a pas produit de mp4")
    info.write_text(json.dumps({"lien": lien, "titre": titre}, ensure_ascii=False), encoding="utf-8")
    return dst, titre


def oublier(lien: str, dossier: Path) -> None:
    """Efface la source et sa copie allegee, une fois les clips faits."""
    for p in dossier.glob(f"{cle(lien)}.*"):
        p.unlink()


def sonder(video: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "stream=codec_type,width,height:format=duration", "-of", "json", str(video)],
                       capture_output=True, text=True, check=True)
    d = json.loads(r.stdout)
    v = next(s for s in d["streams"] if s["codec_type"] == "video")
    return {"duree": float(d["format"]["duration"]), "l": v["width"], "h": v["height"],
            "son": any(s["codec_type"] == "audio" for s in d["streams"])}
