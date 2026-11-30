"""Build the public ULLYSES edition or an operator-specified multiband edition."""

import argparse
from collections import defaultdict
import hashlib
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

from .files import digest, publish, read

FOCUS = "GM Aur"
SOURCES = {
    "GM Aur": "dr3:156907907082740480", "BP Tau": "dr3:164832740220756608",
    "RU Lup": "dr3:6010114558131195392", "TW Hya": "dr3:5401795662560500352",
}
CUTOFF = 59900  # Gap between the two publicly defined GM Aur monitoring seasons (MJD).
HASHES = {
    "GM Aur": ("a20c8c98f6da7fe7aa59e84cfb37249fb3a444d0bec2c234211767be1ebb1296",
               "44b640647b9580905a68289d8f44b2c8fb1b4191c4010c219c4cb2166780ba0f"),
    "BP Tau": ("e342ba03db1ab8b903cbcd422d2ca8702b8460d1ad99724a57b4c047d23f4a45",
               "ea9e8981afd7b5c39ac46094bc396c89e1cc6d3a5fa2d32308a5f74a4407fbb7"),
    "RU Lup": ("18d04112ce743163d5478700e8b03b0205cebd6793874f3a667f74835bbee3d1",
               "cc9e7bcb130d9032b2135591b68be62d07fc62fbe8c2f67715116197e3ad9509"),
    "TW Hya": ("0d194c1f076f4ba874632fffe81344bdf0efb4c0360223024f5503fd3e1eb872",
               "52fa576a628494545c63cb0415a5b040cc060749618fe85158385c795b587cf8"),
}


def archive_file(root, name, url, checksum):
    path = root / name
    if path.exists():
        data = path.read_bytes()
    else:
        import requests
        reply = requests.get(url, timeout=90)
        reply.raise_for_status()
        data = reply.content
    if hashlib.sha256(data).hexdigest() != checksum:
        raise ValueError(f"Archive product checksum changed: {name}")
    if not path.exists():
        with NamedTemporaryFile(dir=root, delete=False) as temporary:
            partial = Path(temporary.name)
            temporary.write(data)
        try:
            partial.replace(path)
        finally:
            partial.unlink(missing_ok=True)
    return path


