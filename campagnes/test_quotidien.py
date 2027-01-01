"""python campagnes/test_quotidien.py   (tout est simule : rien n'est publie, soumis ni telecharge)"""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quotidien as Q
from quotidien import CR, E, F, SRC

import appli as A

OUVERTE = {"connu": True, "ouverte": True, "reste": 5000.0, "total": 10000.0}
CMP = {"id": "cmp_1", "name": "NBA  France", "status": "active", "description": ""}


class FausseSession:
    """Joue Content Rewards. `reponses` : une exception par appel, ou None pour accepter."""
    def __init__(self, reponses=(), envois=()):
        self.reponses, self.envois, self.appels, self.camps = list(reponses), list(envois), [], [CMP]

    def campagnes(self):
        return self.camps

    def soumissions(self, _):
        return self.envois

    def soumettre(self, campagne, url, cle):
        self.appels.append((campagne, url, cle))
        r = self.reponses.pop(0) if self.reponses else None
        if r:
            raise r


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.lignes, self.postes, self.session = [], [], FausseSession()
        self.erreurs, self.relus, self.document = {}, [], ""
        (t / "c" / "nba-france").mkdir(parents=True)
        def poster(p):
            def f(fiche, clip):
                if p in self.erreurs:
                    raise self.erreurs[p]
                self.postes.append(p)
                return {"url": f"https://{p}/{clip['jeton']}", "quand": time.time()}
            return f
        for c in (mock.patch.object(E, "DOSSIER", t / "c"), mock.patch.object(Q.S, "JOURNAL", t / "publies.json"),
                  mock.patch.object(Q, "trace", self.lignes.append), mock.patch.object(Q.S, "attendre_reseau", lambda: True),
                  mock.patch.object(F, "etat_en_ligne", lambda f, pause=0: OUVERTE), mock.patch.object(CR, "connecte", lambda: True),
                  mock.patch.object(CR, "Session", lambda: self.session), mock.patch.object(Q.I, "actif", lambda: True),
                  mock.patch.object(Q, "POSTEURS", {p: poster(p) for p in ("youtube", "instagram")}),
                  mock.patch.object(Q.time, "sleep", lambda s: None)):
            c.start()
            self.addCleanup(c.stop)
        for c in (mock.patch.object(F, "AUTO", t / "auto"), mock.patch.object(Q.D, "actualiser", lambda *a, **k: None),
                  mock.patch.object(Q.CT, "passer", lambda trace: self.relus.append(1)), mock.patch.object(Q.DOC, "lire", lambda t: (self.document, []))):
            c.start()
            self.addCleanup(c.stop)
        self.addCleanup(self.tmp.cleanup)

    def clip(self, jeton="aaa", etat="accepte", score=90, **plus):
        d = E.DOSSIER / "nba-france"
        (d / f"{jeton}.mp4").write_bytes(b"x")
        E.ecrire(d / f"{jeton}.json", {"campagne": "nba-france", "source": "l", "genere": "", "clips": [
            {"fichier": f"{jeton}.mp4", "titre": f"Tir {jeton}", "score": score, "jeton": jeton, "etat": etat,
             "legendes": {"youtube": "#ad Tir", "instagram": "#ad Tir"}, **plus}]})

    def lire(self, jeton="aaa"):
        return E.trouver(jeton)[2]


