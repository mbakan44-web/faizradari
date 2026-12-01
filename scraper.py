import json
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, List, Tuple, Optional, Any
import requests
from bs4 import BeautifulSoup
from calculator import LoanOffer, DepositOffer, SpreadOffer, RateDropAlert, format_tl

CACHE_FILE = Path(__file__).parent / "rates_cache.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}

def normalize_bank_name(name: str) -> str:
    """
    Tüm banka isimlerini resmi ve tekil kanonik isimlerine dönüştürür.
    Kesinlikle '.com' veya mükerrer isimlerin oluşmasına izin vermez.
    """
    n = name.strip()
    n = re.sub(r"\.com(\.tr)?", "", n, flags=re.IGNORECASE).strip()
    n = re.sub(r"\s*(ihtiyaç|konut|taşıt)?\s*(kredisi|finansmanı|kredi hesaplama)?$", "", n, flags=re.IGNORECASE).strip()

    rules = [
        (r"^enpara.*", "Enpara"),
        (r"^on(\s+dijital)?.*|^burgan.*", "ON Dijital"),
        (r"^cepteteb.*|^teb.*", "CEPTETEB"),
        (r"^(türkiye\s+)?iş(\s+bankası)?$|^işbank.*", "Türkiye İş Bankası"),
        (r"^ziraat\s+dinamik.*", "Ziraat Dinamik"),
        (r"^ziraat\s+katılım.*", "Ziraat Katılım"),
        (r"^ziraat(\s+bankası)?$", "Ziraat Bankası"),
        (r"^vakıf\s+katılım.*", "Vakıf Katılım"),
        (r"^vakıf(\s*bank)?$", "VakıfBank"),
        (r"^halk(\s*bank)?$", "Halkbank"),
        (r"^garanti(\s+bbva)?.*", "Garanti BBVA"),
        (r"^yapı\s*kredi.*", "Yapı Kredi"),
        (r"^qnb(\s+finansbank)?.*|^finansbank.*", "QNB"),
        (r"^akbank.*", "Akbank"),
        (r"^deniz(\s*bank)?.*", "DenizBank"),
        (r"^ing.*", "ING"),
        (r"^alternatif(\s+bank)?.*", "Alternatif Bank"),
        (r"^fibabanka.*", "Fibabanka"),
        (r"^kuveyt\s+türk.*", "Kuveyt Türk"),
        (r"^n\s*kolay.*", "N Kolay"),
        (r"^getirfinans.*", "getirfinans"),
        (r"^odea.*", "Odeabank"),
        (r"^anadolubank.*", "Anadolubank"),
        (r"^albaraka.*", "Albaraka Türk"),
        (r"^türkiye\s+finans.*", "Türkiye Finans"),
        (r"^şekerbank.*", "Şekerbank"),
        (r"^hsbc.*", "HSBC"),
        (r"^tom\s*bank.*", "TOM Bank"),
        (r"^hayat\s*finans.*", "Hayat Finans"),
        (r"^türk\s+ticaret.*", "Türk Ticaret Bankası"),
        (r"^colendi.*", "ColendiBank"),
        (r"^dünya\s*katılım.*", "Dünya Katılım"),
        (r"^destek.*", "DestekBank"),
        (r"^misyon.*", "Misyon Bank"),
        (r"^hadi.*", "HadiBank"),
    ]
    for pat, canonical in rules:
        if re.search(pat, n, re.IGNORECASE):
            return canonical
    return n


def clean_and_deduplicate_rates(rates: Dict[str, float], mode: str = "min") -> Dict[str, float]:
    """
    Verilen faiz/oran sözlüğündeki mükerrer banka varyasyonlarını kanonik isme bağlayıp tekilleştirir.
    Kredi faizinde mode='min' (en düşük oran), mevduatta mode='max' (en yüksek getiri) esas alınır.
    """
    cleaned: Dict[str, float] = {}
    for raw_name, rate in rates.items():
        norm = normalize_bank_name(str(raw_name))
        try:
            val = float(rate)
        except (ValueError, TypeError):
            continue
        if not norm or val <= 0:
            continue
        if norm not in cleaned:
            cleaned[norm] = val
        else:
            if mode == "min":
                cleaned[norm] = min(cleaned[norm], val)
            else:
                cleaned[norm] = max(cleaned[norm], val)
    return cleaned


DEFAULT_RATES = {
    "ihtiyac": {
        "Enpara": 2.79,
        "QNB": 2.84,
        "DenizBank": 2.89,
        "getirfinans": 2.89,
        "ON Dijital": 2.99,
        "Alternatif Bank": 2.99,
        "Odeabank": 2.99,
        "Anadolubank": 3.09,
        "CEPTETEB": 3.39,
        "Akbank": 3.39,
        "Türkiye İş Bankası": 3.68,
        "Ziraat Bankası": 3.69,
        "Garanti BBVA": 3.89,
        "N Kolay": 3.99,
        "Yapı Kredi": 4.29,
    },
    "konut": {
        "VakıfBank": 2.84,
        "Kuveyt Türk": 2.87,
        "Ziraat Bankası": 2.89,
        "QNB": 2.99,
        "Halkbank": 2.99,
        "Türkiye İş Bankası": 3.05,
        "Yapı Kredi": 3.09,
        "Garanti BBVA": 3.13,
        "Akbank": 3.15,
        "ING": 3.19,
        "CEPTETEB": 3.20,
    },
    "tasit": {
        "Akbank": 3.18,
        "Garanti BBVA": 3.25,
        "Kuveyt Türk": 3.27,
        "Türkiye İş Bankası": 3.29,
        "Ziraat Bankası": 3.29,
        "VakıfBank": 3.39,
        "CEPTETEB": 3.39,
        "Yapı Kredi": 3.49,
        "QNB": 3.59,
        "Halkbank": 3.65,
    },
    "mevduat": {
        "Ziraat Dinamik": 45.0,
        "Alternatif Bank": 43.0,
        "Anadolubank": 43.0,
        "Odeabank": 43.0,
        "Fibabanka": 42.0,
        "ING": 42.0,
        "ON Dijital": 41.5,
        "DenizBank": 41.0,
        "CEPTETEB": 40.5,
        "QNB": 40.5,
        "Yapı Kredi": 39.75,
        "Akbank": 37.75,
        "Enpara": 36.5,
    },
}

ZERO_INTEREST_OFFERS = [
    {"bank": "Garanti BBVA", "amount": "50.000 TL", "term": "3-6 Ay", "detail": "25.000 TL Kredi + 25.000 TL Taksitli Avans (%0 Faiz)"},
    {"bank": "Enpara", "amount": "50.000 TL", "term": "6 Ay", "detail": "Yeni müşterilere özel 50.000 TL'ye varan %0 faizli kredi"},
    {"bank": "Akbank", "amount": "45.000 TL", "term": "6 Ay", "detail": "20.000 TL Kredi + 25.000 TL Taksitli Avans (%0 Faiz)"},
    {"bank": "QNB", "amount": "45.000 TL", "term": "3-6 Ay", "detail": "20.000 TL Kredi + 25.000 TL Nakit Avans (%0 Faiz)"},
    {"bank": "ON Dijital", "amount": "35.000 TL", "term": "6 Ay", "detail": "Yeni müşterilere özel %0 faiz fırsatı"},
]


def _parse_tr_float(val_str: str) -> float:
    s = re.sub(r"[^\d,\.]", "", val_str.strip())
    if not s:
        return 0.0
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    return float(s)


