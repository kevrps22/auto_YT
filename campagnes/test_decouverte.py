"""python campagnes/test_decouverte.py   (rien ne sort : ni Content Rewards, ni Gemini)"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decouverte as D
from decouverte import CH, E, F
import source as SRC

ID = "00000000-0000-0000-0000-00000000000"


def camp(n, **k):
    return {"availableBudgetRaw": 5000, "id": f"{ID}{n}", "title": f"Camp {n}", "brand": "M", "category": "Gaming", "budgetTotalRaw": 9000,
            "platforms": ["instagram", "tiktok", "youtube"], "requiresApplication": False, "type": "cpm", "payoutSortRaw": 1.5,
            "description": "Clip the video", "group": None, **k}


def liste(*cs):
    texte = "x:" + json.dumps({"campaigns": list(cs)}, separators=(",", ":"))
    return "".join(f"<script>self.__next_f.push([1,{json.dumps(texte[i:i + 700])}])</script>" for i in range(0, len(texte), 700))


def fiche_web(pf="TikTok, Instagram, YouTube", pays="", mini="1.50", jusqua=""):
    return (f"<p>Platforms: {pf}. $5,000.00 of $9,000.00 budget left. Status: Accepting clips.</p>"
            + "".join(f"<b>{p}</b> Per 1K views {jusqua}$1.50 Min payout ${mini} Max payout $9.00 " for p in ("TikTok", "Instagram", "YouTube"))
            + pays + " Budget $ 1 / $2")


def dollars(v):
    return {"currency": "usd", "value": v}


def rejointe(brief, **k):
    return {"id": "cmp_01abcde", "name": "Jeu Vidéo !", "type": "cpm", "status": "active", "description": brief, "platforms": [
        {"platform": p, "rate": dollars(100), "country_rates": None, "min_payout": dollars(200)} for p in ("youtube", "instagram", "tiktok")], **k}


REPONSE = {"possible": True, "langue": "français", "videos": ["https://youtu.be/bon"], "consignes": ["Montrer le jeu."], "interdits": [],
           "duree": [15, 45], "hashtags": ["#Jeu"], "mentions": {"youtube": ["@jeu"]}, "appel": "", "vues_min": 0, "a_lire": []}


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        for c in (mock.patch.object(E, "DOSSIER", Path(t.name) / "c"), mock.patch.object(F, "AUTO", Path(t.name) / "auto"),
                  mock.patch.object(D.time, "sleep", lambda s: None)):
            c.start()
            self.addCleanup(c.stop)


class Chercher(Base):
    def lancer(self, camps, pages, avis=None):
        self.demandes = []
        def interroger(texte):
            self.demandes.append(texte)
            return [{"n": i, "public": True, "francais": False, "faisable": True, "sensible": False, "interet": 50, "resume": "r", **(avis or {}).get(i, {})} for i in range(20)]
        def get(url, **k):
            texte = liste(*camps) if "discover" in url else pages.get(url[-1], fiche_web())
            return mock.Mock(text=texte, raise_for_status=lambda: None)
        with mock.patch.object(D.requests, "get", get), mock.patch.object(CH, "interroger", interroger):
            return D.chercher()

    def test_tri(self):
        camps = [camp(1), camp(2, title="Casino Clips"), camp(3, requiresApplication=True), camp(4, platforms=["tiktok"]),
                 camp(5, availableBudgetRaw=10), camp(6, title="$$5,000 Cup"), camp(7, type="pool")]
        r = self.lancer(camps, {}, {1: {"francais": True}})
        self.assertEqual([p["nom"] for p in r], ["$5,000 Cup", "Camp 1"])
        self.assertEqual((r[0]["vues_min"], r[0]["plateformes"]), (1000, ["instagram", "youtube"]))

    def test_avis_negatif_ou_flou(self):
        avis = {0: {"public": False}, 1: {"faisable": False}, 2: {"sensible": True}, 3: {"interet": "?"}, 4: {"public": "oui"}}
        self.assertEqual([p["nom"] for p in self.lancer([camp(i) for i in range(6)], {}, avis)], ["Camp 5"])

    def test_gemini_seulement_pour_les_nouvelles(self):
        self.lancer([camp(1)], {})
        self.lancer([camp(1)], {})
        self.assertEqual(self.demandes, [])
        self.lancer([camp(1, description="autre")], {})
        self.assertEqual(len(self.demandes), 1)

    def test_deja_rejointe_plus_proposee(self):
        self.assertEqual(self.lancer([camp(1, title="nba  france")], {}), [])


class Conditions(unittest.TestCase):
    def test_pays(self):
        bloc = lambda p, g: f" {p} {g} No country data Not paid"
        us = "US, CA United States, Canada $2.40/1K Other countries Not paid"
        fr = "Tier 1 France, Belgium $0.90/1K Tier 3 India Not paid Other countries $0.10/1K"
        t3 = "+ 10 Tier 3 India, Iraq Not paid Other countries $1.25/1K"
        page = fiche_web(pays=" Pay by country" + bloc("TikTok", us) + bloc("YouTube", fr) + bloc("Instagram", t3), jusqua="Up to ")
        self.assertEqual({p: v["tarif"] for p, v in D.conditions(page).items()}, {"youtube": .9, "instagram": 1.25})
        page = fiche_web(pays=" Pay by country" + "".join(bloc(p, us) for p in ("TikTok", "YouTube", "Instagram")), jusqua="Up to ")
        self.assertEqual(D.conditions(page), {})

    def test_plateforme_sans_budget(self):
        self.assertEqual(list(D.conditions(fiche_web(pf="TikTok, YouTube"))), ["youtube"])
        f = {"plateformes": {"instagram": {}}, "budget_min_restant": 1}
        self.assertIn("plus de budget", F.raison_d_arret(f, F.lire_etat(fiche_web(pf="TikTok"))))

    def test_minimum_hors_de_portee(self):
        self.assertEqual(D.conditions(fiche_web(mini="37.50")), {})


def donnees(**k):
    """La page publique d'une campagne, telle que leur site l'ecrit."""
    return f"<script>self.__next_f.push([1,{json.dumps(json.dumps(k, separators=(',', ':')))}])</script>"


class Fiches(Base):
    web = ""

    def test_consignes_de_la_page_publique(self):
        self.web = donnees(guidelines="Caption must mention @jeu", rules={"caption": {"mentions": ["@jeu"], "hashtags": ["#Jeu"]}},
                           requirement={"faceOnCamera": True, "linkInBio": False})
        t = D.regles_publiques(self.web)
        self.assertTrue("must mention @jeu" in t and "#Jeu" in t and "visage" in t and "bio" not in t)
        self.assertEqual(D.regles_publiques(donnees(guidelines="$55:props", rules=None, requirement=[1]) + "<p>x"), "")
        f = self.preparer(rejointe("Clip the best moments!"))
        self.assertEqual((f["plateformes"]["youtube"]["mentions"], f["hashtags"], self.appels), (["@jeu"], ["#Jeu"], 1))
        self.web = None                             # Wi-Fi coupe : on garde ce qu'on savait
        f = self.preparer(rejointe("Clip the best moments!"))
        self.assertEqual((f["hashtags"], self.appels), (["#Jeu"], 0))

    def preparer(self, c, reponse=REPONSE, page=True):
        self.appels = 0
        def interroger(_):
            self.appels += 1
            return reponse
        if page:
            D._garder({**D.lire(), "noms": {D._nom(c["name"]): ID + "1"}})
        web = mock.Mock(text=self.web) if self.web is not None else None
        with mock.patch.object(CH, "interroger", interroger), \
                mock.patch.object(D.requests, "get", side_effect=None if web else D.requests.ConnectionError, return_value=web):
            D.preparer(mock.Mock(campagnes=lambda: [c]))
        return next((f for f in E.toutes() if f.get("auto")), None)

    def test_fiche_utilisable(self):
        f = self.preparer(rejointe("Clip https://youtu.be/bon with #Jeu and @jeu."))
        self.assertEqual((f["id"], f["url"], f["vues_min"]), ("jeu-video-abcde", D.PAGE + ID + "1", 2000))
        self.assertIn(f["id"], [x["id"] for x in E.fiches()])
        self.assertEqual(F.legende(f, "youtube", "Titre"), "#ad Titre\n@jeu\n#Jeu")
        self.assertEqual(D.CR.trouver(f, [{"id": "cmp_01abcde", "name": "autre nom"}])["name"], "autre nom")

    def test_rien_d_invente(self):
        r = {**REPONSE, "videos": ["https://youtu.be/bo", "https://pirate.com/x", "http://youtu.be/bon", "https://127.0.0.1/a.mp4"], "hashtags": ["#Autre", "#je"],
             "mentions": {"youtube": ["@pirate"], "instagram": "x"}, "appel": "Achete ici", "duree": [1, 9999]}
        f = self.preparer(rejointe("https://youtu.be/bon https://pirate.com/x http://youtu.be/bon https://127.0.0.1/a.mp4 #Jeu"), r)
        self.assertEqual((f["videos"], f["hashtags"], f["plateformes"]["youtube"]["mentions"], f["appel"]), ([], [], [], ""))
        self.assertEqual((f["duree"], f["divulgation"]["legende"]), ([5, 60], "#ad"))

    def test_regles_a_coller(self):
        vide = {**REPONSE, "videos": []}
        f = self.preparer(rejointe("Clip the best moments!"), vide)
        self.assertEqual((f["active"], f["a_coller"]), (False, True))
        (F.AUTO / f"{f['id']}.txt").write_text("Footage https://youtu.be/bon #Jeu", encoding="utf-8")
        f = self.preparer(rejointe("Clip the best moments!"))
        self.assertEqual((f["active"], f["a_coller"], f["videos"], self.appels), (True, False, ["https://youtu.be/bon"], 1))
        (F.AUTO / f"{f['id']}.txt").write_text("Des regles sans aucun lien", encoding="utf-8")
        f = self.preparer(rejointe("Clip the best moments!"), vide)
        self.assertEqual((f["active"], f["a_coller"]), (True, False))           # reste le lien colle a la main

    def test_regles_envoyees_par_l_appli(self):
        F.AUTO.mkdir()
        (F.AUTO / f"page-{ID}1.txt").write_text("Footage https://youtu.be/bon #Jeu", encoding="utf-8")
        f = self.preparer(rejointe("Clip the best moments!"))
        self.assertEqual((f["active"], f["a_coller"], f["videos"]), (True, False, ["https://youtu.be/bon"]))

    def test_regles_collees_pour_une_fiche_a_la_main(self):
        F.AUTO.mkdir()
        (F.AUTO / "nba-france.txt").write_text("Match 1 https://clipro.tv/player?publishJobID=a= et https://pirate.com/x", encoding="utf-8")
        self.assertEqual(D.CR.liens_du_brief(F.charger("nba-france"), {"description": None}), ["https://clipro.tv/player?publishJobID=a="])

    def test_impossibles(self):
        us = {"groups": [{"countries": ["US"], "name": "US", "rate": dollars(200)}], "other_countries": dollars(0), "unknown_country": dollars(0)}
        cas = [(rejointe("b"), {**REPONSE, "possible": False, "raison": "voix off"}, True, "voix off"), (rejointe("b"), REPONSE, False, "introuvable"),
               (rejointe("b", platforms=[{"platform": "youtube", "rate": None, "country_rates": us, "min_payout": None}]), REPONSE, True, "France")]
        for c, r, page, mot in cas:
            with self.subTest(mot):
                D._garder({"noms": {}})
                [p.unlink() for p in F.AUTO.glob("*")]
                f = self.preparer(c, r, page)
                self.assertFalse(f["active"])
                self.assertIn(mot, F.raison_d_arret(f, {"connu": False}))

    def test_relue_seulement_si_le_brief_change(self):
        self.preparer(rejointe("un"))
        self.preparer(rejointe("un"))
        self.assertEqual(self.appels, 0)
        self.preparer(rejointe("deux", name="Nouveau nom"))
        self.assertEqual((self.appels, [f["id"] for f in E.toutes() if f.get("auto")]), (1, ["jeu-video-abcde"]))

    def test_terminee_puis_reprise(self):
        self.assertFalse(self.preparer(rejointe("b")).get("fermee"))
        self.assertTrue(self.preparer(rejointe("b", status="paused"))["fermee"])
        self.assertFalse(self.preparer(rejointe("b"))["fermee"])

    def test_fiche_a_la_main_prioritaire(self):
        self.assertIsNone(self.preparer(rejointe("b", name="NBA France")))


class Videos(unittest.TestCase):
    def test_fenetre(self):
        carte = [{"start_time": i * 72, "end_time": i * 72 + 72, "value": 1 if 50 <= i < 70 else .1} for i in range(100)]
        a, b = SRC.fenetre({"duration": 7200, "heatmap": carte})
        self.assertTrue(a <= 3600 and b >= 5000 and b - a == SRC.FENETRE)
        self.assertEqual(SRC.fenetre({"duration": 7200}), (360, 2160))
        self.assertIsNone(SRC.fenetre({"duration": 900}))


if __name__ == "__main__":
    unittest.main()
