"""Le serveur de l'appli « Campagnes » : il tourne sur le Pi, le telephone s'y connecte.

    python campagnes/appli.py            tourne en continu (service sur le Pi)

Ne repond qu'au reseau de la maison. Les chiffres de la chaine, eux, viennent de
GitHub et s'affichent de partout. Rien n'est publie d'ici : l'appli sert a rejoindre des
campagnes, regarder les clips, les refuser, et suivre les gains.
"""
from __future__ import annotations

import ipaddress
import json
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI))
import contentrewards   # noqa: E402
import controle as CT   # noqa: E402
import creer as CR      # noqa: E402  (charge aussi le .env)
import decouverte as D  # noqa: E402
import etat as E        # noqa: E402
import fiche as F       # noqa: E402
import gains as GA      # noqa: E402

PORT = 8770
GARDE_JOURS = 7                 # un clip refuse ou soumis libere ensuite la carte du Pi
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 300_000
travaux: queue.Queue = queue.Queue()
_verrou, _rendu = threading.Lock(), threading.Lock()
_travail: dict = {}             # ce que l'appli montre pendant une creation
_budgets: dict = {}             # campagne -> (quand, etat) : leur site n'est pas relu a chaque fois


# ------------------------------------------------------------------ acces
def _de_la_maison(ip: str) -> bool:
    """Reseau local, ou VPN personnel (100.64.0.0/10, la plage de Tailscale)."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_private or a.is_loopback or (a.version == 4 and a in ipaddress.ip_network("100.64.0.0/10"))


@app.before_request
def _garde():
    """Pas de mot de passe, mais : seulement depuis la maison, et seulement notre page.
    Un site ouvert sur le meme Wi-Fi ne peut ni lire les clips, ni repondre a ta place."""
    hote = request.host.rsplit(":", 1)[0]
    if not _de_la_maison(request.remote_addr or ""):
        abort(403)
    if not (_de_la_maison(hote) or hote == "localhost" or hote.endswith(".local")):
        abort(403)
    origine = request.headers.get("Origin")
    if origine and origine != request.host_url.rstrip("/"):
        abort(403)
    if request.method == "POST" and not request.is_json:
        abort(403)


@app.get("/api/bonjour")
def bonjour():
    """Ce que l'appli cherche sur le Wi-Fi pour trouver le Pi."""
    return jsonify(service="clipper-campagnes")


# ------------------------------------------------------------------ pages
@app.get("/")
def accueil():
    return send_file(ICI / "web" / "index.html", max_age=0)


@app.get("/appli.apk")
def apk():
    f = ICI / "android" / "Campagnes.apk"
    if not f.exists():
        abort(404)
    return send_file(f, mimetype="application/vnd.android.package-archive",
                     as_attachment=True, download_name="Campagnes.apk")


def _budget(f: dict) -> dict:
    quand, etat = _budgets.get(f["id"], (0, None))
    if etat is None or time.time() - quand > (900 if etat["connu"] else 60):
        etat = F.etat_en_ligne(f, 1)
        _budgets[f["id"]] = (time.time(), etat)
    return etat


@app.get("/api/campagnes")
def campagnes():
    return jsonify([{"id": f["id"], "nom": f["nom"], "url": f["url"], "sources": f["sources_autorisees"],
                     "reste": e.get("reste"), "total": e.get("total"), "arret": F.raison_d_arret(f, e), "auto": contentrewards.connecte(),
                     "regles": f["consignes"] + [f"Interdit : {x}" for x in f.get("interdits", [])], "a_lire": f.get("a_lire", []),
                     "audience": f.get("audience"), "vues_min": f.get("vues_min"), "sans_video": bool(f.get("auto") and not f["videos"]),
                     "a_coller": bool(f.get("a_coller")), "collees": bool(F.regles(f["id"]))}
                    for f in E.toutes() if f.get("active", True) or f.get("auto")      # rejointe mais inutilisable : on dit pourquoi
                    for e in [_budget(f) if f.get("active", True) and not f.get("fermee") else {}]])