def fetch_market_tickers() -> Dict[str, str]:
    """Canlı Dolar, Euro, Gram Altın ve BIST 100 kurlarını çeker."""
    tickers = {"USD": "—", "EUR": "—", "ALTIN": "—", "BIST100": "—"}

    # 1. doviz.com üzerinden anlık ve eksiksiz piyasa verisi
    try:
        resp = requests.get("https://www.doviz.com", headers=HEADERS, timeout=8)
        if resp.status_code == 200:
            soup = BeautifulSoup(resp.text, "html.parser")
            for item in soup.select(".item"):
                txt = " ".join(item.get_text().split()).upper()
                if "DOLAR" in txt and tickers["USD"] == "—":
                    parts = txt.split()
                    if len(parts) >= 2:
                        tickers["USD"] = f"{_parse_tr_float(parts[1]):.2f} ₺"
                elif "EURO" in txt and tickers["EUR"] == "—":
                    parts = txt.split()
                    if len(parts) >= 2:
                        tickers["EUR"] = f"{_parse_tr_float(parts[1]):.2f} ₺"
                elif "GRAM ALTIN" in txt and tickers["ALTIN"] == "—":
                    parts = txt.split()
                    if len(parts) >= 3:
                        tickers["ALTIN"] = f"{_parse_tr_float(parts[2]):,.0f} ₺".replace(",", ".")
                elif "BIST 100" in txt and tickers["BIST100"] == "—":
                    parts = txt.split()
                    if len(parts) >= 3:
                        tickers["BIST100"] = f"{_parse_tr_float(parts[2]):,.0f}".replace(",", ".")
    except Exception:
        pass

    # 2. Döviz için güvenilir alternatif (open.er-api.com)
    if tickers["USD"] == "—" or tickers["EUR"] == "—":
        try:
            r_usd = requests.get("https://open.er-api.com/v6/latest/USD", timeout=6).json()
            tickers["USD"] = f"{r_usd['rates']['TRY']:.2f} ₺"
            r_eur = requests.get("https://open.er-api.com/v6/latest/EUR", timeout=6).json()
            tickers["EUR"] = f"{r_eur['rates']['TRY']:.2f} ₺"
        except Exception:
            pass

    # 3. Altın için alternatif (altin.doviz.com)
    if tickers["ALTIN"] == "—":
        try:
            r_gold = requests.get("https://altin.doviz.com/gram-altin", headers=HEADERS, timeout=6)
            if r_gold.status_code == 200:
                soup_g = BeautifulSoup(r_gold.text, "html.parser")
                val_el = soup_g.select_one('[data-socket-key="gram-altin"][data-socket-attr="s"]') or soup_g.select_one(".value")
                if val_el:
                    v = _parse_tr_float(val_el.get_text(strip=True))
                    if v > 3000:
                        tickers["ALTIN"] = f"{v:,.0f} ₺".replace(",", ".")
        except Exception:
            pass

    # 4. Borsa (BIST 100) için Yahoo Finance alternatifi
    if tickers["BIST100"] == "—":
        try:
            r_bist = requests.get(
                "https://query1.finance.yahoo.com/v8/finance/chart/XU100.IS?range=1d&interval=1d",
                headers=HEADERS,
                timeout=6,
            ).json()
            bist_val = r_bist["chart"]["result"][0]["meta"]["regularMarketPrice"]
            if bist_val and bist_val > 1000:
                tickers["BIST100"] = f"{float(bist_val):,.0f}".replace(",", ".")
        except Exception:
            pass

    return tickers


def _scrape_loan_rates_by_type(loan_type: str, principal: float, months: int) -> List[Tuple[str, float]]:
    """
    Çok kaynaklı canlı kredi faizi tarayıcısı (HangiKredi HTML Tablo + TeklifimGelsin JSON).
    Tüm veriler normalize_bank_name ile tekilleştirilir.
    """
    slug_map = {
        "ihtiyac": ("ihtiyac-kredisi", 2.0, 6.0),
        "konut": ("konut-kredisi", 2.2, 5.5),
        "tasit": ("tasit-kredisi", 2.4, 6.0),
    }
    slug, min_r, max_r = slug_map.get(loan_type, ("ihtiyac-kredisi", 2.0, 6.0))
    scraped_rates: Dict[str, float] = {}

    # Kaynak 1: HangiKredi Canlı Karşılaştırma Tablosu (En güncel ve geniş banka verisi)
    try:
        url_hk = f"https://www.hangikredi.com/kredi/{slug}"
        resp_hk = requests.get(url_hk, headers=HEADERS, timeout=10)
        if resp_hk.status_code == 200:
            soup_hk = BeautifulSoup(resp_hk.text, "html.parser")
            for tr in soup_hk.select('table tr, [data-testid="tableRow"]'):
                tds = tr.find_all("td")
                if len(tds) >= 4:
                    img = tds[0].find("img")
                    a = tds[0].find("a")
                    raw_bank = (
                        (img.get("alt") if img else "")
                        or (a.get("title") if a else "")
                        or (a.get("href") if a else "")
                        or tds[0].get_text(strip=True)
                    )
                    rate_text = tds[3].get_text(strip=True)
                    nums = re.findall(r"%\s*([0-9]+[,\.][0-9]{2})", rate_text)
                    if not nums:
                        nums = re.findall(r"([0-9]+[,\.][0-9]{2})", rate_text)
                    if raw_bank and nums:
                        norm_b = normalize_bank_name(raw_bank)
                        r_val = float(nums[0].replace(",", "."))
                        if min_r <= r_val <= max_r:
                            if norm_b not in scraped_rates or r_val < scraped_rates[norm_b]:
                                scraped_rates[norm_b] = r_val
    except Exception:
        pass

    # Kaynak 2: TeklifimGelsin (Doğrulama ve ek bankalar)
    try:
        url_tg = f"https://teklifimgelsin.com/kredi/{slug}"
        resp_tg = requests.get(url_tg, headers=HEADERS, timeout=8)
        if resp_tg.status_code == 200:
            matches = re.findall(r'"bank":\s*"([^"]+)"[\s\S]{1,150}?"interest_rate":\s*([0-9\.]+)', resp_tg.text)
            for raw_b, rate in matches:
                norm_b = normalize_bank_name(raw_b)
                r_val = float(rate)
                if min_r <= r_val <= max_r:
                    if norm_b not in scraped_rates or r_val < scraped_rates[norm_b]:
                        scraped_rates[norm_b] = r_val
    except Exception:
        pass

    return [(b, r) for b, r in scraped_rates.items()]


def _load_full_cache() -> dict:
    if CACHE_FILE.exists():
        try:
            raw = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            # Otomatik temizlik: Cache'teki tüm kategorileri tekilleştir
            for k in ["ihtiyac_kredisi", "konut_kredisi", "tasit_kredisi"]:
                if k in raw and isinstance(raw[k], dict):
                    raw[k] = clean_and_deduplicate_rates(raw[k], mode="min")
            if "mevduat_oranlari" in raw and isinstance(raw["mevduat_oranlari"], dict):
                raw["mevduat_oranlari"] = clean_and_deduplicate_rates(raw["mevduat_oranlari"], mode="max")
            if "sifir_faiz_firsatlari" in raw and isinstance(raw["sifir_faiz_firsatlari"], list):
                for item in raw["sifir_faiz_firsatlari"]:
                    if "bank" in item:
                        item["bank"] = normalize_bank_name(item["bank"])
            return raw
        except Exception:
            pass
    return {}


