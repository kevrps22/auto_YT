"""python youtube/test_relais.py   (campagne ou Thinkerview : rien ne sort)"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import soir as S
import entretiens as T
import quotidien as Q


class Relais(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.partis = []
        for c in (mock.patch.multiple(S.C, MEDIA=t, OUT=t / "out", SRC=t / "src", OUT_HABILLE=t / "h"),
                  mock.patch.multiple(S, JOURNAL=t / "publies.json", LOG=t / "soir.log", attendre_reseau=lambda *_: True),
                  mock.patch.object(Q.E, "DOSSIER", t / "campagnes"), mock.patch.object(Q.F, "AUTO", t / "auto"),
                  mock.patch.object(Q.CT, "passer", lambda _: None), mock.patch.object(Q.CR, "connecte", lambda: True),
                  mock.patch.object(Q.time, "sleep"), mock.patch.object(S.C, "charger_env"), mock.patch.object(S.C, "publiable", lambda _: True),
                  mock.patch.object(T.P, "publier", lambda vid, n, **k: self.partis.append(f"{vid}_{n}") or "https://youtu.be/x"),
                  mock.patch.object(T, "deja_en_ligne", lambda _: False), mock.patch.dict(os.environ, {"CLIPPER_FORMAT": "brut"})):
            c.start()
            self.addCleanup(c.stop)
        for nom in ("dailymotion", "instagram", "facebook"):
            c = mock.patch.object(__import__(nom), "actif", lambda: False)
            c.start()
            self.addCleanup(c.stop)
        # soir.py, lance comme programme, et le module « soir » des autres sont le meme ici
        (t / "out").mkdir()
        (t / "out" / "abc_1.mp4").write_bytes(b"x")
        (t / "out" / "abc.json").write_text(json.dumps({"id": "abc", "titre": "Invite", "clips": [{"fichier": "abc_1.mp4", "titre": "Idee", "score": 80}]}))

    def lancer(self, *args):
        with mock.patch.object(sys, "argv", ["soir.py", *args]):
            S.main()

    def clip_de_campagne(self):
        d = Q.E.DOSSIER / "nba-france"
        d.mkdir(parents=True)
        (d / "a.mp4").write_bytes(b"x")
        Q.E.ecrire(d / "a.json", {"campagne": "nba-france", "source": "l", "genere": "", "clips": [
            {"fichier": "a.mp4", "titre": "Tir", "score": 90, "jeton": "aaa", "etat": "accepte", "legendes": {}}]})

    def envoyer(self, f, clip, session, campagne, posts):
        self.partis.append("campagne")
        posts["youtube"] = {"url": "u", "soumis": True}

    def test_qui_prend_le_creneau(self):
        self.clip_de_campagne()
        for pret, attendu in (((None, "la campagne n'accepte plus de clips"), ["abc_1"]), (("cmp_1", None), ["campagne"]),
                              (Q.requests.ConnectionError(), ["abc_1"])):
            self.partis.clear()
            effet = {"side_effect": pret} if isinstance(pret, Exception) else {"return_value": pret}
            with mock.patch.object(Q, "_pret", **effet), mock.patch.object(Q, "_envoyer", self.envoyer):
                self.lancer("--publier")
            self.assertEqual(self.partis, attendu)

    def test_sans_clip_de_campagne(self):
        self.lancer("--publier")
        self.assertEqual(self.partis, ["abc_1"])

    def test_deux_par_jour_au_plus(self):
        S.ecrire_journal({str(i): {"date": str(T.date.today())} for i in range(2)})
        self.lancer("--publier")
        self.assertEqual(self.partis, [])

    def test_sans_reseau_rien_ne_bascule(self):
        self.clip_de_campagne()
        with mock.patch.object(S, "attendre_reseau", lambda *_: False):
            self.lancer("--publier")
        self.assertEqual(self.partis, [])

    def test_la_reserve_se_fait_meme_si_les_campagnes_plantent(self):
        fait = []
        with mock.patch.object(Q, "approvisionner", side_effect=ValueError("x")), mock.patch.object(T, "approvisionner", fait.append):
            self.lancer("--approvisionner")
        self.assertEqual(fait, [False])

    def test_reserve(self):
        index = {"clips": [1, 2]}
        with mock.patch.object(T, "candidates", lambda: [{"id": "v", "titre": "t", "vues": 1}]), \
                mock.patch.object(T.shutil, "disk_usage", lambda _: mock.Mock(free=6e9)), \
                mock.patch.multiple(T.G, envoyer=mock.Mock(return_value="v"), suivre=lambda _: {"conclusion": "success"}, recuperer=lambda _: index):
            T.approvisionner()
            self.assertEqual(T.G.envoyer.call_count, 1)
            with mock.patch.object(S, "stock", lambda: [0] * 3):        # la reserve tient : rien a faire
                T.approvisionner()
            self.assertEqual(T.G.envoyer.call_count, 1)


if __name__ == "__main__":
    unittest.main()
