"""Acces a Content Rewards : lire ses campagnes, soumettre ses propres posts.

    python campagnes/contentrewards.py --connexion    a faire une fois, puis tous les 90 jours
    python campagnes/contentrewards.py --verifier     lecture seule

Le mot de passe se tape sur leur site, jamais ici. L'acces est garde dans
contentrewards.json (hors de Git). Leur jeton de renouvellement ne sert qu'UNE
fois : un seul appareil, et un seul programme a la fois, doit utiliser ce fichier.
Documentation : https://docs.contentrewards.com/api-reference/mcp.md
"""
from __future__ import annotations

import base64
import fcntl
import hashlib
import html
import json
import os
import re
import secrets
import select
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import requests

import fiche as F

RACINE = Path(__file__).resolve().parent.parent
ACCES = RACINE / "contentrewards.json"
AUTH = "https://id.contentrewards.com/oauth2"
ESSAI = "https://id.contentrewards.com/.well-known/oauth-authorization-server"     # leger, sans effet
MCP = "https://mcp.contentrewards.com/mcp"
VERSION = "2025-06-18"
ECRITURE = "my_submissions:write"
PASSAGERES = {"timeout", "service_unavailable", "rate_limited", "internal_error"}
DEFINITIVES = {"permission_denied", "insufficient_scope", "submissions_on_hold", "budget_exhausted",
               "resource_missing", "context_not_allowed"}


class Deconnecte(RuntimeError):
    """Il faut refaire --connexion."""


class Refus(RuntimeError):
    def __init__(self, code: str, detail: str):
        super().__init__(f"{detail or code}")
        self.code = code


class Perime(Refus):
    pass


def connecte() -> bool:
    """Faux aussi quand leur site a coupe l'acces : l'appli le dit, au lieu de laisser croire que tout va bien."""
    try:
        return not json.loads(ACCES.read_text(encoding="utf-8")).get("coupe")
    except (OSError, ValueError, AttributeError):
        return False


def frais() -> bool:
    """Un acces est-il encore valable ? Chaque renouvellement est un risque : ce qui n'est pas
    urgent (gains, liste des campagnes) attend d'en trouver un."""
    try:
        d = json.loads(ACCES.read_text(encoding="utf-8"))
        return bool(d.get("acces")) and time.time() < d.get("expire", 0) - 60
    except (OSError, ValueError, AttributeError, TypeError):
        return False


def _garder(d: dict) -> None:
    tmp = ACCES.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, ACCES)


def _erreur(r: requests.Response) -> Refus:
    try:
        d = r.json()
    except ValueError:
        d = {}
    code = d.get("code") or d.get("error") or ("service_unavailable" if r.status_code >= 500 else str(r.status_code))
    return Refus(code, d.get("detail") or d.get("error_description") or f"erreur {r.status_code}")


def _renouveler(d: dict) -> requests.Response:
    """Un nouvel acces. Le jeton ne sert qu'une fois : le renvoyer plus de quelques secondes apres
    coupe la connexion. Donc on attend que le reseau tienne, puis on laisse a la reponse tout le
    temps d'arriver : sur un mauvais Wi-Fi elle est en retard, pas perdue. Le 30/12, abandonner
    apres 4 secondes pour redemander a coupe l'acces."""
    with requests.Session() as s:
        suite = 0
        for _ in range(12):
            debut = time.time()
            try:
                s.get(ESSAI, timeout=(4, 4))
                suite = suite + 1 if time.time() - debut < 2.5 else 0
            except requests.RequestException:
                suite = 0
            if suite == 2:
                break
            if not suite:
                time.sleep(3)
        else:
            raise requests.ConnectionError("Wi-Fi trop instable pour renouveler la connexion sans la perdre")
        return s.post(f"{AUTH}/token", timeout=(10, 180), data={
            "grant_type": "refresh_token", "refresh_token": d["renouvellement"], "client_id": d["client"],
            "resource": MCP})