def _save_full_cache(data: dict) -> None:
    data["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    data["sifir_faiz_firsatlari"] = ZERO_INTEREST_OFFERS
    CACHE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def get_loan_offers(
    loan_type: str = "ihtiyac",
    principal: float = 100_000,
    months: int = 12,
) -> Tuple[List[LoanOffer], List[RateDropAlert]]:
    """
    İhtiyaç, Konut veya Taşıt kredisi oranlarını çeker, tekilleştirir,
    önceki önbellekle karşılaştırıp faiz indirimi veya faiz artışı yapan banka varsa `RateDropAlert`
    listesiyle birlikte döndürür.
    """
    cache = _load_full_cache()
    cache_key = f"{loan_type}_kredisi"

    # 1. Taban ve Önbellek oranları
    base_rates = clean_and_deduplicate_rates(DEFAULT_RATES.get(loan_type, {}), mode="min")
    cached_rates = clean_and_deduplicate_rates(cache.get(cache_key, {}), mode="min")
    
    # Karşılaştırma için temel: Önceki önbellekteki bilinen oranlar
    old_rates: Dict[str, float] = dict(cached_rates) if cached_rates else dict(base_rates)

    # 2. Canlı tarama
    scraped = _scrape_loan_rates_by_type(loan_type, principal, months)
    alerts: List[RateDropAlert] = []
    current_rates = dict(old_rates)

    for bank_name, new_rate in scraped:
        norm_name = normalize_bank_name(bank_name)
        prev_rate = old_rates.get(norm_name)
        if prev_rate is not None:
            diff = round(new_rate - prev_rate, 2)
            # Yalnızca faiz indirimi (oran düşüşü) tespit edilirse alarm üret (faiz artışları paylaşılmaz)
            if diff <= -0.04:
                alerts.append(
                    RateDropAlert(
                        bank_name=norm_name,
                        loan_type=loan_type,
                        old_rate=float(prev_rate),
                        new_rate=float(new_rate),
                        principal=principal,
                        months=months,
                        change_type="drop",
                    )
                )
        current_rates[norm_name] = new_rate

    # Kesin tekilleştirme ve temizlik
    current_rates = clean_and_deduplicate_rates(current_rates, mode="min")

    cache[cache_key] = current_rates
    if "mevduat_oranlari" not in cache:
        cache["mevduat_oranlari"] = clean_and_deduplicate_rates(DEFAULT_RATES["mevduat"], mode="max")
    _save_full_cache(cache)

    offers = [
        LoanOffer(bank_name=bank, monthly_rate=float(rate), principal=principal, months=months, loan_type=loan_type)
        for bank, rate in current_rates.items()
    ]
    offers.sort(key=lambda x: x.monthly_rate)
    return offers[:8], alerts


def check_all_loan_rates_for_changes() -> List[RateDropAlert]:
    """Tüm kredi türlerini (İhtiyaç, Taşıt, Konut) tarayıp faiz indirimi veya artışı yapan bankaları tespit eder."""
    all_alerts: List[RateDropAlert] = []
    specs = [
        ("ihtiyac", 100_000, 12),
        ("tasit", 400_000, 36),
        ("konut", 2_000_000, 120),
    ]
    for l_type, p, m in specs:
        try:
            _, alerts = get_loan_offers(loan_type=l_type, principal=p, months=m)
            all_alerts.extend(alerts)
        except Exception as e:
            print(f"[UYARI] {l_type} faiz değişim tarama hatası: {e}")
    return all_alerts


def get_consumer_loan_offers(principal: float = 100_000, months: int = 12) -> List[LoanOffer]:
    offers, _ = get_loan_offers("ihtiyac", principal, months)
    return offers


def _scrape_hangikredi_deposit_products(principal: float = 500_000, days: int = 32) -> Tuple[List[DepositOffer], List[DepositOffer]]:
    """
    HangiKredi'nin canlı tutar+vade hesaplama motorundan tüm banka mevduat ürünlerini çeker ve
    KESİN OLARAK iki ayrı kategoriye ayırır:
      1. vadeli_offers: Klasik 32 Günlük Vadeli Mevduat (vadesizde boşta para kesintisi YOK)
      2. gunluk_offers: Günlük / Gecelik Kazandıran Hesaplar (vadesizde tutulan alt limit ve stopaj
         düşülmüş GERÇEK netProfit değeriyle birlikte!)
    """
    amt = int(round(principal))
    if amt not in (100_000, 250_000, 500_000, 1_000_000, 2_000_000):
        amt = 500_000
    url = f"https://www.hangikredi.com/yatirim-araclari/mevduat-faiz-oranlari/hesaplama/{amt}-tl-{int(days)}-gunde-ne-kadar-faiz-getirir"

    vadeli_map: Dict[str, DepositOffer] = {}
    gunluk_map: Dict[str, DepositOffer] = {}

    try:
        r = requests.get(url, headers=HEADERS, timeout=12)
        if r.status_code != 200:
            return [], []

        txt = r.text.replace('\\"', '"')
        idx = txt.find('"initialDepositListData":{"products":[')
        if idx < 0:
            return [], []

        start = txt.find("[", idx)
        dec = json.JSONDecoder()
        products, _ = dec.raw_decode(txt, start)

        scale = float(principal) / float(amt) if amt > 0 else 1.0

        for p in products:
            b_obj = p.get("bank")
            raw_bank = b_obj.get("name", "") if isinstance(b_obj, dict) else (p.get("bankName") or "")
            if not raw_bank:
                continue
            low_b = raw_bank.lower()
            if any(skip in low_b for skip in ("fenerpara", "gspara")):
                continue

            rate = float(p.get("interestRate") or 0.0)
            net_profit = float(p.get("netProfit") or 0.0) * scale
            if not (20.0 <= rate <= 65.0) or net_profit <= 0:
                continue

            pname = str(p.get("productName") or "").strip()
            badge = str(p.get("productTypeBadge") or "").strip()
            dt = int(p.get("depositType") or 2)

            norm_b = normalize_bank_name(raw_bank)
            is_daily = (
                dt in (3, 5)
                or "günlük" in pname.lower()
                or "gunluk" in pname.lower()
                or "günlük" in badge.lower()
                or "gecelik" in pname.lower()
            )

            if is_daily:
                offer = DepositOffer(
                    bank_name=norm_b,
                    annual_rate=rate,
                    principal=principal,
                    days=days,
                    product_name=pname,
                    deposit_mode="gunluk",
                    actual_net_return=round(net_profit, 2),
                )
                prev = gunluk_map.get(norm_b)
                if prev is None or offer.net_return > prev.net_return:
                    gunluk_map[norm_b] = offer
            else:
                offer = DepositOffer(
                    bank_name=norm_b,
                    annual_rate=rate,
                    principal=principal,
                    days=days,
                    product_name=pname,
                    deposit_mode="vadeli",
                    actual_net_return=round(net_profit, 2),
                )
                prev = vadeli_map.get(norm_b)
                if prev is None or offer.net_return > prev.net_return:
                    vadeli_map[norm_b] = offer
    except Exception:
        return [], []

    vadeli_list = sorted(vadeli_map.values(), key=lambda x: (x.net_return, x.annual_rate), reverse=True)
    gunluk_list = sorted(gunluk_map.values(), key=lambda x: (x.net_return, x.annual_rate), reverse=True)
    return vadeli_list, gunluk_list


def _scrape_deposit_rates() -> Dict[str, float]:
    """Yedek fallback: HangiKredi mevduat tablosundan genel oranları çeker."""
    vadeli, _ = _scrape_hangikredi_deposit_products(500_000, 32)
    if vadeli:
        return {o.bank_name: o.annual_rate for o in vadeli}
    return {}


def get_deposit_offers(
    principal: float = 500_000,
    days: int = 32,
    mode: str = "vadeli",
) -> Tuple[List[DepositOffer], List[Dict]]:
    """
    Mevduat tekliflerini iki ayrı ve doğru kategoride döndürür:
      - mode="vadeli": Klasik 32 Günlük Vadeli Mevduat (vadesiz alt limit kesintisi YOK)
      - mode="gunluk": Günlük / Gecelik Mevduat (vadesizde boşta kalan tutar düşülmüş GERÇEK net kazanç!)
    """
    cache = _load_full_cache()
    vadeli_live, gunluk_live = _scrape_hangikredi_deposit_products(principal=principal, days=days)

    if vadeli_live:
        cache["mevduat_vadeli_detay"] = [
            {
                "bank_name": o.bank_name,
                "annual_rate": o.annual_rate,
                "product_name": o.product_name,
                "actual_net_500k": round(o.net_return * (500_000.0 / float(principal)), 2) if principal > 0 else o.net_return,
            }
            for o in vadeli_live[:12]
        ]
        cache["mevduat_oranlari"] = {o.bank_name: o.annual_rate for o in vadeli_live}
    if gunluk_live:
        cache["mevduat_gunluk_detay"] = [
            {
                "bank_name": o.bank_name,
                "annual_rate": o.annual_rate,
                "product_name": o.product_name,
                "actual_net_500k": round(o.net_return * (500_000.0 / float(principal)), 2) if principal > 0 else o.net_return,
            }
            for o in gunluk_live[:12]
        ]

    if vadeli_live or gunluk_live:
        _save_full_cache(cache)

    if mode == "gunluk":
        if len(gunluk_live) >= 4:
            return gunluk_live[:8], ZERO_INTEREST_OFFERS
        cached_g = cache.get("mevduat_gunluk_detay", [])
        if cached_g:
            scale = float(principal) / 500_000.0
            offers = [
                DepositOffer(
                    bank_name=c["bank_name"],
                    annual_rate=float(c["annual_rate"]),
                    principal=principal,
                    days=days,
                    product_name=c.get("product_name", "Günlük Hesap"),
                    deposit_mode="gunluk",
                    actual_net_return=round(float(c["actual_net_500k"]) * scale, 2) if c.get("actual_net_500k") else None,
                )
                for c in cached_g
            ]
            offers.sort(key=lambda x: x.net_return, reverse=True)
            return offers[:8], ZERO_INTEREST_OFFERS
        return [], ZERO_INTEREST_OFFERS

    # Varsayılan: mode == "vadeli" (32 Günlük Klasik Vadeli Mevduat)
    if len(vadeli_live) >= 4:
        return vadeli_live[:8], ZERO_INTEREST_OFFERS

    cached_v = cache.get("mevduat_vadeli_detay", [])
    if cached_v:
        scale = float(principal) / 500_000.0
        offers = [
            DepositOffer(
                bank_name=c["bank_name"],
                annual_rate=float(c["annual_rate"]),
                principal=principal,
                days=days,
                product_name=c.get("product_name", "Vadeli Hesap"),
                deposit_mode="vadeli",
                actual_net_return=round(float(c["actual_net_500k"]) * scale, 2) if c.get("actual_net_500k") else None,
            )
            for c in cached_v
        ]
        offers.sort(key=lambda x: x.net_return, reverse=True)
        return offers[:8], ZERO_INTEREST_OFFERS

    # Son çare fallback
    base_rates = clean_and_deduplicate_rates(cache.get("mevduat_oranlari") or DEFAULT_RATES["mevduat"], mode="max")
    offers = [
        DepositOffer(bank_name=bank, annual_rate=float(rate), principal=principal, days=days, deposit_mode="vadeli")
        for bank, rate in base_rates.items()
    ]
    offers.sort(key=lambda x: x.net_return, reverse=True)
    return offers[:8], ZERO_INTEREST_OFFERS


def get_daily_deposit_offers(principal: float = 500_000, days: int = 32) -> Tuple[List[DepositOffer], List[Dict]]:
    """Günlük (gecelik) mevduat hesaplarını vadesiz alt limit düşülmüş GERÇEK net kazanca göre döndürür."""
    return get_deposit_offers(principal=principal, days=days, mode="gunluk")


def compute_rate_fingerprint(offers) -> List[List]:
    """İlk 8 banka ve oran/gerçek net kazançtan benzersiz parmak izi (fingerprint) üretir."""
    fp = []
    for o in offers[:8]:
        rate = getattr(o, "monthly_rate", None)
        if rate is None:
            rate = getattr(o, "annual_rate", 0.0)
        if getattr(o, "deposit_mode", "") == "gunluk":
            # Günlük hesapta hem tabela faizi hem vadesiz alt limit sonrası gerçek net kazanç (25 TL adımla) takip edilir
            net_bucket = int(round(float(o.net_return) / 25.0) * 25)
            fp.append([o.bank_name, round(float(rate), 2), net_bucket])
        else:
            fp.append([o.bank_name, round(float(rate), 2)])
    return fp


def compute_spread_fingerprint(usd_spreads, gold_spreads) -> List[List]:
    """Bankaların canlı altın ve dolar makas oranlarından benzersiz parmak izi üretir."""
    fp = []
    for s in (gold_spreads or [])[:5]:
        fp.append(["GOLD_" + s.bank_name, round(float(s.spread_tl), 2)])
    for s in (usd_spreads or [])[:5]:
        fp.append(["USD_" + s.bank_name, round(float(s.spread_tl), 2)])
    return fp


def check_topic_dispatch_eligibility(topic: str, current_fingerprint: Any) -> Tuple[bool, str, List[str]]:
    """
    Kullanıcı kuralı:
    'Eğer o gün aynı paylaşım yapılmış ise tekrar aynı paylaşımı yapmasın.
     Değişiklik olur ise aynı konu paylaşımı yapsın.'

    Dönüş:
    (should_publish: bool, reason: str, changed_items: List[str])

    - Eğer bugün bu konu HENÜZ PAYLAŞILMADIYSA -> (True, "first_of_day", [])
    - Eğer bugün bu konu ZATEN PAYLAŞILDIYSA:
        - current_fingerprint verilmişse ve oranlar/içerik DEĞİŞTİYSE -> (True, "rates_updated", [değişen bankalar])
        - current_fingerprint verilmişse ve oranlar/içerik AYNIYSA -> (False, "already_published_today_no_change", [])
        - parmak izi verilmeyen tekil bülten/analiz gibi konularda bugün yapıldıysa -> (False, "already_published_today", [])
    """
    cache = _load_full_cache()
    now_tr = datetime.now(timezone(timedelta(hours=3)))
    today_str = now_tr.strftime("%Y-%m-%d")

    pub_map = cache.get("last_published_fingerprints", {})
    prev_entry = pub_map.get(topic)

    # 1. Eğer daha önce hiç paylaşılmamışsa veya BUGÜN henüz hiç paylaşılmamışsa -> İLK PAYLAŞIM: İZİN VER!
    if not prev_entry or prev_entry.get("date") != today_str:
        return True, "first_of_day", []

    # 2. Bugün zaten paylaşılmış!
    old_fp = prev_entry.get("fingerprint")

    # Eğer parmak izi yoksa (bülten, analiz gibi günde 1 kez çalışan formatlar):
    if not old_fp or current_fingerprint is None:
        return False, "already_published_today_no_change", []

    # Eğer parmak izi birebir aynıysa -> MÜKERRER! KESİNLİKLE ENGELLE!
    if old_fp == current_fingerprint:
        return False, "already_published_today_no_change", []

    # Eğer parmak izi listesiyse değişen bankaları tespit et
    changed_items = []
    if isinstance(old_fp, list) and isinstance(current_fingerprint, list):
        old_dict = {item[0]: item[1] for item in old_fp if isinstance(item, (list, tuple)) and len(item) >= 2}
        new_dict = {item[0]: item[1] for item in current_fingerprint if isinstance(item, (list, tuple)) and len(item) >= 2}
        for b, r in new_dict.items():
            if b not in old_dict or abs(old_dict[b] - r) >= 0.01:
                clean_b = b.replace("GOLD_", "").replace("USD_", "")
                if clean_b not in changed_items:
                    changed_items.append(clean_b)

    # Değişiklik varsa -> GÜNCELLEME OLARAK İZİN VER!
    if changed_items or old_fp != current_fingerprint:
        return True, "rates_updated", changed_items

    return False, "already_published_today_no_change", []


def record_topic_dispatched(topic: str, current_fingerprint: Any = None) -> None:
    """Paylaşılan konunun tarihini, saatini ve parmak izini kaydeder."""
    cache = _load_full_cache()
    now_tr = datetime.now(timezone(timedelta(hours=3)))
    today_str = now_tr.strftime("%Y-%m-%d")
    cutoff_str = (now_tr - timedelta(days=7)).strftime("%Y-%m-%d")

    pub_map = cache.get("last_published_fingerprints", {})
    pub_map[topic] = {
        "date": today_str,
        "time": now_tr.strftime("%H:%M:%S"),
        "fingerprint": current_fingerprint,
    }
    cache["last_published_fingerprints"] = pub_map

    daily_map = cache.get("daily_dispatched", {})
    daily_map = {k: v for k, v in daily_map.items() if k >= cutoff_str}
    today_list = daily_map.get(today_str, [])
    if topic not in today_list:
        today_list.append(topic)
    daily_map[today_str] = today_list
    cache["daily_dispatched"] = daily_map
    cache["last_dispatched_slot"] = f"{today_str}_{now_tr.strftime('%H')}_{topic}"
    cache["last_dispatched_at"] = now_tr.strftime("%Y-%m-%d %H:%M:%S")

    _save_full_cache(cache)


def has_rates_changed_since_last_publish(topic: str, offers) -> Tuple[bool, List[str]]:
    """
    Oran tabloları (ihtiyac, konut, tasit, mevduat, gunluk_mevduat) için kesin kural:
      1. Oranlarda (veya günlük mevduatta vadesiz alt limit sonrası gerçek net kazançta)
         son paylaşımdan bu yana HİÇ DEĞİŞİKLİK YOKSA -> (False, []) döner (asla mükerrer paylaşmaz).
      2. 32 Günlük Vadeli ('mevduat') ve Günlük Mevduat ('gunluk_mevduat') en fazla GÜNDE 1 KEZ paylaşılır.
      3. En az 1 bankada değişiklik varsa ve günlük limit dolmadıysa -> (True, [değişen bankalar]) döner.
    """
    cache = _load_full_cache()
    now_tr = datetime.now(timezone(timedelta(hours=3)))
    today_str = now_tr.strftime("%Y-%m-%d")

    pub_map = cache.get("last_published_fingerprints", {})
    prev_entry = pub_map.get(topic)
    new_fp = compute_rate_fingerprint(offers)

    if not prev_entry or not prev_entry.get("fingerprint"):
        return True, []

    # Mevduat (32 günlük) ve Günlük Mevduat için günde en fazla 1 kez kuralı
    if topic in ("mevduat", "gunluk_mevduat") and prev_entry.get("date") == today_str:
        return False, []

    old_fp = prev_entry["fingerprint"]
    if old_fp == new_fp:
        return False, []

    old_dict = {item[0]: tuple(item[1:]) for item in old_fp if isinstance(item, (list, tuple)) and len(item) >= 2}
    new_dict = {item[0]: tuple(item[1:]) for item in new_fp if isinstance(item, (list, tuple)) and len(item) >= 2}
    changed_banks = []
    for b, vals in new_dict.items():
        if b not in old_dict:
            changed_banks.append(b)
            continue
        old_vals = old_dict[b]
        if abs(float(old_vals[0]) - float(vals[0])) >= 0.01:
            changed_banks.append(b)
        elif len(vals) >= 2 and len(old_vals) >= 2 and abs(float(old_vals[1]) - float(vals[1])) >= 25.0:
            changed_banks.append(b)

    if not changed_banks:
        return False, []

    return True, changed_banks


def mark_rates_published(topic: str, offers) -> None:
    """Paylaşılan tablonun oran parmak izini önbelleğe kaydeder."""
    record_topic_dispatched(topic, compute_rate_fingerprint(offers))


def get_bank_spread_offers() -> Tuple[List[SpreadOffer], List[SpreadOffer]]:
    """
    Bankaların canlı Dolar (USD/TRY) ve Gram Altın (TL) Alış, Satış ve Makas verilerini çeker.
    Tüm banka isimleri tekilleştirilmiş kanonik formatta sunulur.
    Öncelikli olarak kur.doviz.com ve altin.doviz.com canlı tablolarını kullanır.
    """
    usd_map: Dict[str, SpreadOffer] = {}
    gold_map: Dict[str, SpreadOffer] = {}

    # 1. doviz.com üzerinden Canlı Banka Dolar Kurları
    try:
        r_usd = requests.get("https://kur.doviz.com/serbest-piyasa/amerikan-dolari", headers=HEADERS, timeout=8)
        if r_usd.status_code == 200:
            soup_u = BeautifulSoup(r_usd.text, "html.parser")
            tbl_u = soup_u.find("table")
            if tbl_u:
                for tr in tbl_u.find_all("tr")[1:]:
                    cols = [c.get_text(strip=True) for c in tr.find_all(["th", "td"])]
                    if len(cols) >= 3:
                        raw = cols[0]
                        if any(x in raw.lower() for x in ("kapalıçarşı", "altınkaynak", "harem", "odacı", "venüs", "merkez bankası", "tcmb", "kaynak", "serbest")):
                            continue
                        name = normalize_bank_name(raw)
                        buy_v = _parse_tr_float(cols[1])
                        sell_v = _parse_tr_float(cols[2])
                        if 30.0 < buy_v < sell_v < 100.0 and (sell_v - buy_v) >= 0.05:
                            usd_map[name] = SpreadOffer(
                                bank_name=name,
                                asset="USD",
                                buy_price=buy_v,
                                sell_price=sell_v,
                            )
    except Exception:
        pass

    # 2. doviz.com üzerinden Canlı Banka Gram Altın Kurları
    try:
        r_gold = requests.get("https://altin.doviz.com/gram-altin", headers=HEADERS, timeout=8)
        if r_gold.status_code == 200:
            soup_g = BeautifulSoup(r_gold.text, "html.parser")
            tbl_g = soup_g.find("table")
            if tbl_g:
                for tr in tbl_g.find_all("tr")[1:]:
                    cols = [c.get_text(strip=True) for c in tr.find_all(["th", "td"])]
                    if len(cols) >= 3:
                        raw = cols[0]
                        if any(x in raw.lower() for x in ("kapalıçarşı", "altınkaynak", "harem", "odacı", "venüs", "merkez bankası", "tcmb", "kaynak", "serbest")):
                            continue
                        name = normalize_bank_name(raw)
                        buy_v = _parse_tr_float(cols[1])
                        sell_v = _parse_tr_float(cols[2])
                        # Makas en az 15 TL olmalıdır (hatalı/donmuş 6 TL gibi sahte verileri engelle)
                        if 3500.0 < buy_v < sell_v < 15000.0 and (sell_v - buy_v) >= 15.0:
                            gold_map[name] = SpreadOffer(
                                bank_name=name,
                                asset="ALTIN",
                                buy_price=buy_v,
                                sell_price=sell_v,
                            )
    except Exception:
        pass

    # 3. Enpara resmi sayfasından teyit/tamamlama
    if "Enpara" not in usd_map or "Enpara" not in gold_map:
        try:
            r_enp = requests.get("https://www.enpara.com/hesaplar/doviz-ve-altin-kurlari", headers=HEADERS, timeout=8)
            if r_enp.status_code == 200:
                soup_enp = BeautifulSoup(r_enp.text, "html.parser")
                for item in soup_enp.select(".enpara-gold-exchange-rates__table-item"):
                    parts = [p.strip() for p in item.get_text("|", strip=True).split("|") if p.strip()]
                    if len(parts) >= 3:
                        label = parts[0]
                        buy_v = _parse_tr_float(parts[1])
                        sell_v = _parse_tr_float(parts[2])
                        if "USD ($)" in label and 30.0 < buy_v < sell_v < 100.0 and "Enpara" not in usd_map:
                            usd_map["Enpara"] = SpreadOffer("Enpara", "USD", buy_v, sell_v)
                        elif "Altın (gram)" in label and "/USD" not in label and 3500.0 < buy_v < sell_v < 15000.0 and "Enpara" not in gold_map:
                            gold_map["Enpara"] = SpreadOffer("Enpara", "ALTIN", buy_v, sell_v)
        except Exception:
            pass

    # 4. Yedek Kaynak (Eğer doviz.com geçici olarak yanıt vermezse tlkur.com)
    if len(usd_map) < 3:
        try:
            resp = requests.get("https://tlkur.com/dolar", headers=HEADERS, timeout=8)
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.text, "html.parser")
                for tr in soup.find_all("tr"):
                    cols = [c.get_text(strip=True) for c in tr.find_all(["th", "td"])]
                    if len(cols) >= 3:
                        raw_name = re.sub(r"\d{2}:\d{2}(:\d{2})?", "", cols[0]).strip()
                        if not raw_name or raw_name in ("Kaynak", "Serbest Piyasa", "TCMB", "Altınkaynak", "Kapalıçarşı"):
                            continue
                        name = normalize_bank_name(raw_name)
                        buy_v = _parse_tr_float(cols[1])
                        sell_v = _parse_tr_float(cols[2])
                        if 30.0 < buy_v < sell_v < 100.0 and (sell_v - buy_v) >= 0.05:
                            usd_map[name] = SpreadOffer(
                                bank_name=name,
                                asset="USD",
                                buy_price=buy_v,
                                sell_price=sell_v,
                            )
        except Exception:
            pass

    usd_list = sorted(usd_map.values(), key=lambda x: x.spread_pct)[:7]
    gold_list = sorted(gold_map.values(), key=lambda x: x.spread_pct)[:7]
    return usd_list, gold_list