class Publier(Base):
    def test_poste_puis_soumet_partout(self):
        self.clip("bas", score=50), self.clip("top", score=95), self.clip("non", etat="a_valider", score=99)
        Q.publier()
        self.assertEqual(self.postes, ["youtube", "instagram"])
        self.assertEqual([a[:2] for a in self.session.appels], [("cmp_1", "https://youtube/top"), ("cmp_1", "https://instagram/top")])
        self.assertEqual(len({a[2] for a in self.session.appels}), 2)
        self.assertEqual((self.lire("top")["etat"], self.lire("bas")["etat"], self.lire("non")["etat"]), ("soumis", "accepte", "a_valider"))
        self.assertEqual(list(Q.S.journal()), ["campagne_top"])
        Q.publier()                                     # trop tot : 4 h d'ecart
        self.assertEqual(len(self.postes), 2)

    def test_rien_ne_part_si_non_soumissible(self):
        self.clip()
        cas = {"pas connecte": mock.patch.object(CR, "connecte", lambda: False),
               "budget": mock.patch.object(F, "etat_en_ligne", lambda f, pause=0: {**OUVERTE, "reste": 100.0}),
               "page illisible": mock.patch.object(F, "etat_en_ligne", lambda f, pause=0: {"connu": False}),
               "campagne quittee": mock.patch.object(self.session, "camps", []),
               "campagne en pause": mock.patch.object(self.session, "camps", [{**CMP, "status": "paused"}])}
        for nom, c in cas.items():
            with self.subTest(nom), c:
                Q.publier()
                self.assertEqual((self.postes, self.lire()["etat"]), ([], "accepte"))

    def test_sans_ok_ou_en_simulation_rien_ne_part(self):
        self.clip(etat="a_valider")
        Q.publier()
        self.clip("bbb")
        Q.publier(simuler=True)
        self.assertEqual((self.postes, self.session.appels, self.lire("bbb")["etat"]), ([], [], "accepte"))

    def test_une_plateforme_en_panne(self):
        self.clip()
        self.erreurs = {"youtube": RuntimeError("quota")}
        Q.publier()
        self.assertEqual((self.postes, self.lire()["etat"]), (["instagram"], "soumis"))

    def test_tout_en_panne_le_clip_reste_bon(self):
        self.clip()
        self.erreurs = {"youtube": RuntimeError("a"), "instagram": RuntimeError("b")}
        Q.publier()
        self.assertEqual((self.lire()["etat"], Q.S.journal()), ("accepte", {}))

    def test_trop_de_soumissions_en_attente(self):
        self.clip()
        self.session = FausseSession([CR.Refus("conflict", "too many")], [{"status": "pending"}] * 5 + [{"status": "approved"}])
        Q.publier()
        self.assertEqual((self.postes, self.lire()["etat"]), (["youtube"], "a_voir"))    # Instagram n'est pas gache
        self.assertEqual(self.lire()["posts"]["youtube"]["motif"], "too many")
        Q.S.ecrire_journal({})
        self.clip("bbb")
        Q.publier()
        self.assertEqual((len(self.postes), self.lire("bbb")["etat"]), (1, "accepte"))
        self.session.envois = [{"status": "pending"}] * 4                                 # la marque a repondu
        Q.publier()
        self.assertEqual(self.lire("bbb")["etat"], "soumis")

    def test_reprise_apres_coupure(self):
        self.clip(etat="publication", posts={"youtube": {"url": "https://youtube/aaa", "quand": time.time() - 600, "cle": "k", "soumis": False}})
        with mock.patch.object(Q.I, "en_ligne", lambda *_: None):
            Q.reprendre()
        self.assertEqual((self.postes, self.session.appels), ([], [("cmp_1", "https://youtube/aaa", "k")]))
        self.assertEqual(self.lire()["etat"], "soumis")

    def test_coupure_avant_tout_envoi(self):
        self.clip(etat="publication", posts={})
        with mock.patch.object(Q.I, "en_ligne", lambda *_: None), mock.patch.object(Q, "_yt", lambda: None), \
                mock.patch.object(Q, "_yt_en_ligne", lambda *_: None):
            Q.reprendre()
        self.assertEqual(self.lire()["etat"], "accepte")


    def test_meme_titre_qu_un_ancien_post(self):
        """Le 28/12 : l'ancien post du meme titre a ete pris pour le nouveau, et rien n'est parti."""
        yt, i = mock.MagicMock(), {"snippet": {"title": "#ad Tir #Shorts", "publishedAt": "2026-12-27T10:31:00Z", "resourceId": {"videoId": "v"}}}
        yt.playlistItems.return_value.list.return_value.execute.return_value = {"items": [i]}
        self.assertIsNone(Q._yt_en_ligne(yt, "#ad Tir #Shorts", Q._depuis({"genere": "2026-12-28 09:21"})))
        self.assertEqual(Q._yt_en_ligne(yt, "#ad Tir #Shorts", Q._depuis({"genere": "2026-12-27 10:07"}))["url"], "https://youtu.be/v")
        self.assertEqual(Q._depuis({"genere": ""}), 0)
        d = {"data": [{"id": "1", "caption": "#ad Tir", "timestamp": "2026-12-27T10:31:00+0000"}]}
        with mock.patch.multiple(Q.I, _appel=lambda *a, **k: d, jeton=lambda: "j"):
            self.assertIsNone(Q.I.en_ligne("#ad Tir", Q._depuis({"genere": "2026-12-28 09:21"})))
            self.assertTrue(Q.I.en_ligne("#ad Tir"))

    def test_un_trou_de_wifi_ne_coute_pas_le_creneau(self):
        self.clip()
        with mock.patch.object(Q, "_pret", side_effect=[Q.requests.ConnectionError(), ("cmp_1", None)]), mock.patch.object(Q.time, "sleep"):
            Q.publier()
        self.assertEqual(self.lire()["etat"], "soumis")


