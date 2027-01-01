"""python campagnes/test_controle.py   (relecture, gains, documents : rien ne sort)"""
import sys
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import controle as CT
import documents as DOC
import etat as E
import gains as GA

CLIP = {"fichier": "x_1.mp4", "titre": "Tir", "jeton": "abc", "etat": "a_valider", "textes": ["Tir"], "a_verifier": []}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(E, "DOSSIER", Path(self.tmp.name))
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()


class Relecture(Base):
    def passer(self, reponse, **clip):
        d = E.DOSSIER / "nba-france"
        d.mkdir(exist_ok=True)
        (d / "x_1.mp4").write_bytes(b"x")
        E.ecrire(d / "x.json", {"campagne": "nba-france", "clips": [{**CLIP, **clip}]})
        with mock.patch.object(CT, "relire", side_effect=reponse if isinstance(reponse, Exception) else [reponse]) as m:
            CT.passer(lambda _: None)
        c = E.trouver("abc")[2]
        return c["etat"], c.get("motif"), m.called

    def test_accepte_ecarte_ou_attend(self):
        self.assertEqual(self.passer((True, "")), ("accepte", "", True))
        self.assertEqual(self.passer((False, "mauvais nom")), ("refuse", "mauvais nom", True))
        self.assertEqual(self.passer(RuntimeError("quota")), ("a_valider", None, True))      # jamais publie sans relecture

    def test_seulement_si_demande(self):
        self.assertTrue(CT.automatique())
        CT.regler(False)
        self.assertEqual(self.passer((True, "")), ("a_valider", None, False))
        CT.regler(True)
        self.assertEqual(self.passer((True, ""), etat="refuse"), ("refuse", None, False))    # ton refus reste un refus

    def test_reponse_floue(self):
        v = Path(self.tmp.name) / "l.mp4"
        client = mock.Mock()
        client.files.upload.return_value.state.name = "ACTIVE"
        f = E.fiche("nba-france")
        for r, attendu in (({"ok": True}, (True, "")), ([{"ok": False, "raison": "x"}], (False, "x")), ({"ok": "oui"}, None), ("ok", None)):
            v.write_bytes(b"x")
            with mock.patch.multiple(CT.CH, _client=lambda _: client, alleger=lambda _: v, _generer=lambda *_: r):
                if attendu:
                    self.assertEqual(CT.relire(f, v, CLIP), attendu)
                else:
                    self.assertRaises(RuntimeError, CT.relire, f, v, CLIP)
            self.assertFalse(v.exists())


    def test_deja_fait(self):
        (E.DOSSIER / "nba-france").mkdir()
        E.ecrire(E.DOSSIER / "nba-france" / "y.json", {"campagne": "nba-france", "clips": [{**CLIP, "titre": "TIR !", "jeton": "vieux", "etat": "soumis"}]})
        self.assertEqual(self.passer((True, ""))[::2], ("refuse", False))

    def test_nom_conteste(self):
        c = {"titre": "Wembanyama éteint Sexton !", "textes": ["Ja Morant s'envole"]}
        x = lambda nom, origine="voix", action=True: {"nom": nom, "origine": origine, "action": action}
        for contestes, releve, attendu in ((["Collin Sexton"], [x("Sexton")], True), (["Ja Morant"], [x("MORANT", "maillot")], True),
                                           (["Sexton"], [x("Max Christie")], False), (["Sexton"], [x("Sexton", "montage")], False),
                                           (["Wembanyama"], [x("Wembanyama", action=False), x("Lively")], False),
                                           (["Sexton", "Morant"], [x("Sexton")], False), (["Curry"], [x("Curry")], False), (["Sexton"], "?", False)):
            self.assertIs(CT._noms_confirmes(c, contestes, releve), attendu, (contestes, releve))

    def test_refus_pour_un_nom(self):
        v, client, f = Path(self.tmp.name) / "l.mp4", mock.Mock(), E.fiche("nba-france")
        client.files.upload.return_value.state.name = "ACTIVE"
        c, releve = {**CLIP, "titre": "Morant s'envole"}, [{"nom": "Ja Morant", "origine": "voix", "action": True}]
        for autre, attendu in ((False, (True, "")), (True, (False, "faux")), (None, (False, "faux"))):
            v.write_bytes(b"x")
            r = {"ok": False, "noms_contestes": ["Ja Morant"], "autre_probleme": autre, "raison": "faux"}
            with mock.patch.multiple(CT.CH, _client=lambda _: client, alleger=lambda _: v, _generer=mock.Mock(side_effect=[r, releve])):
                self.assertEqual(CT.relire(f, v, c), attendu)


def paie(n, statut, jour, envoi="s1"):
    return {"amount": {"value": n}, "status": statut, "created_at": f"{jour}T10:00:00Z", "submission": envoi}