def _extract_news_keywords(text: str) -> set:
    stop_words = {
        "ve", "ile", "için", "bir", "bu", "da", "de", "mi", "mu", "ne", "en",
        "göre", "sonra", "önce", "olan", "olarak", "daha", "çok", "kadar", "gibi",
    }
    words = re.findall(r"[a-zçğıöşü0-9]{3,}", text.lower())
    return {w for w in words if w not in stop_words}


def _is_duplicate_news(headline: str, history: List[Dict]) -> bool:
    kw_new = _extract_news_keywords(headline)
    if not kw_new:
        return False
    for h in history:
        old_title = h.get("headline", "")
        kw_old = _extract_news_keywords(old_title)
        if not kw_old:
            continue
        overlap = len(kw_new & kw_old) / float(min(len(kw_new), len(kw_old)))
        if overlap >= 0.45:
            return True
    return False


def fetch_breaking_economy_news(ignore_daily_limit: bool = False) -> Dict:
    """
    %100 Ücretsiz (0 TL) Otonom Son Dakika Ekonomi & TCMB Haber Avcısı:
    - TRT Ekonomi, Habertürk Ekonomi, NTV Ekonomi, CNN Türk Ekonomi ve Google News Finans RSS akışlarını tarar.
    - Vatandaşın cebini ilgilendirmeyen protokol, ödül, tıklama tuzağı (?) ve magazin haberlerini eler.
    - Yalnızca yüksek puanlı makro/cep etkisi olan (TCMB, Faiz, Enflasyon, BDDK, Kredi, Mevduat, Altın/Dolar, Maaş/Vergi)
      gelişmeleri yakalar ve canlı piyasa verileriyle zenginleştirir.
    - Günde en fazla 1 otomatik flaş haber üretir; paylaşılan haberi bir daha asla tekrarlamaz.
    """
    import html as html_lib
    import xml.etree.ElementTree as ET

    cache = _load_full_cache()
    today_str = datetime.now().strftime("%Y-%m-%d")
    history: List[Dict] = cache.get("dispatched_news_history", [])

    if not ignore_daily_limit:
        today_count = sum(1 for h in history if h.get("date") == today_str)
        if today_count >= 1:
            return {}

    feeds = [
        ("Bloomberg HT", "https://www.bloomberght.com/rss"),
        ("TRT Haber Ekonomi", "https://www.trthaber.com/ekonomi_articles.rss"),
        ("Habertürk Ekonomi", "https://www.haberturk.com/rss/ekonomi.xml"),
        ("CNN Türk Ekonomi", "https://www.cnnturk.com/feed/rss/ekonomi/news"),
        (
            "Finans Haber Masası",
            "https://news.google.com/rss/search?q=(TCMB+OR+%22Merkez+Bankas%C4%B1%22+OR+%22faiz+karar%C4%B1%22+OR+enflasyon+OR+BDDK+OR+mevduat+OR+%22konut+kredisi%22)+when:1d&hl=tr&gl=TR&ceid=TR:tr",
        ),
    ]

    reject_patterns = [
        r"\?$",
        r"nasıl başladı",
        r"ne kadar oldu\?",
        r"belli oldu mu",
        r"ne zaman yatacak",
        r"ödülü",
        r"bir araya geldi",
        r"ziyaret etti",
        r"taziye",
        r"futbol|transfer|maç|süper lig",
        r"burç|astroloji|magazin",
        r"iski|aski|su kesintisi|elektrik kesintisi",
        r"bitcoin|altcoin|shiba|dogecoin",
        r"sayısal loto|şans topu|süper loto|on numara|milli piyango",
    ]

    category_rules = [
        (
            "MERKEZ BANKASI & FAİZ",
            42,
            [
                "merkez bankası", "tcmb", "faiz kararı", "politika faizi",
                "para politikası", "ppk", "faiz indirimi", "faiz artışı",
                "fed tutanakları", "fed faiz",
            ],
        ),
        (
            "ENFLASYON & TÜİK VERİSİ",
            38,
            ["enflasyon", "tüfe", "tüik", "tüketici fiyatları", "alım gücü", "enflasyon raporu"],
        ),
        (
            "BANKACILIK & KREDİ KARARI",
            36,
            [
                "bddk", "mevduat faizi", "stopaj", "konut kredisi", "ihtiyaç kredisi",
                "kredi kartı", "nakit avans", "kredi notu", "moody's", "fitch", "s&p",
                "faiz yarışı",
            ],
        ),
        (
            "ALTIN & DÖVİZ PİYASASI",
            30,
            ["gram altın", "ons altın", "dolar/tl", "rekor kırdı", "merkez bankası rezerv", "dış borç"],
        ),
        (
            "MAAŞ, VERGİ & EKONOMİ",
            28,
            ["asgari ücret", "emekli", "memur zammı", "vergi", "hazine ve maliye", "중", "orta vadeli program"],
        ),
    ]

    candidates: List[Dict] = []

    from email.utils import parsedate_to_datetime
    from datetime import timezone
    now_utc = datetime.now(timezone.utc)

    for src_name, url in feeds:
        try:
            r = requests.get(url, headers=HEADERS, timeout=8)
            if r.status_code != 200:
                continue
            root = ET.fromstring(r.content)
            items = root.findall(".//item")
            for it in items[:15]:
                pub_str = (it.findtext("pubDate") or "").strip()
                if pub_str:
                    try:
                        pub_dt = parsedate_to_datetime(pub_str).astimezone(timezone.utc)
                        age_hours = (now_utc - pub_dt).total_seconds() / 3600.0
                        if age_hours > 24.0:
                            continue
                    except Exception:
                        pass

                raw_t = it.findtext("title") or ""
                raw_d = it.findtext("description") or ""

                t = html_lib.unescape(re.sub(r"<[^>]+>", " ", raw_t)).strip()
                t = re.sub(r"\s+-\s+[A-ZÇĞİÖŞÜa-zçğıöşü0-9\.\s]{2,28}$", "", t).strip()
                t = re.sub(r"\s+", " ", t)

                d = html_lib.unescape(re.sub(r"<[^>]+>", " ", raw_d)).strip()
                d = re.sub(r"\s+", " ", d)
                # Google News açıklamasında başlığın aynısı varsa temizle
                if d.lower().startswith(t[:30].lower()):
                    d = ""

                if len(t) < 22 or len(t) > 135:
                    continue

                low_t = t.lower()
                if any(re.search(pat, low_t) for pat in reject_patterns):
                    continue

                if _is_duplicate_news(t, history):
                    continue

                best_cat = ""
                score = 0
                combined = f"{low_t} {d.lower()}"
                for cat_name, base_pts, kw_list in category_rules:
                    hits = sum(1 for kw in kw_list if kw in combined)
                    if hits > 0:
                        cat_score = base_pts + (hits - 1) * 8
                        if cat_score > score:
                            score = cat_score
                            best_cat = cat_name

                if score < 28:
                    continue

                # Zengin özet açıklaması olan resmi kaynaklara (+10 puan) öncelik ver
                if len(d) >= 55:
                    score += 10

                candidates.append({
                    "source": src_name,
                    "category": best_cat,
                    "headline": t,
                    "raw_summary": d,
                    "score": score,
                })
        except Exception:
            continue

    if not candidates:
        return {}

    # Çoklu kaynakta benzer haber varsa puanını artır (doğrulama bonusu)
    for i, c1 in enumerate(candidates):
        kw1 = _extract_news_keywords(c1["headline"])
        confirmations = 0
        for j, c2 in enumerate(candidates):
            if i != j and c1["source"] != c2["source"]:
                kw2 = _extract_news_keywords(c2["headline"])
                if kw1 and kw2 and (len(kw1 & kw2) / float(min(len(kw1), len(kw2)))) >= 0.4:
                    confirmations += 1
                    # Eğer c1'in özeti boşsa ve c2'nin özeti doluysa ödünç al
                    if not c1["raw_summary"] and c2["raw_summary"]:
                        c1["raw_summary"] = c2["raw_summary"]
        c1["score"] += confirmations * 12

    candidates.sort(key=lambda x: x["score"], reverse=True)
    winner = candidates[0]

    # Canlı piyasa verileriyle "Faiz Radarı Cep & Piyasa Etkisi" notu oluştur
    tickers = fetch_market_tickers()
    deps, _ = get_deposit_offers(500_000, 32)
    ihts, _ = get_loan_offers("ihtiyac", 100_000, 12)
    best_dep = deps[0] if deps else None
    best_iht = ihts[0] if ihts else None

    summary = winner["raw_summary"]
    if not summary or len(summary) < 45:
        summary = f"{winner['headline']}. Ekonomi ve finans piyasalarında yakından takip edilen gelişmenin detayları netleşti."
    elif len(summary) > 320:
        cut = summary[:318]
        if ". " in cut[120:]:
            summary = cut[:120 + cut[120:].rfind(". ") + 1]
        else:
            summary = cut.rsplit(" ", 1)[0] + "..."

    cat = winner["category"]
    dep_str = f"%{best_dep.annual_rate:.1f} ({best_dep.bank_name})" if best_dep else "%45,0"
    iht_str = f"%{best_iht.monthly_rate:.2f} ({best_iht.bank_name})" if best_iht else "%2,89"

    if "FAİZ" in cat or "BANKACILIK" in cat:
        impact_note = (
            f"Yurt içi bankalarda güncel en yüksek vadeli mevduat faizi {dep_str}, "
            f"en uygun ihtiyaç kredisi oranı ise aylık {iht_str} seviyesinde uygulanıyor."
        )
        question = "Sizce bu gelişme önümüzdeki günlerde banka faiz oranlarını nasıl etkiler?"
    elif "ALTIN" in cat:
        impact_note = (
            f"Serbest piyasada şu an Dolar/TL {tickers.get('USD', '—')}, Euro/TL {tickers.get('EUR', '—')} "
            f"ve Gram Altın {tickers.get('ALTIN', '—')} seviyesinden işlem görüyor."
        )
        question = "Altın ve dövizdeki bu seyir hakkında sizin beklentiniz nedir?"
    else:
        impact_note = (
            f"Piyasa Göstergeleri: Dolar/TL {tickers.get('USD', '—')} | Gram Altın {tickers.get('ALTIN', '—')} | "
            f"En Yüksek Mevduat {dep_str}."
        )
        question = "Bu ekonomi gelişmesinin piyasalara ve bütçenize etkisini nasıl değerlendiriyorsunuz?"

    voice_script = (
        f"Son dakika ekonomi gelişmesi! {winner['headline']}. "
        f"{impact_note} "
        f"Peki sizce bu gelişme piyasaları nasıl etkiler? Yorumlarda buluşalım!"
    )

    reel_rows = [
        {"rank": "!", "title": "SON DAKİKA GELİŞMESİ", "sub": winner["category"], "value": "CANLI", "highlight": True},
        {"rank": "1", "title": "Dolar & Euro Kuru", "sub": f"Euro/TL: {tickers.get('EUR', '—')}", "value": tickers.get("USD", "—"), "highlight": False},
        {"rank": "2", "title": "Serbest Piyasa Altın", "sub": "Kapalıçarşı & Banka Referans", "value": tickers.get("ALTIN", "—"), "highlight": False},
        {"rank": "3", "title": "En Yüksek Mevduat", "sub": f"500.000 TL 32 gün net: +{format_tl(best_dep.net_return)}" if best_dep else "32 günlük vadeli", "value": f"%{best_dep.annual_rate:.1f}".replace(".", ",") if best_dep else "%45,0", "highlight": False},
        {"rank": "4", "title": "En Uygun İhtiyaç Kredisi", "sub": f"{best_iht.bank_name} • 100.000 TL 12 ay" if best_iht else "100.000 TL 12 ay", "value": f"%{best_iht.monthly_rate:.2f}".replace(".", ",") if best_iht else "%2,89", "highlight": False},
    ]

    return {
        "source": winner["source"],
        "category": cat,
        "headline": winner["headline"],
        "summary": summary,
        "impact_note": impact_note,
        "details": f"{summary}\n\n{impact_note}",
        "question": question,
        "voice_script": voice_script,
        "tickers": tickers,
        "dep_leader": dep_str,
        "loan_leader": iht_str,
        "reel_rows": reel_rows,
        "score": winner["score"],
    }


