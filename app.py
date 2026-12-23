"""Tınaztepe Akıllı Rotalama Ajanı: Streamlit + Folium arayüzü (K3).

Planlama mantığının tamamı core.planner.plan_route() içindedir (K2); bu dosya yalnızca arayüzdür.

Çalıştırma:
    python scripts/download_izmir_graph.py   # bir kez
    python scripts/download_gtfs.py          # bir kez
    streamlit run app.py
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

import folium
import networkx as nx
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from streamlit_folium import st_folium

import core.planner as planner_mod
from core.campus import ACTIVE_GATES, CAMPUS_CENTER, CAMPUS_STOPS, CLOSED_GATES
from core.planner import plan_route
from deploy_data import BUCA_GRAPH, prepare as prepare_data

st.set_page_config(page_title="Tınaztepe Akıllı Rotalama Ajanı", layout="wide")

NAVY = "#14213d"


def notice(text_html: str, bg: str = NAVY, fg: str = "#ffffff") -> None:
    """Düz, opak bilgi kutusu (ikon ve yarı saydam renk yok)."""
    st.markdown(f'<div style="background:{bg};color:{fg};padding:0.75rem 1rem;border-radius:4px;'
                f'margin:0 0 1rem 0;line-height:1.5;">{text_html}</div>', unsafe_allow_html=True)


# Hazır başlangıç noktaları (koordinatlar ESHOT GTFS durak konumlarından)
PRESETS = {
    "Şirinyer Aktarma Merkezi": (38.3903, 27.1488),
    "Buca Belediye Sarayı": (38.3905, 27.1632),
    "Buca Kooperatif Meydan": (38.3678, 27.1875),
    "Adatepe": (38.3852, 27.1853),
    "Evka-1 Pazaryeri": (38.3990, 27.1979),
    "Kozağaç": (38.3768, 27.1696),
    "Göksu": (38.3663, 27.1527),
    "Kemer Aktarma Merkezi": (38.4216, 27.1567),
    "Üçyol Metro": (38.4058, 27.1211),
    "Konak": (38.4189, 27.1287),
    "Halkapınar Metro": (38.4330, 27.1693),
    "Bornova": (38.4660, 27.2150),
    "Karşıyaka": (38.4592, 27.1100),
    "Gaziemir": (38.3190, 27.1330),
}
MAP_PICK = "Haritadan seç (haritaya tıkla)"
DAYS = {"Hafta içi": "weekday", "Cumartesi": "saturday", "Pazar": "sunday"}
WEATHER = {"Açık": "clear", "Yağmurlu": "rain", "Fırtına / sağanak": "storm"}
GATE_CHOICES = {"Otomatik (en hızlı açık kapı)": "auto"} | {g.label: k for k, g in ACTIVE_GATES.items()}
MODES = {"Araba": "car", "Toplu taşıma": "transit", "İkisini karşılaştır": "both"}
MODE_TR = {"car": "Araba", "transit": "Toplu taşıma"}
GATE_SHORT = {"hukuk": "Hukuk", "ust": "2. kapı", "durak": "Seçilen durak"}
STOP_AUTO = "Kampüse girişteki ilk durak (otomatik)"
STOP_CHOICES = [STOP_AUTO] + list(CAMPUS_STOPS)
COLOR = {"mdp": "#1f6feb", "baseline": "#d1242f"}


@st.cache_resource(show_spinner="Veri hazırlanıyor (ilk açılışta bir kez)...")
def _data_status() -> dict:
    """Canlı ortamda eksik veriyi repodaki arşivlerden tamamlar (bkz. deploy_data.py)."""
    return prepare_data()


@st.cache_data(show_spinner=False, max_entries=64)
def run_planner(lat: float, lon: float, hour: float, day_type: str, mode: str,
                weather: str, gate: str, dest_stop: str = "") -> dict:
    """plan_route sonucunu sözlük olarak önbelleğe alır (aynı sorgu ikinci kez hesaplanmaz)."""
    return plan_route(lat, lon, hour=hour, day_type=day_type, mode=mode,
                      weather=weather, gate=gate, dest_stop=dest_stop).to_dict()


DATA = _data_status()
# Önbellekli hazırlık yeniden çalışmasa da (ör. core modülü yeniden yüklendiğinde) Buca ağı yolu korunur
if DATA["road_graph"] == "buca":
    planner_mod.ROAD_PATH = BUCA_GRAPH
missing = DATA["missing"]
if missing:
    st.error("Veri dosyaları bulunamadı. Proje kökünde şu komutları çalıştırın:\n\n"
             + "\n".join(f"    {c}" for c in missing))
    st.stop()

# --------------------------------------------------------------------------- #
# Yan panel
# --------------------------------------------------------------------------- #
# "ROTA" başlığı: O harfi, ortasında kesikli şerit çizgisi olan halka bir yol.
ROAD_O_SVG = (
    '<svg viewBox="0 0 40 40" style="height:0.74em;width:0.74em;'
    'vertical-align:baseline;margin:0 0.03em;" aria-hidden="true">'
    '<circle cx="20" cy="20" r="15.5" fill="none" stroke="#6a717c" stroke-width="9"/>'
    '<circle cx="20" cy="20" r="15.5" fill="none" stroke="#ffd23f" stroke-width="1.6" '
    'stroke-dasharray="3.2 2.6"/>'
    "</svg>"
)
st.sidebar.markdown(
    '<div role="heading" aria-level="1" aria-label="ROTA" '
    'style="font-size:2.4rem;font-weight:800;letter-spacing:0.06em;line-height:1.1;'
    f'margin:0 0 0.6rem 0;">R{ROAD_O_SVG}TA</div>',
    unsafe_allow_html=True,
)

# --------------------------------------------------------------------------- #
# Giriş: kayıt / kurumsal başvuru / demo (DEMO: kayıtlar yalnızca bu oturumda tutulur)
# --------------------------------------------------------------------------- #
ORG_TYPES = {"Otobüs işletmesi (ESHOT vb.)": "bus", "Taksi / taksi durağı": "taxi"}
ROLE_TR = {"bireysel": "Bireysel", "kurumsal": "Kurumsal", "demo": "Demo"}
st.session_state.setdefault("auth", None)
st.session_state.setdefault("screen", "home")


def _go(screen: str) -> None:
    st.session_state.screen = screen
    st.rerun()


def _landing() -> None:
    st.markdown(
        '<div style="font-size:3.4rem;font-weight:800;letter-spacing:0.06em;line-height:1.1;'
        f'margin:1rem 0 0.4rem 0;">R{ROAD_O_SVG}TA</div>',
        unsafe_allow_html=True,
    )
    st.markdown("#### Tınaztepe Akıllı Rotalama Ajanı")
    st.caption("Trafik ve sefer gecikmesi belirsizliği altında DEÜ Tınaztepe Kampüsü'ne en güvenilir yol.")
    scr = st.session_state.screen

    if scr == "home":
        c1, c2 = st.columns(2, gap="large")
        with c1.container(border=True):
            st.markdown("### Bireysel kullanım")
            st.write("Öğrenci ve personel: kampüse araba ya da otobüsle en güvenilir rota ve hat önerisi.")
            if st.button("Kayıt ol", key="b_ind", type="primary", width="stretch"):
                _go("reg_ind")
        with c2.container(border=True):
            st.markdown("### Kurumsal kullanım")
            st.write("Otobüs işletmeleri ve taksiler: kampüs seferleri için rota planlama. "
                     "Başvurular tarafımızca onaylanır.")
            if st.button("Başvuru yap", key="b_org", type="primary", width="stretch"):
                _go("reg_org")
        st.write("")
        if st.button("Kayıt olmadan demo ile devam et", width="stretch"):
            st.session_state.auth = {"role": "demo", "name": "Demo kullanıcı", "status": "active"}
            st.rerun()

    elif scr == "reg_ind":
        st.markdown("### Bireysel kayıt")
        with st.form("f_ind"):
            name = st.text_input("Ad soyad")
            email = st.text_input("E-posta")
            pw = st.text_input("Şifre", type="password")
            ok = st.form_submit_button("Kayıt ol ve başla", type="primary")
        if ok:
            if not (name.strip() and "@" in email and len(pw) >= 6):
                st.error("Ad, geçerli bir e-posta ve en az 6 karakterli şifre gerekli.")
            else:
                st.session_state.auth = {"role": "bireysel", "name": name.strip(), "status": "active"}
                st.rerun()
        if st.button("Geri"):
            _go("home")

    elif scr == "reg_org":
        st.markdown("### Kurumsal başvuru")
        with st.form("f_org"):
            org = st.text_input("Kurum adı")
            org_type = st.selectbox("Kurum türü", list(ORG_TYPES))
            name = st.text_input("Yetkili ad soyad")
            email = st.text_input("Kurumsal e-posta")
            pw = st.text_input("Şifre", type="password")
            ok = st.form_submit_button("Başvuruyu gönder", type="primary")
        if ok:
            if not (org.strip() and name.strip() and "@" in email and len(pw) >= 6):
                st.error("Tüm alanlar, geçerli bir e-posta ve en az 6 karakterli şifre gerekli.")
            else:
                st.session_state.auth = {"role": "kurumsal", "name": org.strip(),
                                         "org_type": ORG_TYPES[org_type], "status": "pending"}
                st.rerun()
        if st.button("Geri"):
            _go("home")
    st.caption("Demo sürüm: kayıt bilgileri hiçbir yerde saklanmaz, yalnızca bu oturumda kullanılır.")


def _org_status(auth: dict) -> None:
    st.markdown(f"## {auth['name']}")
    if auth["status"] == "pending":
        notice("Başvurunuz alındı ve <b>onay bekliyor</b>. Onaylandığında kurumsal panel açılacak.")
        with st.expander("Yönetici onayı (yalnızca demo için)"):
            st.caption("Gerçek sistemde bu adım platform ekibi tarafından yapılır.")
            a, b = st.columns(2)
            if a.button("Onayla", type="primary", width="stretch"):
                auth["status"] = "active"
                st.rerun()
            if b.button("Reddet", width="stretch"):
                auth["status"] = "rejected"
                st.rerun()
    else:
        notice("Kaydınız <b>onaylanmadı</b>. Bilgilerinizi kontrol edip yeniden başvurabilirsiniz.", bg="#7a1c1c")
    if st.button("Başa dön"):
        st.session_state.auth = None
        _go("home")


AUTH = st.session_state.auth
if AUTH is None:
    _landing()
    st.stop()
if AUTH["role"] == "kurumsal" and AUTH["status"] != "active":
    _org_status(AUTH)
    st.stop()

st.sidebar.caption(f"{ROLE_TR[AUTH['role']]} · {AUTH['name']}")
if st.sidebar.button("Çıkış", width="stretch"):
    for k in ("auth", "results", "errors", "query"):
        st.session_state.pop(k, None)
    st.session_state.screen = "home"
    st.rerun()

# Rol bazında ulaşım seçenekleri: bireysel ve demo hepsini görür; kurumsalda işletme türüne göre
if AUTH["role"] == "kurumsal":
    if AUTH.get("org_type") == "taxi":
        ROLE_MODES = {"Taksi (araç)": "car"}
    else:
        ROLE_MODES = {"Otobüs (toplu taşıma)": "transit"}
else:
    ROLE_MODES = MODES
start_choice = st.sidebar.selectbox("Başlangıç noktası", [MAP_PICK] + list(PRESETS), index=1)
st.session_state.setdefault("clicked", None)
if start_choice == MAP_PICK:
    origin = st.session_state.clicked
    st.sidebar.caption("Haritada bir noktaya tıkla." if origin is None
                       else f"Seçilen nokta: {origin[0]:.5f}, {origin[1]:.5f}")
else:
    origin = PRESETS[start_choice]

now = datetime.now()
default_dep = (now + timedelta(minutes=15 - now.minute % 15)).time().replace(second=0, microsecond=0)
dep_t = st.sidebar.time_input("Yola çıkış saati", value=default_dep, step=900)
day_label = st.sidebar.radio("Gün", list(DAYS), index=0 if now.weekday() < 5 else (1 if now.weekday() == 5 else 2),
                             horizontal=True)
mode_label = st.sidebar.radio("Ulaşım türü", list(ROLE_MODES), horizontal=True)
weather_label = st.sidebar.selectbox("Hava durumu", list(WEATHER))
# Kapı seçimi yok: araba/taksi en uygun açık kapıya gider; otobüste kampüs içi iniş durağı seçilir
if ROLE_MODES.get(mode_label) in ("transit", "both"):
    stop_label = st.sidebar.selectbox("Kampüste ineceğin durak", STOP_CHOICES)
else:
    stop_label = STOP_AUTO
    st.sidebar.caption("Varış: DEÜ Tınaztepe Kampüsü (en uygun açık kapı otomatik seçilir)")
go = st.sidebar.button("Rotayı hesapla", type="primary", width="stretch", disabled=origin is None)

st.sidebar.divider()
st.sidebar.caption(
    "Kampüse yalnızca iki açık kapıdan girilir: **Hukuk Fakültesi Kapısı** ve **Üst/Doğu Kapısı**. "
    "Batı Kapısı Buca Metrosu inşaatı nedeniyle kapalıdır."
)
st.sidebar.caption("Veri: OpenStreetMap yol ağı · ESHOT, İZBAN, Metro, Tramvay GTFS · İZBB İZUM açık verileri")

hour = dep_t.hour + dep_t.minute / 60
day_type = DAYS[day_label]
weather = WEATHER[weather_label]
gate = "auto"
dest_stop = "" if stop_label == STOP_AUTO else stop_label
mode = ROLE_MODES[mode_label]

# --------------------------------------------------------------------------- #
# Hesaplama
# --------------------------------------------------------------------------- #
st.title("Tınaztepe Akıllı Rotalama Ajanı")
st.caption("İzmir'in herhangi bir noktasından DEÜ Tınaztepe Kampüsü'ne, trafik ve sefer gecikmesi "
           "belirsizliği altında **beklenen varış süresini en aza indiren** MDP rotası; klasik Dijkstra ile "
           "karşılaştırmalı.")
if DATA["road_graph"] == "buca":
    notice("Bu sürümde araba rotaları <b>Buca yol ağı</b> ile hesaplanıyor; Buca dışından başlayan "
           "araba rotaları bulunamayabilir. Toplu taşıma tüm İzmir'i kapsar.")

# Yüklenme ekranı: "ROTA hesaplanıyor", O harfi (yol halkası) tekerlek gibi döner.
LOADER_HTML = (
    "<style>@keyframes rota-spin{to{transform:rotate(360deg)}}"
    ".rota-loader{position:fixed;inset:0;z-index:999990;display:flex;align-items:center;"
    "justify-content:center;background:rgba(14,17,23,.55);}"
    ".rota-card{background:#161a22;border:1px solid #2b313c;border-radius:16px;padding:1.6rem 2.2rem;"
    "text-align:center;}"
    ".rota-word{font-size:3.2rem;font-weight:800;letter-spacing:.06em;line-height:1.1;color:#fafafa;}"
    ".rota-word svg,[aria-label=\"ROTA\"] svg{animation:rota-spin 1.1s linear infinite;transform-origin:50% 50%;}"
    ".rota-sub{margin-top:.5rem;color:#c9ced6;font-size:1.05rem;}</style>"
    '<div class="rota-loader" role="status" aria-live="polite"><div class="rota-card">'
    f'<div class="rota-word">R{ROAD_O_SVG}TA</div>'
    '<div class="rota-sub">Rota hesaplanıyor…</div></div></div>'
)

if go and origin is not None:
    modes = ["car", "transit"] if mode == "both" else [mode]
    results, errors = {}, {}
    loader = st.empty()
    loader.markdown(LOADER_HTML, unsafe_allow_html=True)
    try:
        for m in modes:
            try:
                results[m] = run_planner(origin[0], origin[1], hour, day_type, m, weather, gate,
                                         dest_stop if m == "transit" else "")
            except ValueError as e:
                errors[m] = str(e)
            except nx.NetworkXException:
                errors[m] = ("Bu başlangıç noktasından kampüse yol ağında bağlantı bulunamadı "
                             "(nokta yüklü yol ağının dışında olabilir).")
    finally:
        loader.empty()
    st.session_state.scroll_to_result = True
    st.session_state.results = results
    st.session_state.errors = errors
    st.session_state.query = dict(origin=origin, time=dep_t.strftime("%H:%M"), day=day_label,
                                  weather=weather_label)

results: dict = st.session_state.get("results", {})
errors: dict = st.session_state.get("errors", {})

# --------------------------------------------------------------------------- #
# Harita
# --------------------------------------------------------------------------- #
col_map = st.container()

with col_map:
    fmap = folium.Map(location=list(CAMPUS_CENTER), zoom_start=13, control_scale=True, tiles="OpenStreetMap")
    for g in ACTIVE_GATES.values():
        folium.Marker([g.lat, g.lon], tooltip=f"Açık giriş: {g.label}",
                      icon=folium.Icon(color="darkgreen", icon="door-open", prefix="fa")).add_to(fmap)
    for g in CLOSED_GATES.values():
        folium.Marker([g.lat, g.lon], tooltip=f"Kapalı: {g.label}",
                      icon=folium.Icon(color="red", icon="ban", prefix="fa")).add_to(fmap)
    if origin:
        folium.Marker(origin, tooltip="Başlangıç",
                      icon=folium.Icon(color="green", icon="play", prefix="fa")).add_to(fmap)

    show_baseline = True
    if results:
        show_baseline = st.checkbox("Klasik Dijkstra rotasını da göster", value=True)
        bounds = []
        for m, r in results.items():
            dash = None if m == "car" else "1 0"
            same = abs(r["expected_min"] - r["baseline_expected_min"]) < 0.05
            # Süreler eşitse iki yöntem eşdeğer rota buluyor; ikinci çizgi yalnızca kafa karıştırır
            if show_baseline and r["baseline_coords"] and not same:
                folium.PolyLine(r["baseline_coords"], color=COLOR["baseline"], weight=4, opacity=0.8,
                                dash_array="8 6",
                                tooltip=f"Klasik Dijkstra ({MODE_TR[m]}): {r['baseline_expected_min']:.1f} dk"
                                ).add_to(fmap)
            if r["coords"]:
                folium.PolyLine(r["coords"], color=COLOR["mdp"] if m == "car" else "#8250df",
                                weight=6, opacity=0.85, dash_array=dash,
                                tooltip=f"MDP ajanı ({MODE_TR[m]}): {r['expected_min']:.1f} dk").add_to(fmap)
                bounds += r["coords"]
        if bounds:
            lats, lons = [p[0] for p in bounds], [p[1] for p in bounds]
            fmap.fit_bounds([[min(lats), min(lons)], [max(lats), max(lons)]], padding=(20, 20))

    out = st_folium(fmap, height=620, use_container_width=True, returned_objects=["last_clicked"], key="map")
    if start_choice == MAP_PICK and out and out.get("last_clicked"):
        c = (out["last_clicked"]["lat"], out["last_clicked"]["lng"])
        if c != st.session_state.clicked:
            st.session_state.clicked = c
            st.rerun()
    st.caption("Mavi çizgi: MDP ajanı (araba) · Mor çizgi: MDP ajanı (toplu taşıma) · "
               "Kırmızı kesikli çizgi: klasik Dijkstra · Yeşil işaret: açık kapı · Kırmızı işaret: kapalı kapı")

# --------------------------------------------------------------------------- #
# Sonuç paneli
# --------------------------------------------------------------------------- #
st.markdown('<div id="rota-sonuc"></div>', unsafe_allow_html=True)
with st.container():
    for m, msg in errors.items():
        st.warning(f"{MODE_TR[m]}: {msg}")

    if not results:
        if not errors:
            notice("Soldan başlangıç noktasını, saati ve ulaşım türünü seç; <b>Rotayı hesapla</b>'ya bas.")
            st.markdown(
                "**Nasıl çalışır?**\n"
                "1. **Veri:** OSM yol ağı, ESHOT/İZBAN/Metro/Tramvay tarifeleri, İzmir Büyükşehir Belediyesi (İZUM) açık verileri.\n"
                "2. **Belirsizlik:** her yol parçası/sefer için gün ve saate göre hafif/ağır trafik, "
                "zamanında/rötarlı olasılıkları.\n"
                "3. **Karar:** MDP, geriye doğru Value Iteration ile her durumda beklenen süreyi en aza "
                "indiren eylemi seçer. Aynı model, klasik Dijkstra'nın rotasını da değerlendirir."
            )
    else:
        q = st.session_state.query
        st.caption(f"{q['day']} · {q['time']} · {q['weather']}")

        if len(results) == 2:
            best_mode = min(results, key=lambda k: results[k]["expected_min"])
            notice(f"<b>Daha hızlı seçenek: {MODE_TR[best_mode]}</b> "
                   f"({results[best_mode]['expected_min']:.0f} dk beklenen)")
            st.dataframe(pd.DataFrame([{
                "Tür": MODE_TR[m],
                "Kapı": GATE_SHORT.get(r["gate_key"], r["gate_key"]),
                "MDP (dk)": round(r["expected_min"], 1),
                "Dijkstra (dk)": round(r["baseline_expected_min"], 1),
                "İyileşme": f"%{r['improvement_pct']:+.1f}",
            } for m, r in results.items()]), hide_index=True, width="stretch")

        cols = st.columns(len(results), gap="medium")
        for col, (m, r) in zip(cols, results.items()):
            with col.container(border=True):
                st.markdown(f"#### {MODE_TR[m]} → {r['entry_gate']}")
                c1, c2 = st.columns(2)
                diff = r["expected_min"] - r["baseline_expected_min"]
                c1.metric("MDP", f"{r['expected_min']:.0f} dk",
                          delta=f"{diff:+.1f} dk" if abs(diff) >= 0.05 else None,
                          delta_color="inverse", help="MDP ajanının beklenen varış süresi")
                c2.metric("Dijkstra", f"{r['baseline_expected_min']:.0f} dk",
                          help="Klasik Dijkstra'nın trafiksiz en kısa süreli rotasının o saatteki beklenen süresi")
                if abs(diff) < 0.05:
                    st.markdown("**Fark yok:** iki yöntem de aynı beklenen süreyi buluyor. Bu yolculukta "
                                "kaçınılacak riskli bir aktarma yok (aynı rota → aynı sonuç).")
                    if m == "transit":
                        st.caption("Ajanın fark yarattığı yolculuklar: Gaziemir (17:30), Karşıyaka (08:00), "
                                   "Kemer Aktarma Merkezi (08:00), Evka-1 Pazaryeri (17:30), hafta içi. "
                                   "Yağmurda Karşıyaka (17:30) da eklenir.")
                else:
                    st.markdown(f"**İyileşme:** %{r['improvement_pct']:+.1f} "
                                f"(MDP {r['expected_min']:.1f} dk, Dijkstra {r['baseline_expected_min']:.1f} dk)")
                extra = f"Mesafe {r['distance_km']:.1f} km · " if r["distance_km"] else ""
                st.caption(f"{extra}Trafiksiz süre {r['free_flow_min']:.1f} dk · "
                           f"belirsizliğin eklediği {r['delay_min']:+.1f} dk")
                if r["lines"]:
                    st.markdown("**Hatlar:** " + " → ".join(r["lines"]))
                    if abs(diff) >= 0.05 and r.get("baseline_lines"):
                        st.markdown("**Dijkstra'nın hatları:** " + " → ".join(r["baseline_lines"]))
                for step in r["steps"]:
                    st.markdown(f"- {step}")
                if r.get("traffic_source"):
                    st.caption(f"Trafik verisi: {r['traffic_source']}")

        st.download_button("Sonucu JSON olarak indir",
                           json.dumps(results, ensure_ascii=False, indent=2),
                           file_name="rota_sonucu.json", mime="application/json")

    # Yeni hesaplamadan sonra sayfa sonuç bölümüne kayar.
    if st.session_state.pop("scroll_to_result", False):
        components.html(
            "<script>const d=window.parent.document;"
            "const go=()=>{const el=d.getElementById('rota-sonuc');"
            "if(el){el.scrollIntoView({behavior:'smooth',block:'start'});}};"
            "setTimeout(go,300);setTimeout(go,1200);</script>",
            height=0,
        )
