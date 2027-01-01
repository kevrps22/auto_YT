"""Chaine complete : lien YouTube -> clips, avec suivi d'avancement.

Utilisee par la page locale (web.py). Chaque etape deja faite pour une video est
sautee : telechargement, transcription et changements d'image restent en cache
dans media/src, donc relancer une video ne coute que le choix et le rendu.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Callable

import clipper as C

SRC, OUT = C.SRC, C.OUT
Suivi = Callable[[str, float, str], None]     # (etape, avancement global 0-1, detail)

# part de la duree totale attribuee a chaque etape, pour une barre qui avance regulierement
ETAPES = [("telechargement", 0.10), ("transcription", 0.55), ("images", 0.05),
          ("choix", 0.05), ("rendu", 0.25)]


def _borne(etape: str) -> tuple[float, float]:
    debut = 0.0
    for nom, part in ETAPES:
        if nom == etape:
            return debut, debut + part
        debut += part
    return 1.0, 1.0


def assurer_ffmpeg() -> None:
    """Lancee hors du terminal habituel, la page ne voit pas toujours ffmpeg dans
    le PATH : on le cherche dans le dossier d'installation de winget."""
    if shutil.which("ffmpeg"):
        return
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    for exe in base.glob("Gyan.FFmpeg*/**/bin/ffmpeg.exe"):
        os.environ["PATH"] = str(exe.parent) + os.pathsep + os.environ.get("PATH", "")
        return
    raise RuntimeError("ffmpeg introuvable : installe-le avec  winget install Gyan.FFmpeg")


def _tenace(faire, seulement: str = "", essais: int = 10):
    """Recommence apres une coupure ; « seulement » laisse passer les refus definitifs (video privee...)."""
    from yt_dlp.utils import DownloadError
    for essai in range(1, essais + 1):
        try:
            return faire()
        except DownloadError as e:
            if essai == essais or not re.search(seulement, str(e)):
                raise
            print(f"  YouTube coupe ou refuse, reprise {essai}/{essais - 1}", flush=True)
            time.sleep(30)


def telecharger(url: str, suivi: Suivi) -> tuple[Path, dict]:
    import yt_dlp
    a, b = _borne("telechargement")
    fichiers_finis = [0]

    def hook(d: dict) -> None:
        if d["status"] == "finished":
            fichiers_finis[0] += 1
        elif d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                # video puis audio : deux fichiers, chacun compte pour moitie
                frac = (fichiers_finis[0] + d.get("downloaded_bytes", 0) / total) / 2
                suivi("telechargement", a + (b - a) * min(frac, 1.0),
                      f"{d.get('downloaded_bytes', 0) / 1e6:.0f} / {total / 1e6:.0f} Mo")

    SRC.mkdir(exist_ok=True)
    # « Premium » : la meme image en 4 Go au lieu de 1,2, de quoi remplir la carte du Pi
    opts = {"format": "bv*[height<=1080][ext=mp4][format_note!*=?Premium]+ba[ext=m4a]/b[height<=1080]",
            "merge_output_format": "mp4", "outtmpl": str(SRC / "%(id)s.%(ext)s"),
            "progress_hooks": [hook], "quiet": True, "no_warnings": True, "noprogress": True,
            # sans ces reglages, yt-dlp abandonne a la premiere coupure (01/01, Wi-Fi du Pi)
            "retries": 20, "fragment_retries": 20, "extractor_retries": 5, "socket_timeout": 60}

    def session(faire):
        # une session neuve a chaque essai : quand YouTube en refuse une (erreur 403), c'est jusqu'au bout
        with yt_dlp.YoutubeDL(opts) as ydl:
            return faire(ydl)

    def nettoyer(garder=()) -> None:
        for p in SRC.glob(f"{info['id']}.f*"):          # morceaux d'un essai fait dans un autre format
            if p.name.split(".")[1][1:] not in garder:
                p.unlink()

    info = _tenace(lambda: session(lambda y: y.extract_info(url, download=False)),
                   r"(?i)timed? ?out|connection|resolve|unreachable|reset|EOF")
    dst = SRC / f"{info['id']}.mp4"
    meta = {"id": info["id"], "titre": info.get("title", ""),
            "chaine": info.get("uploader") or info.get("channel", ""),
            "duree_source": info.get("duration"), "url": info.get("webpage_url", url),
            "licence": info.get("license") or "Licence YouTube standard"}
    dst.with_suffix(".info.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1),
                                             encoding="utf-8")
    if dst.exists():
        suivi("telechargement", b, "deja telechargee")
    else:
        suivi("telechargement", a, meta["titre"])
        nettoyer([f["format_id"] for f in info.get("requested_formats") or []])
        _tenace(lambda: session(lambda y: y.download([meta["url"]])))     # repart de ce qui est deja recu
        nettoyer()
    return dst, meta


_modele = None


def transcrire(src: Path, suivi: Suivi, langue: str = "fr") -> None:
    global _modele
    a, b = _borne("transcription")
    out = src.with_suffix(".words.json")
    if out.exists():
        suivi("transcription", b, "deja transcrite")
        return
    from faster_whisper import WhisperModel
    suivi("transcription", a, "chargement du modele")
    if _modele is None:                       # charge une seule fois pour toute la session
        _modele = WhisperModel("small", device="cpu", compute_type="int8",
                               cpu_threads=os.cpu_count() or 4)
    segs, info = _modele.transcribe(str(src), language=langue, word_timestamps=True,
                                    vad_filter=True, beam_size=5)
    words = []
    for s in segs:
        for w in s.words or []:
            words.append({"w": w.word.strip(), "s": round(w.start, 2), "e": round(w.end, 2)})
        frac = min(1.0, s.end / max(1.0, info.duration))
        suivi("transcription", a + (b - a) * frac,
              f"{int(s.end // 60)}:{int(s.end % 60):02d} / "
              f"{int(info.duration // 60)}:{int(info.duration % 60):02d}")
    out.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")


def traiter(url: str, n: int, suivi: Suivi, rechoisir: bool = False) -> dict:
    assurer_ffmpeg()
    src, meta = telecharger(url, suivi)
    return traiter_fichier(src, meta, n, suivi, rechoisir)


def preparer(src: Path, suivi: Suivi) -> list[float]:
    """Transcription et changements d'image : la partie longue, sans appel reseau."""
    transcrire(src, suivi)
    a, b = _borne("images")
    suivi("images", a, "detection des changements d'image")
    cuts = C.scenes(src)
    suivi("images", b, f"{len(cuts)} changements d'image")
    return cuts


def traiter_fichier(src: Path, meta: dict, n: int, suivi: Suivi,
                    rechoisir: bool = False) -> dict:
    """Tout ce qui suit le telechargement. Sur GitHub, la video arrive deja
    telechargee depuis l'adresse de la maison : YouTube bloque les serveurs."""
    preparer(src, suivi)

    a, b = _borne("choix")
    suivi("choix", a, "Gemini lit la transcription")
    choix = C.choix_moments(src, n, meta["titre"], rechoisir)
    suivi("choix", b, f"{min(n, len(choix))} moments retenus")

    a, b = _borne("rendu")

    def par_clip(i: int, total: int, clip: dict) -> None:
        suivi("rendu", a + (b - a) * (i - 1) / max(1, total),
              f"clip {i}/{total} : {clip.get('titre', '')}")

    clips = C.produire(src, choix, n, par_clip)
    suivi("rendu", 1.0, f"{len(clips)} clips prets")
    return json.loads((OUT / f"{src.stem}.json").read_text(encoding="utf-8"))