class Soumettre(Base):
    def essai(self, reponses, envois=(), age=0):
        self.session = FausseSession(reponses, envois)
        return Q.soumettre(self.session, "cmp_1", {"url": "https://youtu.be/abc", "quand": time.time() - age, "cle": "k0"})

    def test_meme_cle_tant_que_ce_n_est_pas_clair(self):
        self.assertEqual(self.essai([CR.Refus("timeout", ""), Q.requests.ConnectionError(), CR.Refus("service_unavailable", "")]), (True, ""))
        self.assertEqual({a[2] for a in self.session.appels}, {"k0"})

    def test_nouvelle_cle_apres_un_refus(self):
        self.assertTrue(self.essai([CR.Refus("invalid_request", "post introuvable")])[0])
        self.assertEqual(len({a[2] for a in self.session.appels}), 2)
        self.assertEqual(self.essai([CR.Refus("invalid_request", "non")] * 9), (False, "non"))
        self.assertEqual(len(self.session.appels), 5)

    def test_deja_soumis(self):
        self.assertTrue(self.essai([CR.Refus("conflict", "deja")], [{"status": "pending", "post": {"url": "https://www.youtube.com/shorts/abc"}}])[0])

    def test_abandons(self):
        self.assertEqual(self.essai([CR.Refus("permission_denied", "ferme")]), (False, "ferme"))
        self.assertFalse(self.essai([], age=28 * 60)[0])
        self.assertEqual(self.session.appels, [])


class Videos(Base):
    def test_une_seule_video_par_match(self):
        infos = {"h1": ("A", 600.3, 1920), "v1": ("A", 600.3, 608), "h2": ("B", 500, 1920), "v2": ("B", 500, 608), "v3": ("C", 10, 608), "h3": ("C", 10, 1920)}
        f = {**F.charger("nba-france"), "videos": list(infos), "videos_exclues": ["h3"]}
        with mock.patch.object(SRC, "apercu", lambda l: dict(zip(("titre", "duree", "l", "h"), (*infos[l], 1080)))):
            self.assertEqual(Q.restantes(f), ["v1", "v2"])
            E.ecrire(E.DOSSIER / "nba-france" / f"{SRC.cle('h1')}.json", {})     # deja fait en horizontal
            self.assertEqual(Q.restantes(f), ["v2"])
            Q._garder(f, {**Q._videos(f), "echecs": {SRC.cle("v2"): 3}})
            self.assertEqual(Q.restantes(f), [])

    def test_brief(self):
        f, a, b = F.charger("nba-france"), "https://clipro.tv/player?publishJobID=a1=", "https://clipro.tv/player?publishJobID=b2="
        d = f"Highlights {a}{b} <a href=\"{a}\">1</a> [x]({b}) https://pirate.com/clipro.tv https://clipro.tv.pirate.com/x"
        self.assertEqual(CR.liens_du_brief(f, {"description": d}), [a, b])
        self.assertEqual(CR.trouver(f, [CMP])["id"], "cmp_1")
        self.assertIsNone(CR.trouver(f, [CMP, CMP]))

    def test_matin_avec_la_vraie_appli(self):
        from werkzeug.serving import make_server
        def creer(campagne, lien, suivi=print):
            i = {"campagne": campagne, "source": lien, "genere": "", "clips": []}
            E.ecrire(E.DOSSIER / campagne / f"{SRC.cle(lien)}.json", i)
            return i
        serveur = make_server("127.0.0.1", 0, A.app, threaded=True)
        threading.Thread(target=serveur.serve_forever, daemon=True).start()
        threading.Thread(target=A.travailler, daemon=True).start()
        self.addCleanup(serveur.shutdown)
        lien = "https://clipro.tv/player?publishJobID=neuf"
        self.session.camps = [{**CMP, "description": lien}]
        with mock.patch.object(Q, "APPLI", f"http://127.0.0.1:{serveur.server_port}"), mock.patch.object(A.CR, "MEDIA", E.DOSSIER), \
                mock.patch.object(A.CR, "creer", creer), mock.patch.object(Q.time, "sleep", lambda s: threading.Event().wait(0.05)), \
                mock.patch.object(SRC, "apercu", lambda l: {"titre": l[-4:], "duree": 1, "l": 9, "h": 16}):
            Q.approvisionner()
        self.assertTrue((E.DOSSIER / "nba-france" / f"{SRC.cle(lien)}.json").exists(), self.lignes)
        self.assertIn("1 video(s) dans le brief", " ".join(self.lignes))


