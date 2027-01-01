"""Echanges avec GitHub : deposer une video source, lancer le rendu, recuperer les clips.

Sert depuis le PC aujourd'hui, et depuis l'Orange Pi ensuite.

    python clipper/github_io.py envoyer <lien YouTube> [--n 8] [--sans-cache]
    python clipper/github_io.py suivre <id>
    python clipper/github_io.py recuperer <id>

Le telechargement se fait ICI, depuis l'adresse de la maison : YouTube bloque les
serveurs de GitHub. GitHub ne fait que la transcription et le rendu.

Acces : variable GITHUB_TOKEN (jeton a portee limitee a ce depot, pour l'Orange Pi),
sinon l'acces deja enregistre par Git sur la machine (PC).
"""
from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import clipper as C  # noqa: E402  (dossiers du projet)

DEPOT = os.environ.get("GITHUB_REPO", "kevrps22/auto_YT")
API = f"https://api.github.com/repos/{DEPOT}"
WORKFLOW = "clipper.yml"
BRANCHE = "main"


def jeton() -> str:
    tok = os.environ.get("GITHUB_TOKEN")
    if tok:
        return tok
    r = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                       capture_output=True, text=True, timeout=30)
    tok = dict(l.split("=", 1) for l in r.stdout.splitlines() if "=" in l).get("password")
    if not tok:
        raise RuntimeError("Aucun acces GitHub : definis GITHUB_TOKEN.")
    return tok


def _h(extra: dict | None = None) -> dict:
    return {"Authorization": f"Bearer {jeton()}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", **(extra or {})}


def _api(methode: str, chemin: str, **kw) -> requests.Response:
    r = requests.request(methode, chemin if chemin.startswith("http") else API + chemin,
                         headers=_h(kw.pop("headers", None)), timeout=kw.pop("timeout", 60), **kw)
    if r.status_code >= 400 and r.status_code != 404:
        raise RuntimeError(f"GitHub {methode} {chemin} -> {r.status_code} : {r.text[:300]}")
    return r


def insister(faire, essais: int = 10):
    """Recommence apres une coupure du Wi-Fi. Reserve aux etapes rejouables sans doublon."""
    for essai in range(1, essais + 1):
        try:
            return faire()
        except requests.RequestException as e:
            if essai == essais:
                raise
            print(f"  coupure ({type(e).__name__}), reprise {essai}/{essais - 1}", flush=True)
            time.sleep(min(60, 10 * essai))


def release(vid: str, titre: str = "") -> dict:
    tag = f"clipper-{vid}"
    r = _api("GET", f"/releases/tags/{tag}")
    if r.status_code == 200:
        return r.json()
    return _api("POST", "/releases", json={
        "tag_name": tag, "target_commitish": BRANCHE, "name": f"Clipper · {titre or vid}",
        "body": "Source et clips generes par le workflow Clipper. Ne rien publier d'ici : "
                "c'est l'Orange Pi qui publie, depuis la maison."}).json()


# Au-dela de cette taille, GitHub a renvoye une erreur 500 « Error saving asset »
# APRES dix minutes de transfert. On decoupe donc, et une tranche ratee se refait
# seule sans tout reprendre. Le workflow recolle les tranches avec `cat`.
TRANCHE_MAX = 100 * 1024 * 1024


