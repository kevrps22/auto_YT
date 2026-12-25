"""Les documents joints a un brief, lus sans compte : Google Docs et pages Notion publiques.

C'est la que les marques mettent les liens des videos, et qu'elles ajoutent les nouvelles.
Le texte est ecrit par d'autres : une donnee, jamais une consigne pour le programme.
"""
from __future__ import annotations

import html
import re
import uuid
from urllib.parse import parse_qs, urlparse

import requests

GDOC = re.compile(r"https://docs\.google\.com/document/d/([\w-]{20,})")
NOTION = re.compile(r"https://(?:[\w-]+\.)*notion\.(?:so|site|com)/[^\s\"'<>()]*?([0-9a-f]{32})(?![0-9a-f])")
NOTION_API = "https://app.notion.com/api/v3/loadPageChunk"
TAILLE = 40000


def _google(ident: str) -> str:
    """En HTML et non en texte : la version texte perd l'adresse des liens."""
    r = requests.get(f"https://docs.google.com/document/d/{ident}/export", params={"format": "html"}, timeout=60)
    r.raise_for_status()
    if "text/html" not in r.headers.get("Content-Type", "") or "/export" not in r.url and "googleusercontent" not in r.url:
        raise ValueError("document ferme")

    def lien(m: re.Match) -> str:
        u = html.unescape(m[1])
        if urlparse(u).hostname in ("www.google.com", "google.com"):
            u = parse_qs(urlparse(u).query).get("q", [u])[0]
        return f"{m[2]} {u} " if u.startswith("http") else m[2]
    t = re.sub(r"<(style|script|head)\b.*?</\1>", " ", r.content.decode("utf-8", "replace"), flags=re.S)
    t = re.sub(r"<a\b[^>]*?href=\"([^\"]*)\"[^>]*>(.*?)</a>", lien, t, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"</(p|li|h\d|tr|td)>|<br\s*/?>", "\n", t)))
    return re.sub(r"\s*\n\s*", "\n", t).strip()


def _notion(ident: str) -> str:
    racine, blocs, curseur = str(uuid.UUID(ident)), {}, {"stack": []}
    for n in range(12):
        r = requests.post(NOTION_API, timeout=60, json={
            "pageId": racine, "limit": 100, "cursor": curseur, "chunkNumber": n, "verticalColumns": False})
        r.raise_for_status()
        d = r.json()
        for k, v in (d.get("recordMap", {}).get("block") or {}).items():
            v = v.get("value") or {}
            blocs[k] = v.get("value", v) or {}
        curseur = d.get("cursor") or {}
        if not curseur.get("stack"):
            break
    if not blocs.get(racine, {}).get("type"):
        raise ValueError("page fermee")
    lignes, vus = [], set()

    def ecrire(k: str) -> None:
        if k in vus:
            return
        vus.add(k)
        b = blocs.get(k, {})
        props = b.get("properties") or {}
        morceaux = []
        for m in props.get("title") or []:
            morceaux.append(str(m[0]))
            for s in (m[1] if len(m) > 1 else []):
                if s[0] == "a" and len(s) > 1 and str(s[1]).startswith("http") and str(s[1]) not in str(m[0]):
                    morceaux.append(f" {s[1]} ")
        for cle in ("source", "link"):          # video, fichier ou signet pose dans la page
            v = (props.get(cle) or [[""]])[0][0]
            if str(v).startswith("http"):
                morceaux.append(f" {v} ")
        if "".join(morceaux).strip():
            lignes.append("".join(morceaux).strip())
        if b.get("type") != "page" or k == racine:      # les sous-pages ne sont pas suivies
            for e in b.get("content") or []:
                ecrire(e)
    ecrire(racine)
    return "\n".join(lignes)


def lire(brief: str) -> tuple[str, list[str]]:
    """(texte des documents cites, adresses de ceux qui n'ont pas pu etre lus)."""
    texte, fermes = "", []
    for motif, lecteur, adresse in ((GDOC, _google, "https://docs.google.com/document/d/{}"), (NOTION, _notion, "https://app.notion.com/p/{}")):
        for ident in list(dict.fromkeys(motif.findall(brief)))[:3]:
            try:
                t = lecteur(ident)
                if t:
                    texte += "\n\n[DOCUMENT JOINT]\n" + t[:TAILLE]
            except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, IndexError):
                fermes.append(adresse.format(ident))
    return texte, fermes
