"""python campagnes/test_appli.py   (serveur en memoire, rien ne sort)"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import appli as A
import etat as E

LIEN = "https://clipro.tv/player?publishJobID=abc"
MODELE = Path(tempfile.mkdtemp()) / "m.mp4"


class TestAppli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1080x1920:r=30:d=2",
                        "-c:v", "libx264", "-preset", "ultrafast", str(MODELE)], check=True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        E.DOSSIER = A.CR.MEDIA = Path(self.tmp.name)
        self.vrai_auto, A.F.AUTO = A.F.AUTO, Path(self.tmp.name) / "auto"      # jamais les vraies campagnes du Pi
        A.CT.regler(False)                              # comme si tu validais toi-meme
        self.vrais = A.CR.creer, A.F.etat_en_ligne
        A.CR.creer, A.F.etat_en_ligne = self.creer, lambda f, p=0: {"connu": True, "ouverte": True, "reste": 900.0, "total": 1000.0}
        A._travail.clear(), A._budgets.clear()
        while not A.travaux.empty():
            A.travaux.get_nowait()
        self.c, self.lances, self.vrai_lancer = A.app.test_client(), [], A._lancer
        A._lancer = lambda: self.lances.append(1)

    def tearDown(self):
        A._lancer = self.vrai_lancer
        A.F.AUTO = self.vrai_auto
        A.CR.creer, A.F.etat_en_ligne = self.vrais
        self.tmp.cleanup()

    def creer(self, campagne, lien, suivi=print):
        suivi("Montage")
        d = E.DOSSIER / campagne
        d.mkdir(exist_ok=True)
        (d / "x_1.mp4").write_bytes(MODELE.read_bytes())
        i = {"campagne": campagne, "source": LIEN, "titre_source": "Match", "genere": "2026-12-24 12:00", "clips": [
            {"fichier": "x_1.mp4", "titre": "Tir", "duree": 2.0, "jeton": "abcdef", "etat": "a_valider",
             "a_verifier": ["62-45"], "textes": [], "legendes": {"youtube": "#ad Tir"}}]}
        E.ecrire(d / "x.json", i)
        return i

    def etat(self):
        return E.trouver("abcdef")[2]["etat"]

    def test_seulement_depuis_la_maison(self):
        self.creer("nba-france", LIEN)
        for ip, ok in (("192.168.0.12", 200), ("100.101.2.3", 200), ("8.8.8.8", 403), ("2a01::1", 403)):
            r = self.c.get("/api/etat", environ_base={"REMOTE_ADDR": ip})
            self.assertEqual(r.status_code, ok, ip)
        for hote, ok in (("192.168.0.20:8770", 200), ("orangepizero3.local:8770", 200), ("pirate.com:8770", 403)):
            self.assertEqual(self.c.get("/api/etat", headers={"Host": hote}).status_code, ok, hote)

    def test_autre_site_refuse(self):
        self.creer("nba-france", LIEN)
        for origine in ("https://pirate.com", "null"):
            for r in (self.c.get("/api/etat", headers={"Origin": origine}),
                      self.c.post("/api/clip/abcdef", json={"etat": "accepte"}, headers={"Origin": origine})):
                self.assertEqual(r.status_code, 403)
        self.assertEqual(self.c.post("/api/clip/abcdef", data="etat=accepte").status_code, 403)
        self.assertEqual(self.etat(), "a_valider")

    def test_du_lien_a_la_soumission(self):
        self.assertEqual(self.c.post("/api/lien", json={"lien": LIEN}).json, {"ok": True})
        A.un_travail(*A.travaux.get_nowait())
        d = self.c.get("/api/etat").json
        self.assertEqual(d["travail"]["resultat"], "1 clip à valider")
        self.assertEqual(d["clips"][0]["campagne"], "NBA FRANCE")
        self.assertEqual(self.c.get("/api/attente").json, ["abcdef"])
        r = self.c.get("/video/abcdef/apercu", headers={"Range": "bytes=0-99"})
        self.assertEqual((r.status_code, len(r.data)), (206, 100))
        r.close()
        for quoi in ("image", "original"):
            r = self.c.get(f"/video/abcdef/{quoi}")
            self.assertEqual(r.status_code, 200)
            r.close()
        self.assertEqual(self.c.post("/api/clip/abcdef", json={"etat": "soumis"}).status_code, 409)
        self.assertEqual(self.c.post("/api/clip/abcdef", json={"etat": "accepte"}).status_code, 200)
        self.assertEqual((self.etat(), self.c.get("/api/attente").json), ("accepte", []))
        self.assertNotIn("resultat", self.c.get("/api/etat").json["travail"])     # plus rien a valider : on ne l'annonce plus
        # change d'avis avant le creneau : possible. Pendant ou apres la publication : non.
        self.assertEqual(self.c.post("/api/clip/abcdef", json={"etat": "refuse"}).status_code, 200)
        for e in ("publication", "soumis"):
            E.modifier("abcdef", etat=e)
            self.assertEqual(self.c.post("/api/clip/abcdef", json={"etat": "refuse"}).status_code, 409)

    def test_lien_etranger(self):
        self.assertEqual(self.c.post("/api/lien", json={"lien": "https://youtube.com/watch?v=x"}).status_code, 400)

    def test_deux_campagnes_possibles(self):
        vrai, une = A.E.fiches, A.E.fiches()[0]
        A.E.fiches = lambda: [une, {**une, "id": "autre", "nom": "Autre"}]
        try:
            self.assertEqual(len(self.c.post("/api/lien", json={"lien": LIEN}).json["choix"]), 2)
            self.c.post("/api/lien", json={"lien": LIEN, "campagne": "autre"})
        finally:
            A.E.fiches = vrai
        self.assertEqual(A.travaux.get_nowait(), ("autre", LIEN))

    def test_echec_affiche(self):
        def rate(*a, **k):
            raise RuntimeError("budget presque epuise")
        A.CR.creer = rate
        A.un_travail("nba-france", LIEN)
        self.assertEqual(self.c.get("/api/etat").json["travail"]["erreur"], "budget presque epuise")

    def test_rien_de_perdu_au_redemarrage(self):
        for _ in range(2):                                      # le meme lien deux fois : un seul travail
            self.c.post("/api/lien", json={"lien": LIEN})
        self.assertEqual(A.travaux.qsize(), 1)
        for _ in range(3):
            A.travaux.get_nowait()                              # l'appli s'arrete en plein travail
            A.reprendre()
            self.assertEqual(A.travaux.qsize(), 1)
        A.travaux.get_nowait()
        A.reprendre()                                           # cette video fait tout tomber : on arrete
        self.assertEqual((A.travaux.qsize(), A._file()), (0, []))

    def test_travail_fini_oublie(self):
        self.c.post("/api/lien", json={"lien": LIEN})
        self.assertEqual(len(A._file()), 1)
        A.suivant()
        self.assertEqual((A._file(), self.etat()), ([], "a_valider"))

    def test_prepare_tout_seul_quand_il_n_y_a_rien(self):
        self.assertTrue(A.preparer())
        self.assertFalse(A.preparer())                          # pas deux fois de suite
        p = E.DOSSIER / "preparation.json"
        E.ecrire(p, {**A.json.loads(p.read_text()), "quand": 0})
        self.c.post("/api/lien", json={"lien": LIEN})
        self.assertFalse(A.preparer())                          # une video est deja en cours
        A._garder_file([])
        self.assertTrue(A.preparer())
        E.ecrire(p, {**A.json.loads(p.read_text()), "vu": []})
        self.assertTrue(A.preparer())                           # les campagnes ont change
        self.creer("nba-france", LIEN)
        p.unlink()
        self.assertFalse(A.preparer())                          # un clip attend deja
        self.assertEqual(len(self.lances), 3)

    def test_campagnes(self):
        self.assertEqual([(c["id"], c["arret"]) for c in self.c.get("/api/campagnes").json], [("nba-france", None)])


    def test_publier_sans_demander(self):
        from unittest import mock
        self.assertEqual(self.c.post("/api/reglages", json={"auto": "oui"}).status_code, 400)
        with mock.patch.object(A.CT, "relire", return_value=(True, "")):
            self.assertTrue(self.c.post("/api/reglages", json={"auto": True}).get_json()["ok"])
            A.un_travail("nba-france", LIEN)
        d = self.c.get("/api/etat").get_json()
        self.assertEqual((d["auto"], self.etat(), "resultat" in d["travail"]), (True, "accepte", False))
        self.assertEqual(self.c.post("/api/clip/abcdef", json={"etat": "refuse"}).status_code, 200)     # tu peux toujours refuser

    def test_gains(self):
        from unittest import mock
        A._releve[0] = 0
        with mock.patch.object(A.GA, "relever") as lire:
            for _ in range(3):
                self.assertIsNone(self.c.get("/api/gains").get_json()["etat"])
            self.assertEqual(lire.call_count, 1)                    # leur site n'est pas relu a chaque fois
        self.assertEqual(self.c.get("/api/gains", environ_base={"REMOTE_ADDR": "8.8.8.8"}).status_code, 403)

    def test_regles_envoyees_a_l_inscription(self):
        from unittest import mock
        page, t = "11111111-2222-3333-4444-555555555555", "Les regles de la campagne, avec un lien https://youtu.be/x"
        with mock.patch.object(A.F, "AUTO", Path(self.tmp.name) / "auto"), mock.patch.object(A, "_actualiser", lambda: True):
            envoi = lambda **k: self.c.post("/api/rejointe", json=k).status_code
            self.assertEqual([envoi(page="../../x", texte=t), envoi(page=page, texte="court"), envoi(page=page, texte=t)], [400, 400, 200])
            self.assertEqual(A.F.regles(f"page-{page}"), t)
            nba = A.F.charger("nba-france")["url"].rsplit("/", 1)[-1]       # fiche faite a la main : rangees sous son nom
            self.assertEqual((envoi(page=nba, texte=t), A.F.regles("nba-france")), (200, t))
            self.assertNotIn(f"page-{page}", A.F.noms())

    def test_coller_les_regles(self):
        from unittest import mock
        with mock.patch.object(A.F, "AUTO", Path(self.tmp.name) / "auto"), mock.patch.object(A.D, "actualiser") as lire:
            envoi = lambda nom, t: self.c.post(f"/api/regles/{nom}", json={"texte": t})
            self.assertEqual(envoi("inconnue", "x" * 50).status_code, 404)
            self.assertEqual(envoi("..%2Fx", "x" * 50).status_code, 404)
            self.assertEqual(envoi("nba-france", "court").status_code, 400)
            self.assertEqual(envoi("nba-france", "Le match du jour : " + LIEN + " a decouper").get_json()["videos"], 1)
            A.F.verifier(f := {**A.F.charger("nba-france"), "id": "jeu", "auto": True, "cmp": "c", "a_coller": True})
            E.ecrire(A.F.AUTO / "jeu.json", f)
            self.assertTrue(envoi("jeu", "Les regles : " + LIEN + " et la suite").get_json()["ok"])
            for _ in range(100):
                if not A._actif.is_set():
                    break
                A.time.sleep(.02)
            self.assertTrue(lire.called)
            c = {x["id"]: x for x in self.c.get("/api/campagnes").get_json()}
            self.assertTrue(c["jeu"]["collees"] and c["jeu"]["a_coller"])

if __name__ == "__main__":
    unittest.main()