@app.get("/api/decouverte")
def decouverte():
    """Les campagnes a rejoindre. Ouvrir l'onglet suffit a reperer celles qui viennent de l'etre."""
    return jsonify(recherche=_actualiser(doux=True), propositions=D.propositions(), quand=D.lire()["quand"])


_dernier = [0.0]
_actif = threading.Event()


@app.post("/api/regles/<nom>")
def regles(nom: str):
    """Les regles copiees depuis la page de la campagne, relues aussitot."""
    f, texte = E.fiche(nom), str((request.get_json(silent=True) or {}).get("texte", "")).strip()
    if not f:
        return jsonify(erreur="Campagne inconnue."), 404
    if not 40 <= len(texte) <= 60_000:
        return jsonify(erreur="Ce texte est trop court ou trop long pour être des règles."), 400
    F.AUTO.mkdir(parents=True, exist_ok=True)
    E.ecrire_texte(F.AUTO / f"{nom}.txt", texte)
    (F.AUTO / f"page-{f['url'].rsplit('/', 1)[-1]}.txt").unlink(missing_ok=True)     # le texte colle remplace celui de l'appli
    if not f.get("auto"):                       # fiche faite a la main : seuls les liens servent
        preparer()
        return jsonify(ok=True, videos=len(contentrewards.liens_du_brief(f, {})))
    _dernier[0] = 0
    return jsonify(ok=True, recherche=_actualiser())


@app.post("/api/rejointe")
def rejointe():
    """L'appli Android, a l'inscription : le texte et les liens de la page, vus avec ton compte."""
    d = request.get_json(silent=True) or {}
    page, texte = str(d.get("page", "")), str(d.get("texte", "")).strip()
    if not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", page) or not 40 <= len(texte) <= 60_000:
        return jsonify(erreur="Page de campagne illisible."), 400
    main = next((f for f in E.toutes() if not f.get("auto") and f["url"].endswith(page)), None)
    F.AUTO.mkdir(parents=True, exist_ok=True)
    E.ecrire_texte(F.AUTO / f"{main['id'] if main else 'page-' + page}.txt", texte)
    if main:
        preparer()
    _dernier[0] = 0
    return jsonify(ok=True, recherche=_actualiser())


@app.get("/api/gains")
def gains():
    d = GA.lire()
    if (GA.utile() or not (d["etat"] or d["erreur"])) and time.time() - _releve[0] > 600:
        _releve[0] = time.time()
        threading.Thread(target=GA.relever, daemon=True).start()
    return jsonify(etat=d["etat"], quand=d["quand"], erreur=d["erreur"])


_releve = [0.0]


@app.post("/api/reglages")
def reglages():
    auto = (request.get_json(silent=True) or {}).get("auto")
    if not isinstance(auto, bool):
        return jsonify(erreur="Réglage inconnu."), 400
    CT.regler(auto)
    if auto:                                    # ceux qui attendaient un OK
        threading.Thread(target=CT.passer, daemon=True).start()
    return jsonify(ok=True)


def _actualiser(doux: bool = False) -> bool:
    """Vrai pendant la recherche. Au plus une par minute, sans bloquer l'appli."""
    with _verrou:
        if _actif.is_set() or time.time() - _dernier[0] < 60:
            return _actif.is_set()
        _dernier[0] = time.time()
        _actif.set()

    def tache():
        try:
            D.actualiser(lambda t: print(t, flush=True), vieux=12 * 3600, doux=doux)
            preparer()                          # une campagne vient peut-etre d'etre rejointe
        except Exception as e:                  # noqa: BLE001 (le serveur doit survivre)
            print(f"{type(e).__name__} : {e}", flush=True)
        finally:
            _actif.clear()
    threading.Thread(target=tache, daemon=True).start()
    return True


@app.get("/api/etat")
def etat():
    clips = []
    for _, d in E.index():
        f = E.fiche(d["campagne"])
        for c in d["clips"]:
            clips.append({**{k: c.get(k) for k in ("jeton", "titre", "etat", "duree", "a_verifier",
                                                   "textes", "legendes", "maj", "posts", "motif")},
                          "campagne": f["nom"] if f else d["campagne"], "url": f["url"] if f else None,
                          "source": d.get("titre_source"), "genere": d["genere"]})
    with _verrou:
        t = {**_travail, "attente": travaux.qsize()}
    if t.pop("faits", 0) and not any(c["etat"] == "a_valider" for c in clips):
        t.pop("resultat", None)                 # « 2 clips a valider » : ils ont deja leur reponse
    return jsonify(clips=clips, travail=t, auto=CT.automatique())