class Gains(Base):
    def calculer(self, jours):
        v = [paie(500, "paid", "2026-10-01"), paie(200, "pending", "2026-12-20"), paie(300, "paid", "2026-12-24", "s2"), paie(900, "reversed", "2026-12-24")]
        e = [{"id": "s2", "status": "approved", "created_at": "2026-12-24T10:00:00Z", "campaign": "c", "post": {"url": "u", "platform": "youtube", "views": 3000}}]
        return GA.calculer(v, e, {"available": {"value": 450}}, {"c": "NBA"}, jours, date(2026, 12, 25))

    def test_totaux(self):
        g = self.calculer({})
        self.assertEqual((g["total"], g["semaine"], g["mois"], g["verse"], g["a_venir"], g["retirable"]), (1000, 500, 500, 800, 200, 450))
        self.assertEqual((g["posts"][0]["gain"], g["posts"][0]["campagne"], g["acceptes"]), (300, "NBA", 1))
        g = self.calculer({"2026-11-20": 100, "2026-12-17": 650, "2026-12-24": 990})       # les releves priment
        self.assertEqual((g["semaine"], g["mois"]), (350, 900))

    def test_sans_renouveler_expres(self):
        for heures, frais, attendu in ((.5, True, False), (2, False, False), (2, True, True), (21, False, True)):
            E.ecrire(GA._fichier(), {**GA.VIDE, "quand": time.time() - heures * 3600})
            with mock.patch.object(GA.CR, "frais", lambda: frais), mock.patch.object(GA.CR, "connecte", lambda: True):
                self.assertIs(GA.utile(), attendu)

    def test_panne_garde_les_chiffres(self):
        E.ecrire(GA._fichier(), {"quand": 5, "jours": {"2026-12-01": 7}, "etat": {"total": 7}})
        for e, mot in ((GA.CR.Refus("insufficient_scope", "x"), "droit"), (GA.CR.Deconnecte("x"), "plus connecté"), (KeyError("x"), "illisibles")):
            with mock.patch.object(GA.CR.Session, "_tout", side_effect=e):
                GA.relever()
            d = GA.lire()
            self.assertEqual((d["etat"], d["jours"], d["quand"]), ({"total": 7}, {"2026-12-01": 7}, 5))
            self.assertIn(mot, d["erreur"])


class Documents(unittest.TestCase):
    def test_notion(self):
        i = "4220395e47eb8198a4cbfef76dc87d3a"
        r = "4220395e-47eb-8198-a4cb-fef76dc87d3a"
        bloc = lambda **k: {"value": {"value": k}}
        lien = [["Match 1", [["b"], ["a", "https://clipro.tv/player?publishJobID=a="]]]]
        pages = [{"recordMap": {"block": {r: bloc(type="page", content=["b", "a", "p"], properties={"title": [["Regles"]]}), "a": bloc(type="text", properties={"title": lien})}},
                  "cursor": {"stack": [1]}},
                 {"recordMap": {"block": {"b": bloc(type="toggle", content=["c", r], properties={"title": [["Matchs"]]}), "c": bloc(type="text", properties={"title": [["dedans"]]}),
                                          "p": bloc(type="page", content=["x"], properties={"title": [["Autre page"]]}), "x": bloc(type="text", properties={"title": [["cache"]]})}}, "cursor": {"stack": []}}]
        with mock.patch.object(DOC.requests, "post", side_effect=[mock.Mock(json=lambda p=p: p) for p in pages]):
            t, fermes = DOC.lire(f"voir https://app.notion.com/p/NBA-Rules-{i}?pvs=4 ici")
        self.assertEqual((t.strip().split("\n")[1:], fermes), (["Regles", "Matchs", "dedans", "Match 1 https://clipro.tv/player?publishJobID=a=", "Autre page"], []))
        with mock.patch.object(DOC.requests, "post", return_value=mock.Mock(json=lambda: {"recordMap": {"block": {}}})):
            self.assertEqual(DOC.lire(f"https://x.notion.site/Regles-{i}"), ("", [f"https://app.notion.com/p/{i}"]))

    def test_google(self):
        page = '<head><style>p{}</style></head><p>Clips <a href="https://www.google.com/url?q=https://drive.google.com/drive/folders/1X%3Fusp%3Dd&amp;sa=D">ici</a></p><p>Fin &amp; bon</p>'
        r = mock.Mock(content=page.encode(), headers={"Content-Type": "text/html; charset=utf-8"}, url="https://docs.google.com/document/d/x/export")
        doc = "https://docs.google.com/document/d/" + "a" * 30 + "/edit"
        with mock.patch.object(DOC.requests, "get", return_value=r):
            self.assertIn("Clips ici https://drive.google.com/drive/folders/1X?usp=d", DOC.lire(doc)[0])
        r.url = "https://accounts.google.com/v3/signin"
        with mock.patch.object(DOC.requests, "get", return_value=r):
            self.assertEqual(len(DOC.lire(doc)[1]), 1)


if __name__ == "__main__":
    unittest.main()
