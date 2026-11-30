"""Evidence-derived keys, development edition boundaries, and hosted/local task parity."""
from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from astro_pipeline import benchmark_seeds as seeds, mcp_server as mcp
from astro_pipeline.library.research import record_research_item
from tests.test_paper_evidence import pilot, target
from tests.test_research_corpus import scientific_item


def answer(value, unit, evidence):
    return {"fields": {"value": {"value": value, "unit": unit}}, "evidence_ids": evidence}


def test_published_seed_from_clean_install_and_number_controls(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp, "_bench_root", lambda: tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = list(pool.map(lambda _: mcp.generate_benchmark_family(), range(2)))
    assert a == b == json.loads((seeds.PACKET.parent / "gm-aur-tasks.json").read_text(encoding="utf-8"))
    key = a["family_id"]
    public = mcp.get_benchmark_family(key, "compare-1")
    assert public["split_group"] and public["level_basis"] == "design_estimate"
    assert public["tasks"][0]["submission"]["fields"] == {"value": "1"}
    assert "verifier" not in public["tasks"][0]
    f = mcp.get_benchmark_family(key, "compare-1", "organizer")["tasks"][0]["verifier"]
    assert f["fields"]["value"] == {"value": 5., "unit": "1"}
    assert len(f["controls"]) == 4 and all(f["controls"].values())
    for value, unit, ids, correct in [(5, "1", ["quiet","burst"], True), (0.2, "1", ["quiet","burst"], False),
            (5, "mas", ["quiet","burst"], False), (5, "1", ["quiet"], False), (True, "1", ["quiet","burst"], False)]:
        assert mcp.verify_benchmark_answer(key, "compare-1", answer(value, unit, ids))["passed"] is correct
    assert mcp.verify_benchmark_answer(key, "read-2", answer(2.15, "10^-8 Msun/yr", ["burst"]))["passed"]
    pixels = {"fields": {"flux": {"value": .90951723, "unit": "10^-14 erg s^-1 cm^-2 Å^-1"},
                         "sigma": {"value": .01771177, "unit": "10^-14 erg s^-1 cm^-2 Å^-1"}},
              "evidence_ids": ["gm-aur-01"]}
    assert mcp.verify_benchmark_answer(key, "reduce-spectrum", pixels)["passed"]
    review = mcp.verify_benchmark_answer(key, "investigate", {"checkpoint": pixels})
    assert review["passed"] is None and review["checkpoint"]["passed"]
    assert len(review["criteria"]) == 4
    assert "error" in mcp.verify_benchmark_answer(key, "predict-nuv", {"trial_name": "../elsewhere"})
    assert "error" in mcp.get_benchmark_family("../outside")
    path = tmp_path / "benchmark_families" / (key + ".json")
    path.write_text("{}", encoding="utf-8")
    assert "checksum" in mcp.get_benchmark_family(key)["error"]


def test_new_catalog_revision_and_agent_authored_investigation(pilot, monkeypatch, tmp_path):
    store = pilot[0]
    monkeypatch.setattr("astro_pipeline.library.get_library", lambda **kwargs: store)
    monkeypatch.setattr(mcp, "_bench_root", lambda: tmp_path)
    item = scientific_item(pilot)
    corpus = store.register_corpus(tmp_path / "catalog", "catalog")
    for i, value in enumerate((4.2, 8.4)):
        run = store.start_run(corpus)
        store.index_members(run, [{"gaia_release":"dr3", "source_id":"111", "flux":value}])
        store.finish_run(run, "completed")
        item["evidence"].append({"id":f"m{i}", "kind":"catalog", "target":target(), "run_id":run,
                                 "member_ordinal":0, "fields":[{"column":"flux","unit":"Jy"}]})
    revision = record_research_item(store, item, "seed")["record"]["revision_id"]
    seed = mcp.prepare_benchmark_seed(revision)
    assert [m["id"] for m in seed["materials"]] == ["m0/flux", "m1/flux"]
    comp = {"first":"m0/flux","second":"m1/flux","operation":"ratio"}
    plan = dict(seeds.prepare_seed(None, seeds.PILOT)["investigation"],
                evidence_ids=["m0","m1"], numeric_checkpoint="compare-1",
                question="Which explanation fits two epochs?", hypotheses=["Intrinsic variability", "Variable extinction"])
    family = mcp.generate_benchmark_family(revision, [comp], plan)
    key = family["family_id"]
    assert family["split_group"] == seed["record_id"] and len(family["tasks"]) == 4
    assert mcp.verify_benchmark_answer(key, "compare-1", answer(2., "1", ["m1/flux", "m0/flux"]))["passed"]
    assert mcp.generate_benchmark_family(revision, [comp])["family_id"] != key
    assert "error" in mcp.generate_benchmark_family(revision, [comp], dict(plan, evidence_ids=["outside"]))
    assert "error" in mcp.generate_benchmark_family(revision, [comp | {"expected": 7}])
    assert "error" in mcp.generate_benchmark_family("missing-revision")
    seed["materials"][1]["target"] = "dr4:111"
    with pytest.raises(ValueError, match="same target"):
        seeds.compile_family(seed, [comp])
    for m in seed["materials"]:
        m.update(target="dr3:111", unit="mag")
    with pytest.raises(ValueError, match="linear units"):
        seeds.compile_family(seed, [comp])


def test_paper_cell_requires_identity_headers_and_exact_complete_measurement():
    seed = seeds.prepare_seed(None, seeds.PILOT)
    cell = lambda s, hdr=False: {"text":s,"header":hdr}
    rows = [[cell("Object", True), cell("F", True)], [cell("", True), cell("[Jy]", True)],
            [cell("GM Aur"), cell("2.1 ± 0.2")]]
    doc = {"blocks":[{"id":"table","cells":rows}]}
    evidence = {"id":"cell","paper":{"versioned_id":"fixedv1","document_sha256":"123"},
                "span":{"block_id":"table","field":"table_cell","row":2,"column":1,"start":0,
                        "end":9,"quote":"2.1 ± 0.2","source_url":"https://example.org/table"}}
    def read():
        return seeds._table_reading(doc, evidence, seed["targets"])
    assert read()["unit"] == "Jy"
    evidence["span"].update(quote="2.1", end=3)
    assert read() is None
    for text in ["<2.1", "1–2", "unavailable", "2.1 0.2"]:
        evidence["span"].update(quote=text, end=len(text))
        rows[2][1]["text"] = text
        assert read() is None
    evidence["span"].update(quote="2", end=1)
    rows[2] = [cell("other star"), cell("2")]
    assert read() is None
    rows[:] = [[cell("Object", True), cell("F [Jy]", True)], [cell("GM Aur"), cell("2")]]
    evidence["span"]["row"] = 1
    assert read()["quantity"] == "F" and read()["unit"] == "Jy"