class Session:
    def __init__(self):
        self.jeton, self.expire, self.num = "", 0.0, 0

    def _acces(self) -> str:
        if self.jeton and time.time() < self.expire:
            return self.jeton
        if not connecte():
            raise Deconnecte("Content Rewards n'est pas connecte")
        with ACCES.with_suffix(".lock").open("w") as verrou:
            fcntl.flock(verrou, fcntl.LOCK_EX)
            d = json.loads(ACCES.read_text(encoding="utf-8"))      # relu : un autre programme a pu le changer
            if d.get("acces") and time.time() < d.get("expire", 0):     # l'appli et le soir se le partagent
                self.jeton, self.expire = d["acces"], d["expire"]
                return self.jeton
            r = _renouveler(d)
            if r.status_code in (400, 401):
                if _erreur(r).code in ("invalid_grant", "invalid_client"):
                    _garder({**d, "coupe": True})
                raise Deconnecte(f"connexion Content Rewards expiree ({_erreur(r)})")
            if not r.ok:
                raise _erreur(r)
            j = r.json()
            self.jeton, self.expire = j["access_token"], time.time() + min(j.get("expires_in", 600), 600) - 90
            _garder({**d, "renouvellement": j.get("refresh_token") or d["renouvellement"],
                     "acces": self.jeton, "expire": self.expire})
        self._appel("initialize", {"protocolVersion": VERSION, "capabilities": {},
                                   "clientInfo": {"name": "clipper", "version": "1.0"}})
        return self.jeton

    def _appel(self, methode: str, params: dict) -> dict:
        self.num += 1
        entetes = {"Authorization": f"Bearer {self.jeton}", "Accept": "application/json, text/event-stream"}
        if methode != "initialize":
            entetes["MCP-Protocol-Version"] = VERSION
        r = requests.post(MCP, timeout=70, headers=entetes, json={
            "jsonrpc": "2.0", "id": self.num, "method": methode, "params": params})
        if r.status_code == 401:
            raise Perime("401", "acces refuse")
        if not r.ok:
            raise _erreur(r)
        d = r.json()
        if "error" in d:
            raise Refus(str(d["error"].get("code")), str(d["error"].get("message")))
        return d["result"]

    def outil(self, nom: str, but: str, **args) -> dict:
        self._acces()
        try:
            r = self._appel("tools/call", {"name": nom, "arguments": {"intent": but, **args}})
        except Perime:                      # acces partage devenu invalide : on en prend un neuf, une fois
            d = json.loads(ACCES.read_text(encoding="utf-8"))
            if d.get("acces") == self.jeton:
                _garder({**d, "expire": 0})
            self.jeton = ""
            self._acces()
            r = self._appel("tools/call", {"name": nom, "arguments": {"intent": but, **args}})
        texte = next((c.get("text", "") for c in r.get("content", []) if c.get("type") == "text"), "")
        if r.get("isError"):
            try:
                d = json.loads(texte)
            except ValueError:
                d = {}
            raise Refus(d.get("code", "inconnue"), d.get("detail") or texte[:300])
        return r.get("structuredContent") or json.loads(texte)

    def _tout(self, nom: str, but: str, **args) -> list[dict]:
        out, suite = [], {}
        for _ in range(20):
            d = self.outil(nom, but, limit=25, **args, **suite)
            out += d["data"]
            if not d.get("has_more"):
                break
            suite = {"cursor": d["next_cursor"]}
        return out

    def campagnes(self) -> list[dict]:
        return self._tout("list_my_campaigns", "Find the joined campaign that matches my local settings")

    def soumissions(self, campagne: str) -> list[dict]:
        return self._tout("list_my_submissions", "Check my submissions before sending a new one", campaign=campagne)

    def soumettre(self, campagne: str, url: str, cle: str) -> dict:
        return self.outil("create_my_submission", "Submit the post I just published to the campaign I joined",
                          campaign=campagne, url=url, idempotency_key=cle)


def trouver(f: dict, campagnes: list[dict]) -> dict | None:
    """La campagne de la fiche parmi celles que le compte a rejointes : son numero, sinon son nom."""
    if f.get("cmp"):
        return next((c for c in campagnes if c["id"] == f["cmp"]), None)
    nom = lambda t: " ".join(t.casefold().split())
    c = [c for c in campagnes if nom(c["name"]) == nom(f["nom"])]
    return c[0] if len(c) == 1 else None


def liens_du_brief(f: dict, campagne: dict) -> list[str]:
    """Les videos fournies, dans l'ordre du brief (les nouvelles d'abord). Le brief est
    un texte ecrit par d'autres : on n'en tire que des liens vers les sites de la fiche."""
    texte, out = html.unescape(campagne.get("description") or "") + "\n" + F.regles(f["id"]), []
    for l in re.findall(r"https://(?:(?!https://)[^\s\"'<>()\[\]\\])+", texte):    # parfois colles l'un a l'autre
        l = l.rstrip(".,;")
        if F.source_autorisee(f, l) and l not in out:
            out.append(l)
    return out


