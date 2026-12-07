import unittest

import app as uygulama_modulu
from randevu.ornek_veri import ornek_veri


class ArayuzTest(unittest.TestCase):
    def setUp(self):
        uygulama_modulu.uyg = ornek_veri()      # her testte temiz veri
        uygulama_modulu.depo = None             # testler dosyaya yazmasın
        self.istemci = uygulama_modulu.app.test_client()

    def giris(self, sira):
        self.istemci.post(f"/giris/{sira}", data={"sifre": "123456"})

    def test_giris_sayfasi(self):
        self.assertEqual(self.istemci.get("/").status_code, 200)

    def test_her_rol_paneli_acilir(self):
        for sira in range(4):       # admin, ali, veli, doktor
            self.giris(sira)
            self.assertEqual(self.istemci.get("/panel").status_code, 200)

    def test_saat_tablosu_ve_randevu_akisi(self):
        self.giris(1)
        sayfa = self.istemci.get("/panel?h=0&k=0&d=0&s=0&tarih=2026-10-28").get_data(as_text=True)
        self.assertIn("slot bos", sayfa)
        self.istemci.post("/hasta/randevu-al", data={
            "h": 0, "k": 0, "d": 0, "s": 0, "zaman": "2026-10-28T09:00:00"})
        sayfa = self.istemci.get("/panel?h=0&k=0&d=0&s=0&tarih=2026-10-28").get_data(as_text=True)
        self.assertIn("slot dolu", sayfa)
        self.assertIn("Bekliyor", sayfa)

    def test_hasta_musait_gunleri_gorur(self):
        self.giris(1)
        sayfa = self.istemci.get("/panel?h=0&k=0&d=0&s=0").get_data(as_text=True)
        self.assertIn("28.10.2026", sayfa)
        self.assertIn("12 boş", sayfa)

    def test_doktor_takvimi(self):
        self.giris(3)
        sayfa = self.istemci.get("/panel").get_data(as_text=True)
        self.assertIn("Takvimim", sayfa)
        self.assertIn("slot bos", sayfa)

    def test_doktor_musaitlik_ekler_ve_siler(self):
        self.giris(3)
        doktor = uygulama_modulu.uyg.doktorlar()[0]
        onceki = len(doktor.musaitlik)
        self.istemci.post("/doktor/musaitlik", data={
            "baslangic": "2026-11-05T09:00", "bitis": "2026-11-05T12:00"})
        self.assertEqual(len(doktor.musaitlik), onceki + 1)
        sayfa = self.istemci.get("/panel").get_data(as_text=True)
        self.assertIn("05.11.2026", sayfa)
        self.istemci.post(f"/doktor/musaitlik-sil/{onceki}")
        self.assertEqual(len(doktor.musaitlik), onceki)

    def test_asistan_randevu_alirken_gorunur(self):
        self.giris(1)
        sayfa = self.istemci.get("/panel?h=0&k=0").get_data(as_text=True)
        self.assertIn("Asistan: Elif Aydın", sayfa)

    def test_asistan_ve_hemsire_paneli(self):
        for sira in (5, 6):
            self.giris(sira)
            self.assertEqual(self.istemci.get("/panel").status_code, 200)
        self.giris(5)
        self.assertIn("Ayşe Yılmaz", self.istemci.get("/panel").get_data(as_text=True))

    def test_admin_asistani_baska_doktora_tasir(self):
        self.giris(0)
        uyg = uygulama_modulu.uyg
        asistan = uyg.kullanicilar[5]
        can = uyg.kullanicilar[4]
        # önce Kardiyoloji'ye ata (Can orada), sonra Can'a bağla
        klinik_sira = [k.ad for _, k in uygulama_modulu.tum_klinikler()].index("Kardiyoloji")
        personel_sira = uygulama_modulu.personeller().index(asistan)
        self.istemci.post("/admin/personel-ata", data={"personel": personel_sira, "klinik": klinik_sira})
        asistan_sira = [p for p in uygulama_modulu.personeller() if isinstance(p, type(asistan))].index(asistan)
        doktor_sira = uyg.doktorlar().index(can)
        self.istemci.post("/admin/asistan-bagla", data={"asistan": asistan_sira, "doktor": doktor_sira})
        self.assertIs(asistan.doktor, can)

    def test_admin_asistani_ayirir(self):
        self.giris(0)
        uyg = uygulama_modulu.uyg
        elif_ = uyg.kullanicilar[5]
        asistanlar = [p for p in uygulama_modulu.personeller() if isinstance(p, type(elif_))]
        self.istemci.post("/admin/asistan-ayir", data={"asistan": asistanlar.index(elif_)})
        self.assertIsNone(elif_.doktor)

    def test_hasta_birden_fazla_asistani_gorur(self):
        self.giris(1)
        sayfa = self.istemci.get("/panel?h=0&k=1&d=0").get_data(as_text=True)    # Merkez/Kardiyoloji/Can
        self.assertIn("Asistan: Burak Şen, Derya Kurt", sayfa)

    def test_admin_personel_kaydeder_ve_ayni_tc_reddedilir(self):
        self.giris(0)
        veri = {"tur": "asistan", "ad": "Yeni", "soyad": "Asistan", "tc": "99999999999"}
        self.istemci.post("/admin/personel", data=veri)
        sayi = len(uygulama_modulu.uyg.kullanicilar)
        self.istemci.post("/admin/personel", data=veri)
        self.assertEqual(len(uygulama_modulu.uyg.kullanicilar), sayi)

    def test_yetkisiz_islem_engellenir(self):
        self.giris(1)       # hasta, admin işlemi dener
        onceki = len(uygulama_modulu.uyg.kurum.hastaneler)
        self.istemci.post("/admin/hastane", data={"ad": "X", "acilis": "08:00", "kapanis": "17:00"})
        self.assertEqual(len(uygulama_modulu.uyg.kurum.hastaneler), onceki)

    def test_admin_hastane_ekler(self):
        self.giris(0)
        onceki = len(uygulama_modulu.uyg.kurum.hastaneler)
        self.istemci.post("/admin/hastane", data={"ad": "Yeni", "acilis": "08:00", "kapanis": "17:00"})
        self.assertEqual(len(uygulama_modulu.uyg.kurum.hastaneler), onceki + 1)

    def test_klinik_hemsiresi_modelde_sadece_hasta_kabul_yetkililer(self):
        dahiliye = uygulama_modulu.uyg.kurum.hastaneler[0].klinikler[0]      # Merkez / Dahiliye
        self.assertEqual([h.tam_ad for h in dahiliye.hemsireler], ["Zeynep Acar"])    # Elif (asistan) listede yok
        self.assertEqual(dahiliye.hemsire_metni, "Hemşire: Zeynep Acar")
        kardiyoloji = uygulama_modulu.uyg.kurum.hastaneler[0].klinikler[1]   # hemşiresi olmayan klinik
        self.assertEqual(kardiyoloji.hemsire_metni, "")

    def test_hasta_ekraninda_doktorla_birlikte_klinik_hemsiresi_gorunur(self):
        self.giris(1)                                                      # Ali (hasta)
        doktor_secimi = self.istemci.get("/panel?h=0&k=0").get_data(as_text=True)
        self.assertIn("Asistan: Elif Aydın", doktor_secimi)
        self.assertIn("Hemşire: Zeynep Acar", doktor_secimi)
        hizmet_secimi = self.istemci.get("/panel?h=0&k=0&d=0").get_data(as_text=True)
        self.assertIn("Hemşire: Zeynep Acar", hizmet_secimi)
        arama = self.istemci.get("/panel?q=ayse").get_data(as_text=True)
        self.assertIn("Hemşire: Zeynep Acar", arama)

    def test_ana_sayfa_kullanici_listesi_gostermez(self):
        # Ana sayfa giriş formudur; kullanıcı grupları yalnızca ?grup= adresiyle açılır
        ana = self.istemci.get("/").get_data(as_text=True)
        self.assertIn("kullanici_adi", ana)
        self.assertNotIn("Demo hesapları", ana)
        self.assertNotIn("Ali Demir", ana)

    def test_grup_sayfasi_uc_grup(self):
        sayfa = self.istemci.get("/?grup=admin").get_data(as_text=True)
        for baslik in ("Admin", "Personeller", "Kullanıcılar"):
            self.assertIn(baslik, sayfa)

    def test_personel_kategori_secimi(self):
        asistan = self.istemci.get("/?grup=personel&rol=Asistan").get_data(as_text=True)
        self.assertIn("Elif Aydın", asistan)
        self.assertNotIn('href="/giris/3"', asistan)      # Ayşe (doktor) listede yok
        self.assertNotIn("Zeynep Acar", asistan)
        doktor = self.istemci.get("/?grup=personel&rol=Doktor").get_data(as_text=True)
        self.assertIn('href="/giris/3"', doktor)
        self.assertNotIn('href="/giris/5"', doktor)       # Elif (asistan) listede yok
        for rol in ("Hemşire", "Teknisyen"):
            self.assertIn(f'value="{rol}"', self.istemci.get("/?grup=personel").get_data(as_text=True))

    def test_hicbir_sayfada_emoji_yok(self):
        import re
        emoji = re.compile("[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F\u200D]")
        for yol in ("/", "/?grup=personel", "/?grup=admin", "/?grup=kullanici"):
            self.assertIsNone(emoji.search(self.istemci.get(yol).get_data(as_text=True)))
        for sira in (0, 1, 3, 5):
            self.giris(sira)
            self.assertIsNone(emoji.search(self.istemci.get("/panel").get_data(as_text=True)))

    def test_grup_listeleri(self):
        admin = self.istemci.get("/?grup=admin").get_data(as_text=True)
        self.assertIn("Mehmet Kaya", admin)
        self.assertNotIn("Ali Demir", admin)
        personel = self.istemci.get("/?grup=personel").get_data(as_text=True)
        for ad in ("Ayşe Yılmaz", "Elif Aydın", "Zeynep Acar", "Can Er"):
            self.assertIn(ad, personel)
        self.assertNotIn("Mehmet Kaya", personel)
        kullanici = self.istemci.get("/?grup=kullanici").get_data(as_text=True)
        self.assertIn("Ali Demir", kullanici)
        self.assertNotIn("Ayşe Yılmaz", kullanici)


if __name__ == "__main__":
    unittest.main()
