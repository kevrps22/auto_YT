"""Monte un clip vertical a partir des plans choisis, selon la fiche.

La mention publicitaire et l'appel a l'action viennent de la fiche et sont
poses par le code : aucun clip ne peut sortir sans eux.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

POLICES = Path(__file__).resolve().parent.parent / "assets" / "fonts"
W, H, FPS = 1080, 1920, 30
ORANGE, BLANC, NOIR = (255, 176, 32, 255), (255, 255, 255, 255), (17, 17, 17, 255)
LARGEUR_MAX = 720           # laisse libres les boutons de YouTube a droite
TEXTE_Y = 1345              # sous l'action, au-dessus des legendes des plateformes
APPEL_DUREE = 3.0


def _police(nom: str, taille: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(POLICES / nom), taille)


def _lignes(texte: str, base: int) -> list[tuple[str, ImageFont.FreeTypeFont]]:
    """Une a trois lignes, police reduite jusqu'a ce que tout tienne."""
    mots = texte.split()
    for taille in range(base, 26, -2):
        p = _police("Montserrat-Black.ttf", taille)
        lignes, cours = [], ""
        for m in mots:
            essai = f"{cours} {m}".strip()
            if p.getlength(essai) <= LARGEUR_MAX or not cours:
                cours = essai
            else:
                lignes.append(cours)
                cours = m
        lignes.append(cours)
        if len(lignes) <= (2 if taille > 44 else 3) and max(map(p.getlength, lignes)) <= LARGEUR_MAX:
            break
    if len(lignes) == 2:                # deux lignes de longueur proche : plus joli
        k = min(range(1, len(mots)), key=lambda i: max(p.getlength(" ".join(mots[:i])),
                                                       p.getlength(" ".join(mots[i:]))))
        lignes = [" ".join(mots[:k]), " ".join(mots[k:])]
    return [(l, p) for l in lignes]


def etiquette(blocs: list[tuple[str, int]], fort: bool, dst: Path) -> tuple[int, int]:
    lignes = [x for t, base in blocs for x in _lignes(t, base)]
    hauteurs = [sum(p.getmetrics()) - 4 for _, p in lignes]
    bw, bh, m = int(max(p.getlength(l) for l, p in lignes)) + 80, sum(hauteurs) + 44, 40
    img = Image.new("RGBA", (bw + 2 * m, bh + 2 * m), (0, 0, 0, 0))
    ombre = img.copy()
    ImageDraw.Draw(ombre).rounded_rectangle((m, m + 10, m + bw, m + 10 + bh), 30, fill=(0, 0, 0, 160))
    img.alpha_composite(ombre.filter(ImageFilter.GaussianBlur(14)))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((m, m, m + bw, m + bh), 30, fill=ORANGE if fort else BLANC)
    y = m + 22
    for (l, p), h in zip(lignes, hauteurs):
        d.text((img.width / 2, y + h / 2), l, font=p, fill=NOIR, anchor="mm")
        y += h
    img.save(dst)
    return img.size


def _mention(texte: str, dst: Path) -> None:
    p = _police("Montserrat-Bold.ttf", 38)
    img = Image.new("RGBA", (int(p.getlength(texte)) + 44, 66), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, img.width - 1, 65), 16, fill=(0, 0, 0, 185))
    d.text((img.width / 2, 33), texte, font=p, fill="white", anchor="mm")
    img.save(dst)