@app.get("/api/attente")
def attente():
    """Lu en arriere-plan par l'appli, pour la notification."""
    if CT.automatique():
        return jsonify([])
    return jsonify([c["jeton"] for _, d in E.index() for c in d["clips"] if c["etat"] == "a_valider"])


# ------------------------------------------------------------------ actions
@app.post("/api/lien")
def lien():
    d = request.get_json(silent=True) or {}
    url = str(d.get("lien", "")).strip()
    possibles = [f for f in E.fiches() if F.source_autorisee(f, url)]
    if d.get("campagne"):
        possibles = [f for f in possibles if f["id"] == d["campagne"]]
    if not possibles:
        return jsonify(erreur="Ce lien ne vient d'aucune de tes campagnes actives."), 400
    if len(possibles) > 1:
        return jsonify(choix=[{"id": f["id"], "nom": f["nom"]} for f in possibles])
    ajouter(possibles[0]["id"], url)
    return jsonify(ok=True)


@app.post("/api/clip/<jeton>")
def decider(jeton: str):
    if not E.changer(jeton, str((request.get_json(silent=True) or {}).get("etat"))):
        return jsonify(erreur="Déjà traité, ou remplacé par un nouveau clip."), 409
    return jsonify(ok=True)


@app.get("/video/<jeton>/<quoi>")
def video(jeton: str, quoi: str):
    t = E.trouver(jeton)
    if not t or quoi not in ("apercu", "image", "original"):
        abort(404)
    source = t[0].parent / t[2]["fichier"]
    if not source.exists():
        abort(404)
    if quoi == "original":
        return send_file(source, conditional=True, as_attachment=True,
                         download_name=f"{t[1]['campagne']}_{jeton}.mp4")
    return send_file(leger(source, quoi), conditional=True, max_age=0)


def leger(source: Path, quoi: str) -> Path:
    """Apercu de quelques Mo et image d'attente, faits une fois."""
    dst = source.with_name(source.stem + (".apercu.mp4" if quoi == "apercu" else ".jpg"))
    with _rendu:
        if not dst.exists() or dst.stat().st_mtime < source.stat().st_mtime:
            tmp = dst.with_name("tmp_" + dst.name)
            opts = (["-vf", "scale=-2:960", "-c:v", "libx264", "-preset", "veryfast", "-b:v", "1500k",
                     "-maxrate", "1800k", "-bufsize", "3000k", "-pix_fmt", "yuv420p", "-c:a", "aac",
                     "-b:a", "128k", "-movflags", "+faststart"] if quoi == "apercu"
                    else ["-frames:v", "1", "-vf", "scale=-2:960", "-q:v", "4"])
            avant = ["-ss", "1"] if quoi == "image" else []
            subprocess.run(["ffmpeg", "-y", "-v", "error", *avant, "-i", str(source), *opts, str(tmp)], check=True)
            tmp.replace(dst)
    return dst


# ------------------------------------------------------------------ travail de fond
def _dire(**k) -> None:
    with _verrou:
        _travail.update(k)