# ------------------------------------------------------------------ connexion
class _Retour(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.recu = self.path
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("C'est bon, tu peux fermer cette page.".encode())

    def log_message(self, *_):
        pass


def _attendre(serveur: HTTPServer, etat: str) -> str:
    """Le code, recu tout seul (meme machine) ou recolle a la main (Pi sans ecran)."""
    fin, sources = time.time() + 600, [serveur, sys.stdin]
    while time.time() < fin:
        for s in select.select(sources, [], [], 5)[0]:
            if s is serveur:
                serveur.recu = ""
                serveur.handle_request()
                adresse = serveur.recu
            else:
                adresse = sys.stdin.readline()
                if not adresse:
                    sources.remove(sys.stdin)
            q = {k: v[0] for k, v in parse_qs(urlparse(adresse.strip()).query).items()}
            if q.get("state") == etat and q.get("error"):
                raise RuntimeError(f"connexion refusee : {q.get('error_description', q['error'])}")
            if q.get("state") == etat and q.get("code"):
                return q["code"]
            if adresse.strip() and s is not serveur:
                print("Ce n'est pas la bonne adresse. Colle celle qui commence par http://127.0.0.1")
    raise RuntimeError("pas de reponse en 10 minutes : relance la connexion")


def connexion() -> None:
    serveur = HTTPServer(("127.0.0.1", 0), _Retour)
    serveur.timeout = 5
    retour = f"http://127.0.0.1:{serveur.server_port}/retour"
    r = requests.post(f"{AUTH}/register", timeout=40, json={
        "client_name": "Clipper (mes posts)", "redirect_uris": [retour],
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "token_endpoint_auth_method": "none"})
    if not r.ok:
        raise _erreur(r)
    client, verif, etat = r.json()["client_id"], secrets.token_urlsafe(64), secrets.token_urlsafe(24)
    defi = base64.urlsafe_b64encode(hashlib.sha256(verif.encode()).digest()).rstrip(b"=").decode()
    print("\n1. Ouvre ce lien et connecte-toi :\n\n" + f"{AUTH}/authorize?" + urlencode({
        "response_type": "code", "client_id": client, "redirect_uri": retour, "code_challenge": defi,
        "code_challenge_method": "S256", "state": etat, "resource": MCP}))
    print("\n2. Choisis « Read and write » (lecture et ecriture) et accepte."
          "\n3. Si la page suivante ne s'ouvre pas, c'est normal : copie son adresse"
          "\n   (http://127.0.0.1...) et colle-la ici en moins d'une minute, puis Entree.\n", flush=True)
    code = _attendre(serveur, etat)
    r = requests.post(f"{AUTH}/token", timeout=40, data={
        "grant_type": "authorization_code", "code": code, "client_id": client, "redirect_uri": retour,
        "code_verifier": verif, "resource": MCP})
    if not r.ok:
        raise _erreur(r)
    j = r.json()
    if ECRITURE not in j.get("scope", ECRITURE).split():
        requests.post(f"{AUTH}/revoke", timeout=40, data={"token": j["refresh_token"], "client_id": client})
        raise RuntimeError("acces en lecture seule : recommence et choisis « Read and write »")
    _garder({"client": client, "renouvellement": j["refresh_token"], "depuis": time.strftime("%Y-%m-%d")})
    print("Connecte.")


def verifier() -> None:
    import etat as E
    s = Session()
    mes = s.campagnes()
    for f in E.fiches():
        c = trouver(f, mes)
        if not c:
            print(f"{f['nom']} : introuvable parmi tes campagnes rejointes")
            continue
        envois = s.soumissions(c["id"])
        print(f"{f['nom']} : {c['status']}, {len(liens_du_brief(f, c))} video(s) dans le brief, "
              f"{sum(e['status'] == 'approved' for e in envois)} clip(s) accepte(s) sur {len(envois)} soumis")


def main() -> int:
    if not {"--connexion", "--verifier"} & set(sys.argv):
        print(__doc__)
        return 2
    try:
        if "--connexion" in sys.argv:
            connexion()
        verifier()
        return 0
    except (RuntimeError, requests.RequestException) as e:
        print(f"ERREUR : {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
