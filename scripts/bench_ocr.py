"""OCR benchmark: the catalog's OCR models on the same generated pages, through the app's own OCR path.

Pages are synthetic so the exact text is known and nothing private is needed: 5 kinds (invoices with and without table
borders, a financial table, a dense letter, a form) x English and Italian x 3 qualities (clean render, office scan,
phone photo). The seed makes them identical on every run.

Per model: character error rate on the page text, how many key values (amounts, dates, IBANs, VAT numbers, codes) come
back exactly, how many table rows come back as rows with the right cells, seconds per page (after a warm-up page) and
the llama-server's memory footprint.

    cd backend && uv run python ../scripts/bench_ocr.py [--out DIR] [--pages N]

The models must be downloaded (Settings, or a first run). Takes about 5 minutes on an M-series Mac.
"""
import argparse
import asyncio
import dataclasses
import io
import json
import platform
import random
import re
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import ingest, models, runtime  # noqa: E402

SEED = 20261202
W, H, M = 1240, 1754, 90   # A4 at 150 dpi, margin
FONT_DIR = Path("/System/Library/Fonts/Supplemental")
FONTS = ["Arial", "Times New Roman", "Georgia", "Verdana", "Courier New"]

T = {
    "en": dict(invoice="INVOICE No.", date="Date", sender="From", vat="VAT", to="To", cols=["Description", "Qty", "Unit price", "Amount"],
               subtotal="Subtotal", tax="VAT 22%", total="Total due", due="Payment due by", report="Quarterly cost report",
               report_cols=["Cost centre", "Q1", "Q2", "Q3", "Q4", "Total"], po="PURCHASE ORDER",
               items=["Sensor module SM-40", "Calibration service", "Annual software licence", "On-site support (day)",
                      "Network switch 24p", "Cable kit CAT6 (50 m)", "Training session", "Spare battery pack",
                      "Maintenance contract", "Rack shelf 2U"],
               centres=["Administration", "Sales", "Engineering", "Logistics", "Customer care", "IT services", "Marketing", "Facilities"]),
    "it": dict(invoice="FATTURA N.", date="Data", sender="Fornitore", vat="P.IVA", to="Cliente", cols=["Descrizione", "Qtà", "Prezzo unitario", "Importo"],
               subtotal="Imponibile", tax="IVA 22%", total="Totale da pagare", due="Scadenza pagamento", report="Report trimestrale dei costi",
               report_cols=["Centro di costo", "T1", "T2", "T3", "T4", "Totale"], po="ORDINE DI ACQUISTO",
               items=["Modulo sensore SM-40", "Servizio di taratura", "Licenza software annuale", "Supporto on-site (giornata)",
                      "Switch di rete 24 porte", "Kit cavi CAT6 (50 m)", "Sessione di formazione", "Batteria di ricambio",
                      "Contratto di manutenzione", "Ripiano rack 2U"],
               centres=["Amministrazione", "Vendite", "Ingegneria", "Logistica", "Assistenza clienti", "Servizi IT", "Marketing", "Servizi generali"]),
}
COMPANIES = ["Northwind Components Ltd", "Officine Rossi S.r.l.", "Acme Studio S.r.l.", "Harbor Systems SpA",
             "Brightline Logistics Ltd", "Studio Bianchi & Partners", "Delta Impianti S.r.l.", "Fjord Analytics AB"]