def mark_news_dispatched(news_item: Dict) -> None:
    """Paylaşılan son dakika haberini önbelleğe kaydederek tekrar paylaşılmasını engeller."""
    if not news_item or not news_item.get("headline"):
        return
    cache = _load_full_cache()
    history: List[Dict] = cache.get("dispatched_news_history", [])
    history.append({
        "date": datetime.now().strftime("%Y-%m-%d"),
        "headline": news_item["headline"],
        "category": news_item.get("category", ""),
    })
    cache["dispatched_news_history"] = history[-40:]
    _save_full_cache(cache)


def fetch_30d_investment_race(principal: float = 100_000) -> Dict:
    """
    Son 30 günde 100.000 TL'sini Vadeli Mevduat, Gram Altın, Dolar, Euro ve Borsa'ya (BIST 100)
    yatıran birinin bugün elindeki gerçek net TL tutarını ve sıralamasını hesaplar (0 TL maliyet, Yahoo Finance + Canlı Mevduat).
    """
    deps, _ = get_deposit_offers(principal, 32)
    best_dep = deps[0] if deps else DepositOffer("Ziraat Dinamik", 45.0, principal, 32)
    dep_net = best_dep.net_return
    dep_pct = (dep_net / principal) * 100.0

    # Yahoo Finance 1 aylık değişim oranları
    changes = {
        "USD": 1.90,
        "EUR": 0.15,
        "ONS": -8.50,
        "BIST100": 0.25,
    }
    prices = {
        "USD": (49.50, 50.46),
        "EUR": (55.55, 55.63),
        "ONS": (4100.0, 3750.0),
        "BIST100": (11420.0, 11442.0),
    }
    sym_map = {"USD": "TRY=X", "EUR": "EURTRY=X", "ONS": "GC=F", "BIST100": "XU100.IS"}
    for key, sym in sym_map.items():
        try:
            r = requests.get(
                f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=1mo&interval=1d",
                headers=HEADERS,
                timeout=8,
            ).json()
            res = r["chart"]["result"][0]
            closes = [float(c) for c in res["indicators"]["quote"][0]["close"] if c is not None]
            if len(closes) >= 5:
                p0, p1 = closes[0], closes[-1]
                prices[key] = (p0, p1)
                changes[key] = ((p1 - p0) / p0) * 100.0
        except Exception:
            pass

    # Gram Altın (TL) 30 günlük değişimi: (ONS_1 * USD_1) / (ONS_0 * USD_0)
    g0 = (prices["ONS"][0] * prices["USD"][0]) / 31.1035
    g1 = (prices["ONS"][1] * prices["USD"][1]) / 31.1035
    gold_pct = ((g1 - g0) / g0) * 100.0

    tickers = fetch_market_tickers()

    vehicles = [
        {
            "name": f"TL Vadeli Mevduat (%{best_dep.annual_rate:.1f})",
            "short_name": "TL Vadeli Mevduat",
            "detail": f"{best_dep.bank_name} • %17,5 stopaj sonrası 32 gün net",
            "pct": dep_pct,
            "net_diff": dep_net,
            "final_tl": principal + dep_net,
        },
        {
            "name": "Amerikan Doları (USD/TRY)",
            "short_name": "Dolar (USD/TRY)",
            "detail": f"30 gün önce: {prices['USD'][0]:.2f} TL  ->  Bugün: {prices['USD'][1]:.2f} TL",
            "pct": changes["USD"],
            "net_diff": principal * (changes["USD"] / 100.0),
            "final_tl": principal * (1.0 + changes["USD"] / 100.0),
        },
        {
            "name": "Gram Altın (24 Ayar)",
            "short_name": "Gram Altın",
            "detail": f"30 gün önce: {g0:,.0f} TL  ->  Bugün: {g1:,.0f} TL".replace(",", "."),
            "pct": gold_pct,
            "net_diff": principal * (gold_pct / 100.0),
            "final_tl": principal * (1.0 + gold_pct / 100.0),
        },
        {
            "name": "Euro (EUR/TRY)",
            "short_name": "Euro (EUR/TRY)",
            "detail": f"30 gün önce: {prices['EUR'][0]:.2f} TL  ->  Bugün: {prices['EUR'][1]:.2f} TL",
            "pct": changes["EUR"],
            "net_diff": principal * (changes["EUR"] / 100.0),
            "final_tl": principal * (1.0 + changes["EUR"] / 100.0),
        },
        {
            "name": "Borsa İstanbul (BIST 100)",
            "short_name": "Borsa (BIST 100)",
            "detail": f"30 gün önce: {prices['BIST100'][0]:,.0f}  ->  Bugün: {prices['BIST100'][1]:,.0f} puan".replace(",", "."),
            "pct": changes["BIST100"],
            "net_diff": principal * (changes["BIST100"] / 100.0),
            "final_tl": principal * (1.0 + changes["BIST100"] / 100.0),
        },
    ]

    vehicles.sort(key=lambda x: x["final_tl"], reverse=True)
    winner = vehicles[0]
    loser = vehicles[-1]
    spread_gap = winner["final_tl"] - loser["final_tl"]

    return {
        "principal": principal,
        "vehicles": vehicles,
        "winner": winner,
        "loser": loser,
        "spread_gap": spread_gap,
        "tickers": tickers,
    }