def _file() -> list[dict]:
    """Les videos a traiter, sur le disque : une mise a jour ou une coupure de courant ne perd rien."""
    try:
        return json.loads((E.DOSSIER / "file.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _garder_file(file: list[dict]) -> None:
    E.DOSSIER.mkdir(parents=True, exist_ok=True)
    E.ecrire(E.DOSSIER / "file.json", file)


def ajouter(campagne: str, url: str) -> None:
    """Une video deja en cours ou en attente n'est pas faite deux fois."""
    with _verrou:
        file = _file()
        if any(t["lien"] == url and t["campagne"] == campagne for t in file):
            return
        _garder_file(file + [{"campagne": campagne, "lien": url, "essais": 0}])
    travaux.put((campagne, url))


def reprendre() -> None:
    """Au demarrage : ce qui n'etait pas fini. Trois fois au plus, si c'est la video qui fait tout tomber."""
    with _verrou:
        file = [{**t, "essais": t["essais"] + 1} for t in _file() if t["essais"] < 3]
        _garder_file(file)
    for t in file:
        travaux.put((t["campagne"], t["lien"]))


def _lancer() -> None:
    p = subprocess.Popen([sys.executable, "youtube/soir.py", "--approvisionner"], cwd=ICI.parent)
    threading.Thread(target=p.wait, daemon=True).start()


def preparer() -> bool:
    """Plus aucun clip : on n'attend pas 9 h le lendemain. Au plus toutes les 3 heures,
    ou des que les campagnes ou leurs regles changent."""
    if any(c["etat"] in ("a_valider", "accepte") for _, d in E.index() for c in d["clips"]):
        return False
    vu = [[f["id"], len(f.get("videos", [])), (r := F.AUTO / f"{f['id']}.txt").exists() and r.stat().st_mtime] for f in E.fiches()]
    p = E.DOSSIER / "preparation.json"
    with _verrou:
        if _file():
            return False
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if d["vu"] == vu and time.time() - d["quand"] < 3 * 3600:
                return False
        except (OSError, ValueError, KeyError):
            pass
        E.DOSSIER.mkdir(parents=True, exist_ok=True)
        E.ecrire(p, {"vu": vu, "quand": time.time()})
    _lancer()
    return True


def menage() -> None:
    limite = time.time() - GARDE_JOURS * 86400
    for f in E.DOSSIER.glob("*/src/*.part*"):   # telechargements abandonnes
        if f.stat().st_mtime < time.time() - 3 * 86400:
            f.unlink()
    for p, d in E.index():
        for c in d["clips"]:
            if c["etat"] in ("refuse", "soumis", "a_voir"):
                for f in p.parent.glob(f"{Path(c['fichier']).stem}.*"):
                    if f.stat().st_mtime < limite:
                        f.unlink()


def un_travail(campagne: str, url: str) -> None:
    with _verrou:
        _travail.clear()
    _dire(etape="Démarrage", debut=time.time())
    try:
        d = CR.creer(campagne, url, suivi=lambda etape: _dire(etape=etape))
        dossier = CR.MEDIA / campagne
        CR.S.oublier(url, dossier / "src")      # 700 Mo par match : la carte du Pi est petite
        _dire(etape="Préparation de l'aperçu")
        for c in d["clips"]:
            for quoi in ("apercu", "image"):
                leger(dossier / c["fichier"], quoi)
        n = len(d["clips"])
        fin = {"resultat": f"{n} clip{'s' if n > 1 else ''} à valider" if n else
               "Aucun moment ne respecte les règles de la campagne. Essaie une autre vidéo."}
        fin["faits"] = n
        if n and CT.automatique():
            _dire(etape="Dernier contrôle des clips")
            CT.passer(lambda t: print(t, flush=True))
        menage()
    except Exception as e:                      # noqa: BLE001 (le serveur doit survivre)
        print(f"{type(e).__name__} : {e}", flush=True)
        fin = {"erreur": str(e)[:300]}
    with _verrou:
        _travail.clear()
        _travail.update(fin, lien=url, fini=time.time())


def suivant() -> None:
    t = travaux.get()
    un_travail(*t)
    with _verrou:
        _garder_file([x for x in _file() if (x["campagne"], x["lien"]) != t])


def travailler() -> None:
    while True:
        suivant()


def _ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))        # rien n'est envoye : sert a lire l'adresse locale
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def main() -> int:
    if not shutil.which("ffmpeg"):
        print("ffmpeg est absent")
        return 1
    reprendre()
    threading.Thread(target=travailler, daemon=True).start()
    threading.Timer(60, preparer).start()

    def releves():                              # le total de chaque jour : sans lui, pas de gain par semaine
        while True:
            if GA.utile():                      # le plus souvent juste apres un post, avec le meme acces
                GA.relever()
            time.sleep(180)
    threading.Thread(target=releves, daemon=True).start()
    print(f"Appli prete sur http://{_ip()}:{PORT}", flush=True)
    app.run(host="0.0.0.0", port=PORT, threaded=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
