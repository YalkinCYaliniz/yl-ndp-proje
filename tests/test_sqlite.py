import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime

from randevu.depo import Depo
from randevu.odeme import KartOdeme
from randevu.ornek_veri import ornek_veri


def zengin_veri():
    """Her tür kayıt içeren örnek durum: onay, ödeme, kabul, reçete, 'gelmedi' cezası, doktor hizmet seçimi."""
    uyg = ornek_veri()
    ali, veli, ayse = uyg.kullanicilar[1], uyg.kullanicilar[2], uyg.kullanicilar[3]
    zeynep = uyg.kullanicilar[6]
    merkez = uyg.kurum.hastaneler[0]
    dahiliye = merkez.klinikler[0]
    hizmet = dahiliye.hizmetler[0]
    r1 = ali.randevu_al(uyg.sistem, merkez, dahiliye, ayse, hizmet, datetime(2026, 10, 28, 9, 0))
    ayse.randevu_onayla(r1)
    zeynep.hasta_kabul(r1, zaman=datetime(2026, 10, 28, 9, 5), odeme=KartOdeme(3))
    ayse.recete_yaz(r1, ["Parol", "C Vitamini"], "Dinlenin")
    r2 = veli.randevu_al(uyg.sistem, merkez, dahiliye, ayse, hizmet, datetime(2026, 10, 28, 11, 0))
    ayse.randevu_onayla(r2)
    zeynep.hasta_gelmedi(r2, zaman=datetime(2026, 10, 28, 11, 5))      # veli'ye ceza yazılır
    uyg.sistem.randevu_olustur(ali, merkez, dahiliye, ayse, hizmet, datetime(2026, 10, 29, 10, 0))   # bekleyen
    return uyg


class DepoTest(unittest.TestCase):
    def setUp(self):
        self.klasor = tempfile.mkdtemp()
        self.dosya = os.path.join(self.klasor, "veri.db")
        self.depo = Depo(self.dosya)

    def test_var_mi(self):
        self.assertFalse(self.depo.var_mi())
        self.depo.kaydet(ornek_veri())
        self.assertTrue(self.depo.var_mi())

    def test_bos_veritabani_dosyasi_veri_sayilmaz(self):
        sqlite3.connect(self.dosya).close()             # tablosuz, boş dosya
        self.assertFalse(self.depo.var_mi())

    def test_tablolar_olusur(self):
        self.depo.kaydet(ornek_veri())
        with sqlite3.connect(self.dosya) as b:
            adlar = {s[0] for s in b.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for tablo in ("kullanicilar", "hastaneler", "klinikler", "hizmetler", "klinik_doktor",
                      "klinik_personel", "doktor_hizmet", "musaitlik", "randevular", "randevu_ilac", "gorevler"):
            self.assertIn(tablo, adlar)

    def test_sqlite_ile_geri_gelen_veri_birebir_ayni(self):
        uyg = zengin_veri()
        self.depo.kaydet(uyg)
        yeni = self.depo.yukle()
        self.assertEqual(self.depo._veri_olustur(yeni), self.depo._veri_olustur(uyg))

    def test_randevu_durumlari_odeme_ve_recete_korunur(self):
        self.depo.kaydet(zengin_veri())
        yeni = self.depo.yukle()
        r1, r2, r3 = yeni.sistem.randevular
        self.assertEqual(r1.durum.name, "ONAYLANDI")
        self.assertTrue(r1.odendi_mi)
        self.assertAlmostEqual(r1.odenen_tutar, 500 * 1.04)          # 3 taksit kart komisyonu
        self.assertEqual(r1.recete.ilaclar, ("Parol", "C Vitamini"))
        self.assertEqual(r1.recete.doktor_notu, "Dinlenin")
        self.assertTrue(r2.gelmedi_mi)
        self.assertEqual(r3.durum.name, "BEKLIYOR")
        self.assertIsNone(r3.recete)

    def test_ceza_sifre_ve_yoneticiler_korunur(self):
        self.depo.kaydet(zengin_veri())
        yeni = self.depo.yukle()
        veli = yeni.kullanicilar[2]
        self.assertIsNotNone(veli.ceza_bitis)
        self.assertTrue(yeni.kullanicilar[1].sifre_dogru_mu("123456"))
        self.assertFalse(yeni.kullanicilar[1].sifre_dogru_mu("yanlis"))
        hastane_yoneticileri = [k for k in yeni.kullanicilar if k.rol() == "Hastane Yöneticisi"]
        self.assertTrue(hastane_yoneticileri and all(k.hastane is not None for k in hastane_yoneticileri))

    def test_kullanici_sirasi_korunur(self):
        uyg = ornek_veri()
        self.depo.kaydet(uyg)
        self.assertEqual([k.tc_no for k in self.depo.yukle().kullanicilar], [k.tc_no for k in uyg.kullanicilar])

    def test_ikinci_kayit_onceki_veriyi_gunceller(self):
        uyg = zengin_veri()
        self.depo.kaydet(uyg)
        hastane = uyg.kurum.hastaneler[-1]
        uyg.hastane_sil(hastane)
        self.depo.kaydet(uyg)
        yeni = self.depo.yukle()
        self.assertEqual(len(yeni.kurum.hastaneler), len(uyg.kurum.hastaneler))
        self.assertNotIn(hastane.ad, [h.ad for h in yeni.kurum.hastaneler])

    def test_yazma_hatasinda_eski_veri_korunur(self):
        uyg = ornek_veri()
        self.depo.kaydet(uyg)
        bozuk = self.depo._veri_olustur(uyg)
        bozuk["kullanicilar"].append(dict(bozuk["kullanicilar"][0]))   # aynı TC iki kez: birincil anahtar hatası
        with self.assertRaises(sqlite3.IntegrityError):
            self.depo._yaz(bozuk)
        self.assertEqual(len(self.depo.yukle().kullanicilar), len(uyg.kullanicilar))


class IlkAcilisTest(unittest.TestCase):
    """app içe aktarılınca veritabanı yoksa demo verisiyle oluşturulur, varsa dokunulmaz."""

    KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def _uygulamayi_ac(self, db):
        kod = f"import sys; sys.path.insert(0, {self.KOK!r}); import app"
        env = dict(os.environ, RANDEVU_DB=db)
        subprocess.run([sys.executable, "-c", kod], env=env, check=True, capture_output=True)

    def test_veritabani_demo_kullanicilarla_olusur_ve_sonra_korunur(self):
        db = os.path.join(tempfile.mkdtemp(), "veri.db")
        self.assertFalse(os.path.exists(db))
        self._uygulamayi_ac(db)
        with sqlite3.connect(db) as b:
            adet = b.execute("SELECT COUNT(*) FROM kullanicilar").fetchone()[0]
            adlar = {r[0] for r in b.execute("SELECT kullanici_adi FROM kullanicilar")}
            b.execute("UPDATE kullanicilar SET ad = 'Degistirildi' WHERE kullanici_adi = 'ali.demir'")
        self.assertEqual(adet, len(ornek_veri().kullanicilar))
        for ad in ("mehmet.kaya", "ayse.yilmaz", "ali.demir", "zeynep.acar"):
            self.assertIn(ad, adlar)
        self._uygulamayi_ac(db)                  # ikinci açılış: demo verisi yeniden yazılmaz
        with sqlite3.connect(db) as b:
            self.assertEqual(b.execute("SELECT ad FROM kullanicilar WHERE kullanici_adi = 'ali.demir'").fetchone()[0],
                             "Degistirildi")


if __name__ == "__main__":
    unittest.main()