CITIES = ["Trieste", "Milano", "Leeds", "Torino", "Padova", "Bologna", "Udine", "Verona"]
SENTENCES = {
    "en": ["The contract {code} between {company} and {company2} starts on {date} and runs for {n} months.",
           "The monthly fee is {amount} EUR, invoiced on day {day} of each month.",
           "Late payments accrue interest at {pct}% per year after {n} days.",
           "Support requests are answered within {n} business hours; urgent tickets go to {phone}.",
           "The supplier will deliver {n} units of {item} to the warehouse in {city} by {date}.",
           "Either party may end the agreement with {n} days' written notice sent to {email}.",
           "All prices exclude VAT, which is charged at {pct}% where applicable.",
           "The minutes were approved on {date}; the next review is planned for {date2}.",
           "Order {code} was shipped from {city} with tracking number {track}.",
           "The deposit of {amount} EUR must be paid to IBAN {iban} before work begins."],
    "it": ["Il contratto {code} tra {company} e {company2} decorre dal {date} e ha una durata di {n} mesi.",
           "Il canone mensile è di {amount} EUR, fatturato il giorno {day} di ogni mese.",
           "I pagamenti in ritardo maturano interessi al {pct}% annuo dopo {n} giorni.",
           "Le richieste di assistenza ricevono risposta entro {n} ore lavorative; i casi urgenti vanno al {phone}.",
           "Il fornitore consegnerà {n} unità di {item} al magazzino di {city} entro il {date}.",
           "Ciascuna parte può recedere con un preavviso scritto di {n} giorni inviato a {email}.",
           "Tutti i prezzi si intendono IVA esclusa, applicata al {pct}% ove previsto.",
           "Il verbale è stato approvato il {date}; la prossima revisione è prevista per il {date2}.",
           "L'ordine {code} è partito da {city} con numero di spedizione {track}.",
           "L'acconto di {amount} EUR va versato sull'IBAN {iban} prima dell'inizio dei lavori."],
}


# --- page generation -------------------------------------------------------------------------------------------------

def money(v: float, lang: str) -> str:
    s = f"{v:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".") if lang == "it" else s