def dev_rows(name, root):
    import numpy as np
    from astropy.io import fits

    slug = "v-" + name.lower().replace(" ", "-")
    spec = f"hlsp_ullyses_hst_cos_{slug}_g230l_dr7_tss.fits"
    phot = f"hlsp_ullyses_lcogt_04m_{slug}_uprime-v-iprime_dr7_tss.fits"
    products = []
    audit = {"products": [], "hst_rows": [], "photometry_rows": [], "visits": []}
    for filename, checksum in zip((spec, phot), HASHES[name], strict=True):
        url = f"https://archive.stsci.edu/hlsps/ullyses/{slug}/dr7/{filename}"
        path = archive_file(root, filename, url, checksum)
        with fits.open(path, memmap=False) as hdus:
            sci = hdus["SCIENCE"].data[0]
            prov = hdus["PROVENANCE"].data
            if not np.array_equal(sci["MJDSTART"], prov["MJD_BEG"]):
                raise ValueError("Product row index no longer matches provenance")
            products.append(({k: sci[k].astype("float64") for k in hdus["SCIENCE"].columns.names},
                             list(prov["FILENAME"])))
            audit["products"].append({"name": filename, "url": url, "sha256": checksum})
    (hst, hnames), (lco, lnames) = products
    ht = (hst["MJDSTART"] + hst["MJDEND"]) / 2
    lt = (lco["MJDSTART"] + lco["MJDEND"]) / 2
    wave = hst["WAVELENGTH"]
    select = (wave >= 2900) & (wave <= 2950)
    if not select.any() or not np.array_equal(lco["WAVELENGTH"], [3560, 5450, 7670]):
        raise ValueError("Unexpected wavelength grid")
    valid = np.isfinite(lco["FLUX"]) & np.isfinite(lco["ERROR"]) & (lco["ERROR"] > 0)
    for i, filename in enumerate(lnames):
        audit["photometry_rows"].append({"ordinal": i + 1, "filename": filename,
                                         "valid_bands": [b for b, ok in zip(("u'", "V", "i'"), valid[i]) if ok]})

    def nearest(day, column):
        indices = np.flatnonzero(valid[:, column])
        if len(indices) == 0:
            return None
        i = int(indices[np.argmin(abs(lt[indices] - day))])
        offset = float(24 * (lt[i] - day))
        if abs(offset) > 12:
            return None
        return {"value": round(float(lco["FLUX"][i, column]) * 1e14, 8),
                "sigma": round(float(lco["ERROR"][i, column]) * 1e14, 8),
                "offset_hours": round(offset, 5), "row": i + 1}

    spectra = {}
    for i, filename in enumerate(hnames):
        f, e = hst["FLUX"][i], hst["ERROR"][i]
        good = select & np.isfinite(f) & np.isfinite(e) & (e > 0)
        used = int(good.sum())
        audit["hst_rows"].append({"ordinal": i + 1, "filename": filename,
                                  "band_pixels": used, "eligible": bool(used >= 0.8 * select.sum())})
        if used >= 0.8 * select.sum():
            spectra[i] = {"wavelength_A": wave[good].round(4).tolist(),
                          "flux": (f[good] * 1e14).round(8).tolist(),
                          "sigma": (e[good] * 1e14).round(8).tolist()}
    # Group temporally adjacent HST exposures first, including those missing the band.
    order = np.argsort(ht, kind="stable")
    groups = np.split(order, np.where(np.diff(ht[order]) > 0.35)[0] + 1)
    rows = []
    for number, group in enumerate(groups, 1):
        rid = f"{slug[2:]}-{number:02}"
        ids = [int(i) for i in group if i in spectra]
        log = {"id": rid, "hst_ordinals": [int(i) + 1 for i in group]}
        audit["visits"].append(log)
        if not ids:
            log["status"] = "insufficient spectral coverage"
            continue
        day = float(np.mean(ht[ids]))
        bands = {b: nearest(day, j) for j, b in enumerate(("u'", "V", "i'"))}
        if not bands["V"]:
            log["status"] = "no V within 12 h"
            continue
        log.update(status="paired", used_hst=[i + 1 for i in ids],
                   photometry={b: m["row"] for b, m in bands.items() if m})
        samples = [spectra[i] for i in ids]
        means = [np.mean(s["flux"]) for s in samples]
        variances = [np.sum(np.square(s["sigma"])) / len(s["sigma"]) ** 2 for s in samples]
        v = bands.pop("V")
        row = {"id": rid, "source": name, "day": round(day, 7), "v": v["value"],
               "v_sigma": v["sigma"], "v_offset_hours": v["offset_hours"],
               "y": round(float(np.mean(means)), 8),
               "y_sigma": round(float(np.sqrt(sum(variances)) / len(ids)), 8),
               "aux": {b: {k: m[k] for k in ("value", "sigma", "offset_hours")}
                       for b, m in bands.items() if m}}
        if name == FOCUS and day < CUTOFF:
            row["spectra"] = samples
        rows.append(row)
    return rows, audit


def development(source, output):
    source.mkdir(parents=True, exist_ok=True)
    history, later, provenance = [], [], {}
    for name in SOURCES:
        rows, audit = dev_rows(name, source)
        history.extend(r for r in rows if r["day"] < CUTOFF)
        if name == FOCUS:
            later.extend(r for r in rows if r["day"] >= CUTOFF)
        provenance[name] = audit
    spec = {"focus": FOCUS, "sources": SOURCES, "time_unit": "MJD (days)",
            "target": "HST/COS G230L mean flux density, 2900–2950 Å",
            "unit": "10^-14 erg s^-1 cm^-2 Å^-1", "v_band": "LCOGT V (5450 Å)",
            "method": "Per exposure, arithmetic mean of finite band pixels with positive finite errors and at least 80% coverage. Equal-weight exposure means within each visit. Formal 1σ propagates diagonal errors only. V and each optional band use their nearest valid measurement within ±12 h. Signed offsets are optical minus HST time."}
    return publish(output, "ullyses-gm-aur-dev", spec, history, later, provenance)