class Plusieurs(Base):
    def auto(self, nom, **k):
        F.AUTO.mkdir(exist_ok=True)
        E.ecrire(F.AUTO / f"{nom}.json", {**F.charger("nba-france"), "id": nom, "nom": nom, "auto": True, "cmp": f"cmp_{nom}",
                                          "videos": [f"https://www.youtube.com/@{nom}"], "videos_exclues": [], **k})

    def matin(self, refuse=(), repond=True):
        faits = []
        def creer(f, lien):
            faits.append(f["id"])
            if f["id"] in refuse:
                return False
            d = E.DOSSIER / f["id"]
            d.mkdir(exist_ok=True)
            (d / f"{len(faits)}.mp4").write_bytes(b"x")
            E.ecrire(d / f"{SRC.cle(lien)}.json", {"campagne": f["id"], "source": lien, "genere": "", "clips": [
                {"fichier": f"{len(faits)}.mp4", "titre": "T", "score": 1, "jeton": f"j{len(faits)}", "etat": "a_valider", "legendes": {}}]})
            return True
        with mock.patch.object(Q, "_creer", creer), mock.patch.object(Q, "_appli_repond", lambda: repond), \
                mock.patch.object(SRC, "deplier", lambda l: [{"lien": f"{l}/v{i}", "titre": f"{l} {i}", "duree": 60} for i in range(3)]), \
                mock.patch.object(SRC, "apercu", mock.Mock(side_effect=ValueError)):
            Q.approvisionner()
        return faits

    def test_a_tour_de_role(self):
        self.auto("a"), self.auto("b"), self.auto("c", active=False), self.auto("d", fermee=True)
        self.assertEqual(self.matin(), ["a", "b", "a", "b"])
        self.assertEqual(self.matin(), [])                      # quatre clips attendent deja

    def test_une_panne_ne_bloque_pas_les_autres(self):
        self.auto("a"), self.auto("b")
        self.assertEqual(self.matin(refuse=("a",)), ["a", "b", "a", "b"])
        [p.unlink() for p in (E.DOSSIER / "b").glob("*")]
        self.assertEqual(self.matin(refuse=("a", "b"), repond=False), ["a"])

    def test_seulement_les_plateformes_financees(self):
        self.clip()
        with mock.patch.object(F, "etat_en_ligne", lambda f, pause=0: {**OUVERTE, "plateformes": ["tiktok", "instagram"]}):
            Q.publier()
        self.assertEqual((self.postes, self.lire()["etat"]), (["instagram"], "soumis"))