class _Tranche:
    """Portion de fichier lue par morceaux, avec avancement. La taille est exposee
    pour que requests envoie un Content-Length, exige par GitHub."""

    def __init__(self, chemin: Path, debut: int, longueur: int, etiquette: str = ""):
        self.f = chemin.open("rb")
        self.f.seek(debut)
        self.taille = self.reste = longueur
        self.lu, self.palier, self.t0, self.etiquette = 0, 20, time.time(), etiquette

    def __len__(self) -> int:
        return self.taille

    def read(self, n: int = -1) -> bytes:
        if self.reste <= 0:
            return b""
        bloc = self.f.read(min(n if n and n > 0 else 1 << 20, self.reste))
        self.reste -= len(bloc)
        self.lu += len(bloc)
        pct = 100 * self.lu // max(1, self.taille)
        if pct >= self.palier:
            self.palier = (pct // 20 + 1) * 20
            debit = self.lu / 1e6 / max(0.1, time.time() - self.t0)
            print(f"    {self.etiquette}{pct:3d} %  ({debit:.1f} Mo/s)", flush=True)
        return bloc

    def close(self) -> None:
        self.f.close()


def _assets(rel: dict) -> list[dict]:
    """Tous les fichiers de la release, y compris ceux d'un envoi INTERROMPU : ils y
    restent a l'etat "starter", absents de rel["assets"], et bloquent le meme nom."""
    return _api("GET", f"/releases/{rel['id']}/assets", params={"per_page": 100}).json()


def _supprimer(rel: dict, nom: str) -> None:
    for a in _assets(rel):
        if a["name"] == nom:
            _api("DELETE", f"/releases/assets/{a['id']}")


def _envoyer(rel: dict, nom: str, fichier: Path, debut: int, longueur: int,
             etiquette: str = "") -> None:
    for essai in range(1, 9):
        corps = _Tranche(fichier, debut, longueur, etiquette)
        try:
            _api("POST", rel["upload_url"].split("{")[0], params={"name": nom}, data=corps,
                 timeout=(30, 300), headers={"Content-Type": "application/octet-stream"})
            return
        except (RuntimeError, requests.RequestException) as e:
            print(f"    echec ({str(e)[:90]}) -> essai {essai}/8", flush=True)
            _supprimer(rel, nom)                      # une tranche incomplete bloquerait le nom
            time.sleep(5 * essai)
        finally:
            corps.close()
    raise RuntimeError(f"Envoi impossible apres 8 essais : {nom}")


def _empreinte(fichier: Path) -> str:
    """Taille + debut + fin du fichier : suffit a distinguer deux telechargements."""
    import hashlib
    h, taille = hashlib.sha256(), fichier.stat().st_size
    h.update(str(taille).encode())
    with fichier.open("rb") as f:
        h.update(f.read(1 << 20))
        f.seek(max(0, taille - (1 << 20)))
        h.update(f.read())
    return h.hexdigest()[:12]


def deposer(rel: dict, fichier: Path) -> None:
    taille = fichier.stat().st_size
    if taille <= TRANCHE_MAX:
        _supprimer(rel, fichier.name)
        print(f"  envoi {fichier.name} ({taille / 1e6:.0f} Mo)...", flush=True)
        t0 = time.time()
        _envoyer(rel, fichier.name, fichier, 0, taille)
        print(f"  envoye en {time.time() - t0:.0f} s", flush=True)
        return
    n = -(-taille // TRANCHE_MAX)
    # Le 17/10, une Laporte retelechargee a ete recollee avec les tranches d'un
    # telechargement precedent, de meme taille mais d'octets differents : video
    # corrompue, rendu en echec. Les tranches deja en ligne ne sont reprises que
    # si elles viennent de CE fichier, reconnu a son empreinte.
    marque = f"{fichier.name}.empreinte-{_empreinte(fichier)}"
    tout = _assets(rel)
    if not any(a["name"] == marque for a in tout):
        for a in tout:
            if a["name"].startswith(f"{fichier.name}.part") or                     a["name"].startswith(f"{fichier.name}.empreinte-"):
                _api("DELETE", f"/releases/assets/{a['id']}")
        _api("POST", rel["upload_url"].split("{")[0], params={"name": marque}, data=b"1",
             headers={"Content-Type": "application/octet-stream"})
        tout = []
    deja = {a["name"]: a for a in tout if a["state"] == "uploaded"}
    print(f"  envoi {fichier.name} ({taille / 1e6:.0f} Mo) en {n} tranches", flush=True)
    t0 = time.time()
    for i in range(n):
        nom = f"{fichier.name}.part{i + 1:02d}"
        longueur = min(TRANCHE_MAX, taille - i * TRANCHE_MAX)
        if deja.get(nom, {}).get("size") == longueur:      # reprise apres un echec
            print(f"    [{i + 1}/{n}] deja envoyee", flush=True)
            continue
        _supprimer(rel, nom)
        _envoyer(rel, nom, fichier, i * TRANCHE_MAX, longueur, f"[{i + 1}/{n}] ")
    _supprimer(rel, fichier.name)                          # l'entier ne doit pas trainer
    print(f"  envoye en {time.time() - t0:.0f} s", flush=True)


@contextlib.contextmanager
def temporaire(fichier: Path, nom: str):
    """Adresse publique d'une video, le temps qu'Instagram la lise ; tout est efface ensuite."""
    tag = f"temporaire-{nom}"
    r = _api("GET", f"/releases/tags/{tag}")
    rel = r.json() if r.status_code == 200 else _api("POST", "/releases", json={
        "tag_name": tag, "target_commitish": BRANCHE, "name": tag, "prerelease": True,
        "body": "Envoi en cours, efface automatiquement."}).json()
    try:
        _supprimer(rel, "clip.mp4")
        _envoyer(rel, "clip.mp4", fichier, 0, fichier.stat().st_size)
        url = f"https://github.com/{DEPOT}/releases/download/{tag}/clip.mp4"
        # l'adresse finale, apres la redirection de GitHub (valable une heure)
        yield requests.head(url, timeout=30, allow_redirects=False).headers.get("Location") or url
    finally:
        for chemin in (f"/releases/{rel['id']}", f"/git/refs/tags/{tag}"):
            try:
                _api("DELETE", chemin)
            except (RuntimeError, requests.RequestException) as e:
                print(f"menage GitHub incomplet : {chemin} ({str(e)[:80]})", flush=True)


# Instant de lancement, par video. Sans lui, suivre() tombait sur un rendu
# PRECEDENT de la meme video — le nouveau met quelques secondes a apparaitre — et
# annoncait l'echec d'hier alors que celui du jour demarrait a peine.
_lance_a: dict[str, str] = {}


def lancer(vid: str, n: int = 4, rechoisir: bool = False) -> None:
    depart = datetime.now(timezone.utc) - timedelta(seconds=60)   # marge d'horloge
    _lance_a[vid] = depart.strftime("%Y-%m-%dT%H:%M:%SZ")
    essais = []

    def demander() -> None:
        # coupure pendant la demande : elle a pu passer quand meme, on ne lance pas deux rendus
        if essais and dernier_run(vid):
            return
        essais.append(1)
        _api("POST", f"/actions/workflows/{WORKFLOW}/dispatches", json={
            "ref": BRANCHE, "inputs": {"video_id": vid, "n": str(n),
                                       "rechoisir": "true" if rechoisir else "false"}})

    insister(demander)
    print(f"Rendu lance sur GitHub pour {vid}.")


def dernier_run(vid: str) -> dict | None:
    runs = _api("GET", f"/actions/workflows/{WORKFLOW}/runs",
                params={"event": "workflow_dispatch", "per_page": 20}).json()
    apres = _lance_a.get(vid)
    for run in runs.get("workflow_runs", []):
        if vid not in (run.get("display_title") or ""):
            continue
        if apres and run["created_at"] < apres:
            continue                       # rendu anterieur au notre : pas le notre
        return run
    return None


def suivre(vid: str, pause: int = 60) -> dict:
    """Attend la fin du dernier rendu de cette video, en affichant l'etape en cours."""
    run, etape_vue = None, None
    for _ in range(10):                               # le run met quelques secondes a apparaitre
        run = insister(lambda: dernier_run(vid))
        if run:
            break
        time.sleep(6)
    if not run:
        raise RuntimeError(f"Aucun rendu trouve pour {vid}.")
    print(f"Suivi : {run['html_url']}")
    while True:
        try:
            run = _api("GET", f"/actions/runs/{run['id']}").json()
            jobs = _api("GET", f"/actions/runs/{run['id']}/jobs").json().get("jobs", [])
        except (requests.RequestException, RuntimeError) as e:
            # une coupure reseau d'une seconde ne doit pas perdre un rendu d'une heure
            print(f"  reseau indisponible ({type(e).__name__}), nouvel essai", flush=True)
            time.sleep(pause)
            continue
        en_cours = [s["name"] for j in jobs for s in j.get("steps", []) if s["status"] == "in_progress"]
        etape = en_cours[0] if en_cours else run["status"]
        if etape != etape_vue:
            print(f"  {datetime.now():%H:%M}  {etape}", flush=True)
            etape_vue = etape
        if run["status"] == "completed":
            print(f"Termine : {run['conclusion']}")
            return run
        time.sleep(pause)


def recuperer(vid: str, dest: Path | None = None) -> dict:
    return insister(lambda: _recuperer(vid, dest))          # un clip deja complet n'est pas repris


def _recuperer(vid: str, dest: Path | None = None) -> dict:
    dest = dest or C.OUT
    dest.mkdir(parents=True, exist_ok=True)
    rel = _api("GET", f"/releases/tags/clipper-{vid}")
    if rel.status_code == 404:
        raise RuntimeError(f"Pas de release clipper-{vid}.")
    # Les clips ET les fichiers de travail : l'habillage tourne sur le Pi et il lui
    # faut la transcription, les changements de plan et le choix des moments. Sans
    # eux il ne sait ni ou commence l'extrait, ni ce qui s'y dit.
    travail = {f"{vid}.words.json", f"{vid}.scenes.txt", f"{vid}.clips.json"}
    voulus = [a for a in rel.json()["assets"]
              if a["name"] == f"{vid}.json" or a["name"] in travail
              or (a["name"].startswith(f"{vid}_") and a["name"].endswith(".mp4"))]
    # l'index en dernier : c'est lui qui fait entrer les clips en reserve, ils doivent etre complets
    for a in sorted(voulus, key=lambda a: a["name"] == f"{vid}.json"):
        cible = (C.SRC if a["name"] in travail else dest) / a["name"]
        cible.parent.mkdir(parents=True, exist_ok=True)
        if cible.exists() and cible.stat().st_size == a["size"]:
            continue
        with requests.get(a["url"], headers=_h({"Accept": "application/octet-stream"}),
                          stream=True, timeout=120) as r:
            r.raise_for_status()
            with cible.open("wb") as f:
                for bloc in r.iter_content(1 << 20):
                    f.write(bloc)
        print(f"  recupere {a['name']}")
    return json.loads((dest / f"{vid}.json").read_text(encoding="utf-8"))


def envoyer(url: str, n: int = 4, avec_cache: bool = True) -> str:
    import pipeline as P
    P.assurer_ffmpeg()
    src, meta = P.telecharger(url, lambda e, a, d: None)
    print(f"Source : {meta['titre']} ({meta['chaine']}) · {meta['licence']}")
    if "creative" not in (meta.get("licence") or "").lower():
        print("ATTENTION : licence YouTube standard, les clips seront marques NON publiables.")
    rel = insister(lambda: release(meta["id"], meta["titre"]))
    insister(lambda: deposer(rel, src.with_suffix(".info.json")))
    if avec_cache:                                    # une transcription faite sur le PC evite des heures
        for ext in (".words.json", ".scenes.txt"):
            if src.with_suffix(ext).exists():
                insister(lambda: deposer(rel, src.with_suffix(ext)))
    insister(lambda: deposer(rel, src))
    lancer(meta["id"], n)
    return meta["id"]


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    cmd, arg = sys.argv[1], sys.argv[2]
    n = int(sys.argv[sys.argv.index("--n") + 1]) if "--n" in sys.argv else 4
    if cmd == "envoyer":
        vid = envoyer(arg, n, "--sans-cache" not in sys.argv)
        run = suivre(vid)
        if run["conclusion"] == "success":
            index = recuperer(vid)
            print(f"{len(index['clips'])} clips dans media/out")
    elif cmd == "suivre":
        suivre(arg)
    elif cmd == "recuperer":
        index = recuperer(arg)
        print(f"{len(index['clips'])} clips dans media/out")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