def _impacts(instants: list[float], duree: float, dst: Path) -> None:
    """Coups sourds synthetises : aucun son a acheter ni droit a verifier."""
    sr = 48000
    piste, t = np.zeros(int(duree * sr) + 1), np.arange(int(0.6 * sr)) / sr
    coup = np.sin(2 * np.pi * (48 * t + 9 * (1 - np.exp(-t * 14)))) * np.exp(-t * 7) * 0.5
    for i in instants:
        a = int(i * sr)
        piste[a:a + len(coup)] += coup[:max(0, len(piste) - a)]
    with wave.open(str(dst), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(sr)
        w.writeframes((np.clip(piste, -1, 1) * 32767).astype(np.int16).tobytes())


def _coupes_douces(video: Path, plans: list[tuple[float, float]], son: bool) -> list[tuple[float, float]]:
    """Decale chaque coupe d'au plus 0,35 s vers l'instant le plus calme, pour ne pas
    trancher un mot : Gemini date a la seconde, pas a l'image."""
    if not son:
        return plans

    def calme(t: float, bas: float, haut: float) -> float:
        a, b = max(bas, t - 0.35), min(haut, t + 0.35)
        if b - a < 0.2:
            return t
        brut = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i",
                               str(video), "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                              capture_output=True).stdout
        x, pas = np.frombuffer(brut, dtype=np.int16).astype(float), 400     # tranches de 50 ms
        niveaux = [np.sqrt((x[i:i + pas] ** 2).mean()) for i in range(0, len(x) - pas + 1, pas)]
        return a + (int(np.argmin(niveaux)) + 0.5) * 0.05 if niveaux else t

    out = []
    for i, (a, b) in enumerate(plans):
        avant = plans[i - 1][1] if i and plans[i - 1][1] <= a else 0.0
        apres = plans[i + 1][0] if i + 1 < len(plans) and plans[i + 1][0] >= b else 1e9
        mi = (a + b) / 2
        out.append((calme(a, max(avant, 0), mi - 0.4), calme(b, mi + 0.4, apres)))
    # deux plans qui se touchent ne doivent pas se recouvrir apres le decalage
    for i in range(len(out) - 1):
        if plans[i][1] <= plans[i + 1][0] < out[i][1]:
            out[i] = (out[i][0], out[i + 1][0])
    return out


def _ffmpeg(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if r.returncode:
        raison = "memoire insuffisante" if r.returncode == -9 else r.stderr[-800:]
        raise RuntimeError(f"montage impossible : {raison}")


def _plan(video: Path, info: dict, a: float, b: float, flash: bool, dst: Path) -> Path:
    """Met un plan au format vertical, dans un fichier a part. Les plans passent un par un :
    tous ensemble, cinq plans demandaient 1 Go de memoire, trop pour le Pi."""
    d, images = b - a, round((b - a) * FPS)
    fin = (f"tpad=stop_mode=clone:stop_duration=1,trim=end_frame={images},setsar=1"
           + (",fade=t=in:st=0:d=0.10:color=white" if flash else "") + "[v]")
    if info["l"] / info["h"] <= 0.7:
        g = [f"[0:v]fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,"
             f"crop={W}:{H},setpts=PTS-STARTPTS,{fin}"]
    else:                   # source large : carre central net sur fond floute, comme le clipper
        g = [f"[0:v]fps={FPS},setpts=PTS-STARTPTS,split[x][y];"
             f"[x]scale={W // 4}:{H // 4}:force_original_aspect_ratio=increase,crop={W // 4}:{H // 4},"
             f"boxblur=8:2,eq=brightness=-0.08,scale={W}:{H}[f];"
             f"[y]crop='min(iw,ih)':'min(iw,ih)',scale={W}:{W}:flags=lanczos[c];"
             f"[f][c]overlay=0:380,{fin}"]
    if info["son"]:
        g.append(f"[0:a]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS,afade=t=in:d=0.05,"
                 f"afade=t=out:st={d - 0.08:.3f}:d=0.08,apad,atrim=0:{d:.6f}[a]")
    else:
        g.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{d:.6f}[a]")
    _ffmpeg(["ffmpeg", "-y", "-v", "error", "-ss", f"{a:.3f}", "-t", f"{d + 0.2:.3f}", "-i", str(video),
             "-filter_complex", ";".join(g), "-map", "[v]", "-map", "[a]", "-c:v", "libx264",
             "-preset", "ultrafast", "-crf", "12", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", str(dst)])
    return dst


def monter(f: dict, video: Path, info: dict, clip: dict, dst: Path) -> float:
    """Rend le clip, renvoie sa duree. L'image s'adapte au format de la source."""
    # des plans d'un nombre entier d'images : le son ne se decale pas a l'assemblage
    plans = [(a, a + round((b - a) * FPS) / FPS) for a, b in _coupes_douces(video, clip["plans"], info["son"])]
    debuts, total = [], 0.0
    for a, b in plans:
        debuts.append(total)
        total += b - a
    debut_appel = total - min(APPEL_DUREE, total) if f.get("appel") else total

    # a cote du clip et pas dans /tmp, qui est souvent en memoire vive sur le Pi
    with tempfile.TemporaryDirectory(prefix=".montage_", dir=dst.parent) as tmp_:
        tmp = Path(tmp_)
        _mention(f["divulgation"]["ecran"], tmp / "mention.png")
        boites, forts = [], []
        for i, t in enumerate(clip["textes"]):
            a0, b0 = plans[t["plan"]]
            a = debuts[t["plan"]] + max(0.0, t["debut"] - a0)
            b = min(debuts[t["plan"]] + min(b0, t["fin"]) - a0, debut_appel)
            if b - a < 0.6:
                continue
            taille = etiquette([(t["texte"], 82 if t["fort"] else 66)], t["fort"], tmp / f"t{i}.png")
            boites.append((tmp / f"t{i}.png", *taille, a, b))
            if t["fort"]:
                forts.append(a)
        if f.get("appel"):
            taille = etiquette([(f["appel"], 60)], False, tmp / "appel.png")
            boites.append((tmp / "appel.png", *taille, debut_appel, total))
        _impacts(forts, total, tmp / "impacts.wav")

        morceaux = [_plan(video, info, a, b, i > 0, tmp / f"plan{i}.mov") for i, (a, b) in enumerate(plans)]
        (tmp / "liste.txt").write_text("".join(f"file '{m.name}'\n" for m in morceaux), encoding="utf-8")
        assemble = ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(tmp / "liste.txt")]
        # le son d'abord, a part : le mesurer en meme temps que l'image retient 200 Mo d'images
        volume = "loudnorm=I=-15:TP=-2:LRA=11,aresample=48000" if info["son"] else "anull"
        _ffmpeg([*assemble, "-i", str(tmp / "impacts.wav"), "-filter_complex",
                 f"[1:a]aresample=48000,pan=stereo|c0=c0|c1=c0[imp];[0:a]{volume}[s];"
                 "[s][imp]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.84:level=0[mix]",
                 "-map", "[mix]", "-c:a", "pcm_s16le", str(tmp / "son.wav")])

        cmd = [*assemble, "-i", str(tmp / "son.wav"), "-i", str(tmp / "mention.png")]
        for x, *_ in boites:
            cmd += ["-i", str(x)]
        g = [f"[0:v]fps={FPS},setsar=1[base]", "[base][2:v]overlay=60:150[o0]"]
        for i, (_, w, h, a, b) in enumerate(boites):
            g.append(f"[o{i}][{3 + i}:v]overlay={(W - w) // 2}:{TEXTE_Y - h // 2}:"
                     f"enable='between(t,{a:.3f},{b - 0.001:.3f})'[o{i + 1}]")
        cmd += ["-filter_complex", ";".join(g), "-map", f"[o{len(boites)}]", "-map", "1:a",
                "-c:v", "libx264", "-preset", os.environ.get("CLIPPER_X264_PRESET", "fast"), "-crf", "19",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                "-t", f"{total:.3f}", str(dst)]
        try:
            _ffmpeg(cmd)
        except RuntimeError:
            dst.unlink(missing_ok=True)
            raise
    return round(total, 1)