class Connexion(unittest.TestCase):
    def reponse(self, code, d):
        return mock.Mock(ok=code < 400, status_code=code, json=lambda: d)

    def test_jeton_renouvele_et_garde(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(CR, "ACCES", Path(t) / "contentrewards.json"):
            CR._garder({"client": "c", "renouvellement": "r1"})
            envois = []
            def post(url, **k):
                envois.append((url, k))
                if url.endswith("/token"):
                    return self.reponse(200, {"access_token": "a", "refresh_token": "r2", "expires_in": 600})
                return self.reponse(200, {"result": {"structuredContent": {"data": [CMP], "has_more": False}}})
            for c in (mock.patch.object(CR, "_renouveler", lambda d: post(CR.AUTH + "/token")),):
                c.start()
                self.addCleanup(c.stop)
            with mock.patch.object(CR.requests, "post", post):
                s = CR.Session()
                self.assertEqual(s.campagnes(), [CMP])
                s.campagnes()
            self.assertEqual(sum(u.endswith("/token") for u, _ in envois), 1)
            self.assertEqual(json.loads(CR.ACCES.read_text())["renouvellement"], "r2")
            self.assertEqual(CR.ACCES.stat().st_mode & 0o777, 0o600)
            with mock.patch.object(CR.requests, "post", post):          # un autre programme reprend le meme acces
                CR.Session().campagnes()
            self.assertEqual(sum(u.endswith("/token") for u, _ in envois), 1)
            def perime(url, **k):                                       # refuse une fois : un acces neuf, puis ca passe
                if not url.endswith("/token") and k["headers"]["Authorization"] == "Bearer a" and len(refus) < 1:
                    refus.append(1)
                    return self.reponse(401, {})
                return post(url, **k)
            refus = []
            with mock.patch.object(CR.requests, "post", perime):
                self.assertEqual(CR.Session().campagnes(), [CMP])
            self.assertEqual(sum(u.endswith("/token") for u, _ in envois), 2)
            CR._garder({"client": "c", "renouvellement": "r1"})
            self.assertTrue(CR.connecte())
            with mock.patch.object(CR, "_renouveler", lambda d: self.reponse(400, {"error": "invalid_grant"})):
                self.assertRaises(CR.Deconnecte, CR.Session().campagnes)
            self.assertFalse(CR.connecte())                             # l'appli peut le dire

    def test_wifi_instable(self):
        """Le jeton ne part que si le reseau tient, une seule fois, et on attend la reponse longtemps."""
        coupe, ok, d = CR.requests.ConnectionError(), mock.Mock(ok=True), {"renouvellement": "r", "client": "c"}
        for lectures, envois, nb in (([ok, ok], [ok], 1), ([coupe, ok, coupe, ok, ok], [ok], 1), ([coupe] * 12, [], 0), ([ok, ok], [coupe], 1)):
            with mock.patch.object(CR.requests, "Session") as S, mock.patch.object(CR.time, "sleep"):
                s = S.return_value.__enter__.return_value
                s.get.side_effect, s.post.side_effect = lectures, envois
                if envois and envois[-1] is ok:
                    self.assertIs(CR._renouveler(d), ok)
                else:
                    self.assertRaises(CR.requests.ConnectionError, CR._renouveler, d)
                self.assertEqual(s.post.call_count, nb)
                if nb:
                    self.assertGreaterEqual(s.post.call_args.kwargs["timeout"][1], 120)

    def test_acces_frais(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(CR, "ACCES", Path(t) / "contentrewards.json"):
            self.assertFalse(CR.frais())
            for reste, attendu in ((300, True), (30, False)):
                CR._garder({"acces": "a", "expire": time.time() + reste})
                self.assertIs(CR.frais(), attendu)


class Titres(unittest.TestCase):
    def test_mention_en_tete(self):
        f = F.charger("nba-france")
        self.assertEqual(Q.titre_youtube({"titre": "Tir"}, f), "#ad Tir #Shorts")
        self.assertLessEqual(len(Q.titre_youtube({"titre": "x" * 120}, f)), 100)
        self.assertTrue(Q._meme_post("https://youtu.be/a_B?x=1", "https://www.youtube.com/watch?v=a_B"))
        self.assertFalse(Q._meme_post("", ""))


class DocumentJoint(Base):
    def test_matchs_lus_dans_le_document(self):
        self.document = "Match https://www.clipro.tv/player?publishJobID=neuf= et https://pirate.com/x"
        f = F.charger("nba-france")
        self.assertTrue(f["documents"])
        with mock.patch.object(CR, "trouver", lambda *a: {"description": None}):
            Q._relire_brief(f, mock.Mock())
        self.assertEqual(Q._videos(f)["liens"], ["https://www.clipro.tv/player?publishJobID=neuf="])

    def test_relecture_avant_de_publier(self):
        Q.publier(simuler=True)
        self.assertEqual(self.relus, [])
        Q.publier()
        self.assertEqual(self.relus, [1])


class Verrous(unittest.TestCase):
    def test_un_programme_tue_ne_bloque_pas(self):
        import os, subprocess, tempfile
        from unittest import mock
        mort = subprocess.Popen(["true"])
        mort.wait()
        with tempfile.TemporaryDirectory() as t, mock.patch.object(Q.S.C, "MEDIA", Path(t)), \
                mock.patch.object(Q.S, "trace", lambda _: None):
            v = Path(t) / "essai.lock"
            v.write_text(str(mort.pid))                 # connexion SSH coupee
            with Q.S.Verrou("essai"):
                self.assertEqual(v.read_text(), str(os.getpid()))
                with self.assertRaises(SystemExit):     # lui est bien vivant
                    Q.S.Verrou("essai").__enter__()
            self.assertFalse(v.exists())


if __name__ == "__main__":
    unittest.main()