def catalog_rows(path):
    """Read VizieR JD,Mag,Filter TSV. Keep duplicates and original data ordinals."""
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if not parts or not parts[0][0].isdigit():
            continue
        if len(parts) != 3:
            raise ValueError("Expected JD, Mag, Filter")
        day, mag = map(float, parts[:2])
        if not math.isfinite(day) or not math.isfinite(mag):
            raise ValueError("Invalid catalogue measurement")
        rows.append({"row": len(rows) + 1, "jd": day, "mag": mag, "band": parts[2]})
    return rows


def independent(recipe_path, output):
    recipe = read(recipe_path)
    path = recipe_path.parent / recipe["table"]
    raw = catalog_rows(path)
    if digest(raw) != recipe["rows_sha256"]:
        raise ValueError("Independent input rows or their order changed")
    nights = defaultdict(lambda: defaultdict(list))
    for r in raw:
        nights[math.floor(r["jd"])][r["band"]].append(r)
    rows, audit = [], []
    for day, bands in sorted(nights.items()):
        # One U/V pair per fixed noon-to-noon JD block. Choose by time offset alone.
        matches = [(abs(u["jd"] - v["jd"]), u["row"], v["row"], u, v)
                   for u in bands["U"] for v in bands["V"] if abs(u["jd"] - v["jd"]) <= 1 / 24]
        if not matches:
            audit.append({"block": day, "status": "no U/V within 1 h"})
            continue
        _, _, _, u, v = min(matches)
        rid = f"visit-{len(rows)+1:02}"
        aux, used = {}, {"U": u["row"], "V": v["row"]}
        for b in ("B", "R", "I"):
            if not bands[b]:
                continue
            obs = min(bands[b], key=lambda r: (abs(r["jd"] - u["jd"]), r["row"]))
            delta = (obs["jd"] - u["jd"]) * 24
            if abs(delta) <= 1:
                aux[b] = {"value": obs["mag"], "sigma": None, "offset_hours": round(delta, 5)}
                used[b] = obs["row"]
        audit.append({"id": rid, "block": day, "used_rows": used, "status": "paired"})
        rows.append({"id": rid, "source": "Object B", "day": u["jd"], "v": v["mag"], "v_sigma": None,
                     "v_offset_hours": round((v["jd"] - u["jd"]) * 24, 5),
                     "y": u["mag"], "y_sigma": None, "aux": aux})
    if not rows:
        raise ValueError("No paired observations")
    origin = rows[0]["day"]
    for r in rows:
        r["day"] = round(r["day"] - origin, 6)
    split = int(len(rows) * 0.6)
    spec = {"focus": "Object B", "time_unit": "days since first paired visit",
            "target": "Ground-based U-band magnitude", "unit": "mag", "v_band": "Ground-based V magnitude",
            "method": "One closest U/V pair within one hour per fixed 24 h block. Optional bands are measured in magnitudes, with the same one-hour limit. Smaller magnitudes are brighter. Individual errors were not supplied. Signed offsets are filter time minus U time."}
    provenance = {"recipe": recipe, "raw_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                  "raw_rows": raw, "selections": audit, "epoch_origin_jd": origin}
    return publish(output, "independent-multiband-blind", spec, rows[:split], rows[split:], provenance)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="edition", required=True)
    dev = sub.add_parser("dev")
    dev.add_argument("--source", type=Path, required=True)
    blind = sub.add_parser("blind")
    blind.add_argument("--recipe", type=Path, required=True)
    for cmd in (dev, blind):
        cmd.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    packet = (development(args.source, args.output) if args.edition == "dev"
              else independent(args.recipe, args.output))
    print(f"{packet['task_id']}  history={len(packet['history'])}  test={len(packet['test'])}  {digest(packet)}")