class Page:
    """Draws lines top to bottom and records the text a perfect OCR would return, in reading order."""

    def __init__(self, rng: random.Random, font_name: str, size: int):
        self.rng, self.img = rng, Image.new("RGB", (W, H), "white")
        self.d, self.y, self.lines, self.keys, self.rows = ImageDraw.Draw(self.img), M, [], [], []
        self.font_name = font_name
        self.f, self.bold = self.font(size), self.font(size, bold=True)
        self.big = self.font(size + 12, bold=True)

    def font(self, size: int, bold=False):
        path = FONT_DIR / f"{self.font_name}{' Bold' if bold else ''}.ttf"
        return ImageFont.truetype(str(path), size) if path.exists() else ImageFont.load_default(size)

    def text(self, s: str, font=None, gap=10):
        """One paragraph, wrapped to the page width."""
        font, para, line = font or self.f, [], ""
        for w in s.split():
            if line and self.d.textlength(f"{line} {w}", font=font) > W - 2 * M:
                para.append(line)
                line = w
            else:
                line = f"{line} {w}".strip()
        for line in [*para, line]:
            self.d.text((M, self.y), line, fill="black", font=font)
            self.y += int(font.size * 1.35)
        self.lines.append(" ".join([*para, line]))
        self.y += gap

    def table(self, rows: list[list[str]], borders: bool, shade_header=False):
        widths = [max(self.d.textlength(r[i], font=self.bold if j == 0 else self.f) for j, r in enumerate(rows)) + 36
                  for i in range(len(rows[0]))]
        widths[0] += (W - 2 * M) - sum(widths)   # first column takes the free width
        h = int(self.f.size * 1.9)
        for j, row in enumerate(rows):
            x = M
            if j == 0 and shade_header:
                self.d.rectangle((M, self.y, W - M, self.y + h), fill=(225, 225, 225))
            for i, cell in enumerate(row):
                font = self.bold if j == 0 else self.f
                tx = x + 12 if i == 0 else x + widths[i] - 12 - self.d.textlength(cell, font=font)   # numbers right-aligned
                self.d.text((tx, self.y + (h - font.size) // 2), cell, fill="black", font=font)
                if borders:
                    self.d.rectangle((x, self.y, x + widths[i], self.y + h), outline="black", width=1)
                x += widths[i]
            if not borders and j == 0:
                self.d.line((M, self.y + h, W - M, self.y + h), fill="black", width=1)
            self.y += h
        self.lines += [" ".join(r) for r in rows]
        self.rows += rows
        self.y += 24

    @property
    def truth(self) -> str:
        return "\n".join(self.lines).strip()


def values(rng: random.Random, lang: str) -> dict:
    d = lambda: f"{rng.randint(1, 28):02d}/{rng.randint(1, 12):02d}/2026"
    return dict(
        code=f"{rng.choice(['CT', 'PO', 'OR'])}-{rng.randint(1000, 9999)}", **dict(zip(("company", "company2"), rng.sample(COMPANIES, 2))), date=d(), date2=d(), n=rng.choice([3, 5, 10, 12, 14, 24, 30, 36, 60, 90]),
        day=rng.randint(1, 28), pct=rng.choice([2.5, 4, 8, 10, 22]), city=rng.choice(CITIES),
        phone=f"+39 040 {rng.randint(100, 999)} {rng.randint(1000, 9999)}",
        email=f"{rng.choice(['legal', 'admin', 'contratti', 'ufficio'])}@{rng.choice(['northwind', 'rossi', 'acme', 'harbor'])}.it",
        track=f"{rng.randint(10**11, 10**12 - 1)}",
        iban=" ".join(re.findall(".{1,4}", f"IT{rng.randint(10, 99)}{rng.choice('ABCDEFGHLMNPRSTUVZ')}"
                                          + "".join(str(rng.randint(0, 9)) for _ in range(22)))),
        vat=f"{rng.randint(10**10, 10**11 - 1)}", amount=money(rng.randint(200, 48000) + rng.choice([0, 0.5, 0.9]), lang), item=rng.choice(T[lang]["items"]))


def invoice(p: Page, lang: str, borders: bool):
    t, v, rng = T[lang], values(p.rng, lang), p.rng
    number = f"2026/{rng.randint(100, 9999):04d}"
    p.text(f"{t['invoice']} {number}", p.big, gap=20)
    p.text(f"{t['date']}: {v['date']}", gap=0)
    p.text(f"{t['sender']}: {v['company']} - {t['vat']} {v['vat']}", gap=0)
    p.text(f"{t['to']}: {v['company2']}, {v['city']}", gap=30)
    rows, subtotal = [t["cols"]], 0.0
    for item in rng.sample(t["items"], rng.randint(4, 7)):
        qty, price = rng.randint(1, 40), rng.choice([18.5, 45, 85, 120, 249.9, 600, 1200, 1475.25])
        subtotal += qty * price
        rows.append([item, str(qty), money(price, lang), money(qty * price, lang)])
    p.table(rows, borders, shade_header=borders)
    tax = round(subtotal * 0.22, 2)
    for label, val in ((t["subtotal"], subtotal), (t["tax"], tax), (t["total"], subtotal + tax)):
        p.text(f"{label}: {money(val, lang)} EUR", gap=0)
    p.y += 20
    p.text(f"IBAN {v['iban']}", gap=0)
    p.text(f"{t['due']}: {v['date2']}")
    p.keys += [number, v["date"], v["date2"], v["vat"], v["iban"], money(subtotal, lang), money(tax, lang),
               money(subtotal + tax, lang), *[c for r in rows[1:] for c in r[2:]]]


def report(p: Page, lang: str):
    t, rng = T[lang], p.rng
    p.text(t["report"] + " 2026", p.big, gap=20)
    p.text(" ".join(rng.sample(SENTENCES[lang], 2)).format(**values(rng, lang)), gap=30)
    rows = [t["report_cols"]]
    for c in t["centres"]:
        q = [rng.randint(8000, 250000) + rng.randint(0, 99) / 100 for _ in range(4)]
        rows.append([c, *[money(x, lang) for x in q], money(sum(q), lang)])
    p.table(rows, borders=True, shade_header=True)
    p.keys += [c for r in rows[1:] for c in r[1:]]


def letter(p: Page, lang: str):
    rng = p.rng
    v = values(rng, lang)
    p.text(f"{v['city']}, {v['date']}", gap=30)
    p.text(f"{v['company2']}", p.bold, gap=30)
    while p.y < H - M - 220:
        v = values(rng, lang)
        p.text(" ".join(s.format(**v) for s in rng.sample(SENTENCES[lang], 3)), gap=16)
        p.keys += [x for k, x in v.items() if k in ("code", "date", "amount", "phone", "email", "track", "iban")
                   and any(f"{{{k}}}" in s for s in SENTENCES[lang])]
    # keep only values that are actually on the page
    p.keys = [k for k in dict.fromkeys(p.keys) if k in p.truth]


def form(p: Page, lang: str):
    t, v, rng = T[lang], values(p.rng, lang), p.rng
    en = lang == "en"
    p.text(f"{t['po']} {v['code']}", p.big, gap=24)
    fields = [("Supplier" if en else "Fornitore", v["company"]), (t["vat"], v["vat"]),
              ("Delivery address" if en else "Indirizzo di consegna", f"Via Roma {rng.randint(1, 200)}, {v['city']}"),
              ("Delivery date" if en else "Data di consegna", v["date"]), ("Contact" if en else "Referente", v["email"]),
              ("Phone" if en else "Telefono", v["phone"]), ("Cost centre" if en else "Centro di costo", f"CC-{rng.randint(100, 999)}"),
              ("Budget" if en else "Budget", f"{money(rng.randint(1000, 90000) + 0.5, lang)} EUR"), ("IBAN", v["iban"]),
              ("Tracking" if en else "Spedizione", v["track"]), ("Approved on" if en else "Approvato il", v["date2"])]
    for k, val in fields:
        p.text(f"{k}: {val}", gap=4)
        p.keys.append(val)


KINDS = {"invoice_borders": lambda p, l: invoice(p, l, True), "invoice_borderless": lambda p, l: invoice(p, l, False),
         "table_report": report, "letter_dense": letter, "form": form}


def degrade(img: Image.Image, quality: str, rng: random.Random) -> Image.Image:
    if quality == "clean":
        return img
    angle, blur, sigma, jpeg = (rng.uniform(-1, 1), 0.6, 10, 40) if quality == "scan" else (rng.uniform(-2.5, 2.5), 1.0, 16, 30)
    img = img.convert("L").rotate(angle, resample=Image.BICUBIC, expand=False, fillcolor=255)
    if quality == "photo":   # uneven light, lower resolution
        light = Image.linear_gradient("L").rotate(rng.choice([0, 90, 180, 270])).resize(img.size)
        img = ImageChops.multiply(img, light.point(lambda x: 160 + x * 95 // 255))
        img = img.resize((int(W * 0.6), int(H * 0.6)), Image.BILINEAR).resize((W, H), Image.BILINEAR)
    img = img.filter(ImageFilter.GaussianBlur(blur))
    img = ImageChops.add(img, Image.effect_noise(img.size, sigma), offset=-128)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=jpeg)
    return Image.open(buf).convert("RGB")


def pages(limit: int | None):
    rng = random.Random(SEED)
    out = []
    for kind, draw in KINDS.items():
        for lang in ("en", "it"):
            for quality in ("clean", "scan", "photo"):
                p = Page(rng, rng.choice(FONTS), rng.choice([17, 18, 19, 20]))
                draw(p, lang)
                out.append(dict(id=f"{kind}-{lang}-{quality}", kind=kind, lang=lang, quality=quality, truth=p.truth,
                                keys=list(dict.fromkeys(p.keys)), rows=p.rows, img=degrade(p.img, quality, rng)))
    return out[:limit]


# --- scoring ---------------------------------------------------------------------------------------------------------

def norm(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"^\s*\|?[\s:|-]*-{3,}[\s:|-]*$", " ", text, flags=re.M)   # markdown table separators
    text = re.sub(r"[|#*`_]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def table_rows(text: str) -> list[list[str]]:
    return [[c.strip() for c in line.strip().strip("|").split("|")] for line in text.splitlines() if "|" in line]


def score(page: dict, out: str) -> dict:
    truth, got = norm(page["truth"]), norm(out)
    flat = re.sub(r"\s+", " ", out)
    found = [r for r in table_rows(out)]
    return dict(cer=levenshtein(truth, got) / len(truth),
                keys=sum(k in flat for k in page["keys"]), keys_total=len(page["keys"]),
                rows=sum(r in found for r in page["rows"]), rows_total=len(page["rows"]))


# --- running ---------------------------------------------------------------------------------------------------------

def footprint_mb(model_file: str) -> int:
    pid = subprocess.run(["pgrep", "-f", model_file], capture_output=True, text=True).stdout.split()
    if not pid or platform.system() != "Darwin":
        return 0
    out = subprocess.run(["footprint", "-p", pid[0]], capture_output=True, text=True).stdout
    m = re.search(r"Footprint: ([\d.]+) (MB|GB)", out)
    return int(float(m[1]) * (1024 if m[2] == "GB" else 1)) if m else 0


async def bench(spec: models.Spec, data: list[dict], out_dir: Path) -> dict:
    models._active["ocr"] = spec
    await ingest._ocr(ingest._fit(data[0]["img"]))   # warm-up: starts the server and loads the model
    results = []
    for page in data:
        t = time.perf_counter()
        out = await ingest._ocr(ingest._fit(page["img"]))
        dt = time.perf_counter() - t
        (out_dir / f"{page['id']}.{spec.file.removesuffix('.gguf')}.md").write_text(out)
        r = dict(id=page["id"], kind=page["kind"], lang=page["lang"], quality=page["quality"], seconds=round(dt, 2), **score(page, out))
        results.append(r)
        print(f"  {page['id']:34} {dt:5.1f}s  CER {r['cer']:.3f}  keys {r['keys']}/{r['keys_total']}  rows {r['rows']}/{r['rows_total']}", flush=True)
    mem = footprint_mb(spec.file)
    runtime.release("ocr")
    return dict(model=spec.name, ref=spec.ref, memory_mb=mem, pages=results)


def summary(run: dict, where=lambda r: True) -> dict:
    rs = [r for r in run["pages"] if where(r)]
    keys, rows = sum(r["keys_total"] for r in rs), sum(r["rows_total"] for r in rs)
    return dict(cer=sum(r["cer"] for r in rs) / len(rs), keys=sum(r["keys"] for r in rs) / keys if keys else None,
                rows=sum(r["rows"] for r in rs) / rows if rows else None, seconds=sum(r["seconds"] for r in rs) / len(rs))


def report_md(runs: list[dict]) -> str:
    pct = lambda x: "–" if x is None else f"{100 * x:.1f}%"
    lines = ["| | " + " | ".join(r["model"] for r in runs) + " |", "|---|" + "---|" * len(runs)]
    s = [summary(r) for r in runs]
    lines += [f"| Character error rate (lower is better) | " + " | ".join(pct(x["cer"]) for x in s) + " |",
              f"| Key values exact (amounts, dates, IBANs, codes) | " + " | ".join(pct(x["keys"]) for x in s) + " |",
              f"| Table rows with the right cells | " + " | ".join(pct(x["rows"]) for x in s) + " |",
              f"| Seconds per page | " + " | ".join(f"{x['seconds']:.1f}" for x in s) + " |",
              f"| Memory (llama-server footprint) | " + " | ".join(f"{r['memory_mb'] / 1024:.1f} GB" for r in runs) + " |"]
    for title, field, groups in (("By page quality", "quality", ("clean", "scan", "photo")),
                                 ("By page kind", "kind", tuple(KINDS)), ("By language", "lang", ("en", "it"))):
        lines += ["", f"**{title}** (character error rate · key values · seconds per page)", "",
                  "| | " + " | ".join(r["model"] for r in runs) + " |", "|---|" + "---|" * len(runs)]
        for g in groups:
            cells = [summary(r, lambda p, g=g: p[field] == g) for r in runs]
            lines.append(f"| {g} | " + " | ".join(f"{pct(c['cer'])} · {pct(c['keys'])} · {c['seconds']:.1f}s" for c in cells) + " |")
    return "\n".join(lines)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("bench-ocr"))
    ap.add_argument("--pages", type=int)
    ap.add_argument("--only", help="benchmark only the catalog OCR model whose name contains this")
    ap.add_argument("--prompt", help="use this prompt instead of the catalog's")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    data = pages(args.pages)
    for p in data:
        p["img"].save(args.out / f"{p['id']}.jpg", quality=90)
    specs = [s for s in models.LLAMA_CATALOG if s.role == "ocr" and (args.only or "").lower() in s.name.lower()]
    if args.prompt:
        specs = [dataclasses.replace(s, prompt=args.prompt, name=f"{s.name}, prompt {args.prompt!r}") for s in specs]
    missing = [s.name for s in specs if not s.downloaded]
    if missing:
        sys.exit(f"not downloaded: {', '.join(missing)}")
    runs = []
    for spec in specs:
        print(f"{spec.name}", flush=True)
        runs.append(await bench(spec, data, args.out))
    (args.out / "results.json").write_text(json.dumps(runs, indent=1))
    md = report_md(runs)
    (args.out / "results.md").write_text(md + "\n")
    print("\n" + md)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        runtime.shutdown()