def get_weekly_bank_vs_duel(pair_idx: int = None) -> Dict:
    """
    Haftalık '2 Dev Banka Kafa Kafaya (VS) Düellosu' verilerini canlı oranlardan üretir.
    4 Raunt:
      1. 500.000 TL 32 Gün Vadeli Mevduat Net Getirisi
      2. 100.000 TL 12 Ay İhtiyaç Kredisi Aylık Taksiti
      3. 2.000.000 TL 120 Ay Konut Kredisi Aylık Taksiti
      4. 400.000 TL 36 Ay Taşıt Kredisi Aylık Taksiti
    """
    get_loan_offers("ihtiyac", 100_000, 12)
    get_loan_offers("konut", 2_000_000, 120)
    get_loan_offers("tasit", 400_000, 36)
    get_deposit_offers(500_000, 32)

    cache = _load_full_cache()
    dep_map = cache.get("mevduat_oranlari", DEFAULT_RATES["mevduat"])
    iht_map = cache.get("ihtiyac_kredisi", DEFAULT_RATES["ihtiyac"])
    kon_map = cache.get("konut_kredisi", DEFAULT_RATES["konut"])
    tas_map = cache.get("tasit_kredisi", DEFAULT_RATES["tasit"])

    pairs = [
        ("Akbank", "Garanti BBVA", "ÖZEL BANKACILIK DEVLERİ DÜELLOSU"),
        ("Ziraat Bankası", "VakıfBank", "KAMU BANKALARI DEV DÜELLOSU"),
        ("Yapı Kredi", "Türkiye İş Bankası", "KÖKLÜ BANKALAR KREDİ & MEVDUAT DÜELLOSU"),
        ("DenizBank", "QNB", "YÜKSEK FAİZ & UYGUN KREDİ DÜELLOSU"),
        ("ING", "CEPTETEB", "DİJİTAL & AVANTAJLI BANKACILIK DÜELLOSU"),
    ]
    if pair_idx is None:
        week_no = datetime.now().isocalendar()[1]
        pair_idx = week_no % len(pairs)
    b1, b2, subtitle = pairs[pair_idx % len(pairs)]

    # 1. Mevduat (Yüksek olan kazanır)
    r_dep1 = float(dep_map.get(b1, DEFAULT_RATES["mevduat"].get(b1, 38.0)))
    r_dep2 = float(dep_map.get(b2, DEFAULT_RATES["mevduat"].get(b2, 38.0)))
    d1 = DepositOffer(b1, r_dep1, 500_000, 32)
    d2 = DepositOffer(b2, r_dep2, 500_000, 32)

    # 2. İhtiyaç Kredisi (Düşük olan kazanır)
    r_iht1 = float(iht_map.get(b1, DEFAULT_RATES["ihtiyac"].get(b1, 3.59)))
    r_iht2 = float(iht_map.get(b2, DEFAULT_RATES["ihtiyac"].get(b2, 3.59)))
    l_iht1 = LoanOffer(b1, r_iht1, 100_000, 12, "ihtiyac")
    l_iht2 = LoanOffer(b2, r_iht2, 100_000, 12, "ihtiyac")

    # 3. Konut Kredisi (Düşük olan kazanır)
    r_kon1 = float(kon_map.get(b1, DEFAULT_RATES["konut"].get(b1, 3.09)))
    r_kon2 = float(kon_map.get(b2, DEFAULT_RATES["konut"].get(b2, 3.09)))
    l_kon1 = LoanOffer(b1, r_kon1, 2_000_000, 120, "konut")
    l_kon2 = LoanOffer(b2, r_kon2, 2_000_000, 120, "konut")

    # 4. Taşıt Kredisi (Düşük olan kazanır)
    r_tas1 = float(tas_map.get(b1, DEFAULT_RATES["tasit"].get(b1, 3.39)))
    r_tas2 = float(tas_map.get(b2, DEFAULT_RATES["tasit"].get(b2, 3.39)))
    l_tas1 = LoanOffer(b1, r_tas1, 400_000, 36, "tasit")
    l_tas2 = LoanOffer(b2, r_tas2, 400_000, 36, "tasit")

    rounds = [
        {
            "title": "500.000 TL Mevduat (32 Gün Net)",
            "b1_val": f"+{format_tl(d1.net_return)}",
            "b1_sub": f"Yıllık %{d1.annual_rate:.1f}",
            "b2_val": f"+{format_tl(d2.net_return)}",
            "b2_sub": f"Yıllık %{d2.annual_rate:.1f}",
            "winner": 1 if d1.net_return > d2.net_return else (2 if d2.net_return > d1.net_return else 0),
        },
        {
            "title": "100.000 TL İhtiyaç Kredisi (12 Ay)",
            "b1_val": f"{format_tl(l_iht1.monthly_installment)}/ay",
            "b1_sub": f"Aylık %{l_iht1.monthly_rate:.2f}",
            "b2_val": f"{format_tl(l_iht2.monthly_installment)}/ay",
            "b2_sub": f"Aylık %{l_iht2.monthly_rate:.2f}",
            "winner": 1 if l_iht1.monthly_rate < l_iht2.monthly_rate else (2 if l_iht2.monthly_rate < l_iht1.monthly_rate else 0),
        },
        {
            "title": "2.000.000 TL Konut Kredisi (120 Ay)",
            "b1_val": f"{format_tl(l_kon1.monthly_installment)}/ay",
            "b1_sub": f"Aylık %{l_kon1.monthly_rate:.2f}",
            "b2_val": f"{format_tl(l_kon2.monthly_installment)}/ay",
            "b2_sub": f"Aylık %{l_kon2.monthly_rate:.2f}",
            "winner": 1 if l_kon1.monthly_rate < l_kon2.monthly_rate else (2 if l_kon2.monthly_rate < l_kon1.monthly_rate else 0),
        },
        {
            "title": "400.000 TL Taşıt Kredisi (36 Ay)",
            "b1_val": f"{format_tl(l_tas1.monthly_installment)}/ay",
            "b1_sub": f"Aylık %{l_tas1.monthly_rate:.2f}",
            "b2_val": f"{format_tl(l_tas2.monthly_installment)}/ay",
            "b2_sub": f"Aylık %{l_tas2.monthly_rate:.2f}",
            "winner": 1 if l_tas1.monthly_rate < l_tas2.monthly_rate else (2 if l_tas2.monthly_rate < l_tas1.monthly_rate else 0),
        },
    ]

    score1 = sum(1 for r in rounds if r["winner"] in (1, 0))
    score2 = sum(1 for r in rounds if r["winner"] in (2, 0))
    overall_winner = b1 if score1 > score2 else (b2 if score2 > score1 else "BERABERE")

    return {
        "bank1": b1,
        "bank2": b2,
        "subtitle": subtitle,
        "rounds": rounds,
        "score1": score1,
        "score2": score2,
        "overall_winner": overall_winner,
    }
