"""Compile source-led research revisions into reproducible public development task families."""
from __future__ import annotations

from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import re
from statistics import mean
from typing import Literal

from pydantic import Field, model_validator

from astro_pipeline.library.evidence import _load_document
from astro_pipeline.library.files import atomic_json
from astro_pipeline.library.identity import canonical_json
from astro_pipeline.library.research import query_research_items
from astro_pipeline.models.evidence import Contract, Name, Text


PILOT = "gm-aur-odysseus"
EXAMPLE = Path(__file__).with_name("benchmark_examples") / (PILOT + ".json")
PACKET = Path(__file__).with_name("viz") / "assets" / "stellar-development.json"
DEV_HASH = "69ecc031e5e8f19214374e8e37430207a8c5467c4a74cba5fdf472e9ca8645fe"
DEV_KEY_HASH = "9da370561111fd63df45d513fe58ded9913fa19486667dac2c102fe2a552acc8"
MAGNITUDE = r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
# Accept a complete central value, optionally followed by an explicit reported error.
CELL = re.compile(rf"([+-]?{MAGNITUDE})(?:\s*±\s*{MAGNITUDE}|\s*\$\{{\}}\^\{{\+{MAGNITUDE}\}}_\{{-{MAGNITUDE}\}}\$)?")
RATIO_UNITS = {"10^-8 Msun/yr", "Msun/yr", "mas", "pc", "kpc", "K", "Jy", "mJy", "uJy", "kg", "s", "d", "yr"}
REL_TOL = 5e-5


class SeedComparison(Contract):
    first: Name = Field(description="Material ID for the reference value.")
    second: Name = Field(description="Material ID for the value compared to the reference.")
    operation: Literal["ratio", "difference"]


class InvestigationPlan(Contract):
    """Agent-authored proposed investigation. Fixed evidence and deliverables, open scientific verdict."""
    question: Text
    hypotheses: list[Text] = Field(min_length=2, max_length=2)
    evidence_ids: list[Name] = Field(min_length=1, max_length=30)
    prepare_observations: Text
    derive_predictions: Text
    test_predictions: Text
    design_followup: Text
    numeric_checkpoint: Name | None = Field(default=None, description="An existing numeric task_id in this family, if applicable.")

    @model_validator(mode="after")
    def distinct_hypotheses(self):
        if self.hypotheses[0].casefold() == self.hypotheses[1].casefold():
            raise ValueError("Propose two distinct explanations")
        return self


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _digest(value: dict) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def _central(cell: str) -> float | None:
    match = CELL.fullmatch(cell.strip())
    if match:
        result = float(match[1])
        if math.isfinite(result):
            return result
    return None


def _table_reading(document, evidence, targets):
    span = evidence["span"]
    if span["field"] != "table_cell":
        return None
    block = next(b for b in document["blocks"] if b["id"] == span["block_id"])
    rows = block.get("cells", [])
    row_index, column = span["row"], span["column"]
    if row_index < 1 or any(len(r) <= column for r in rows[:2]):
        return None
    row = rows[row_index]
    if any(c.get("rowspan", 1) != 1 or c.get("colspan", 1) != 1
           for r in (rows[0], rows[1], row) for c in r):
        return None
    hdr, dim = rows[0][column], rows[1][column]
    if not hdr["header"] or row[column]["header"] or not hdr["text"]:
        return None
    if dim["header"] and dim["text"].strip():
        quantity, unit_header = hdr["text"], dim["text"]
    else:
        combined = re.fullmatch(r"(.+?)\s*(?:\[([^\[\]]+)\]|\(([^()]+)\))", hdr["text"])
        if not combined:
            return None
        quantity, unit_header = combined[1].strip(), combined[2] or combined[3]
    cell = row[column]["text"]
    if span["quote"] != cell or span["start"] != 0 or span["end"] != len(cell) or _central(cell) is None:
        return None
    labels = {c["text"].strip().casefold() for h, c in zip(rows[0], row)
              if h["text"].casefold() in {"object", "source", "target", "name", "star", "designation"}}
    matches = [t for t in targets if any(s.casefold() in labels for s in
               [t["name"], *(a["name"] for a in t.get("aliases", []))])]
    if len(matches) != 1:
        return None
    target = matches[0]
    unit = unit_header.strip().strip("[]").strip()
    if not unit:
        return None
    if unit == "10^{-8} M_{⊙} yr^{-1}":
        unit = "10^-8 Msun/yr"
    if quantity == r"$\dot{M}$":
        quantity = "质量吸积率"
    paper = evidence["paper"]
    date_unit = next((c["text"].strip("[] ") for h, c in zip(rows[0], rows[1])
                      if h["text"] == "Date" and c["header"]), "")
    return {"id": evidence["id"], "target": f"{target['release']}:{target['source_id']}",
            "quantity": quantity, "unit": unit, "cell": cell,
            "where": f"{paper['versioned_id']} · {block['id']} · row {row_index}, column {column} (0-based)",
            "pin": {"versioned_id": paper["versioned_id"], "document_sha256": paper["document_sha256"],
                    "block": block["id"], "row": row_index, "column": column, "header": hdr["text"],
                    "unit_header": unit_header, "date_unit": date_unit, "url": span["source_url"]},
            "row_labels": {h["text"]: c["text"] for h, c in zip(rows[0], row)
                           if h["text"].casefold() in {"object", "visit", "date", "epoch", "mjd", "source", "name"}}}


def _revision_seed(store, revision_id):
    entries = query_research_items(store, revision_id=revision_id, limit=1)["items"]
    if not entries:
        raise ValueError("Unknown research revision. Use query_research_items or prepare_research_workspace first.")
    record = entries[0]
    item = record["item"]
    materials, citations, documents = [], [], {}
    for e in record["evidence"]:
        if e["kind"] == "paper":
            paper, span = e["paper"], e["span"]
            citations.append({"id": e["id"], "paper": paper["versioned_id"], "block": span["block_id"],
                              "document_sha256": paper["document_sha256"], "url": span["source_url"]})
            if span["field"] != "table_cell":
                continue
            vid = paper["paper_version_id"]
            if vid not in documents:
                loaded = _load_document(store, vid)
                if loaded is None or not any(a["kind"] == "json" and a["sha256"] == paper["document_sha256"]
                                             for a in loaded[0]["artifacts"]):
                    raise ValueError("Pinned table document is unavailable or its checksum changed")
                documents[vid] = loaded[1]
            reading = _table_reading(documents[vid], e, item["targets"])
            if reading:
                materials.append(reading)
        else:
            citations.append({"id": e["id"], "run_id": e["run_id"], "member_ordinal": e["member_ordinal"],
                              "row_sha256": e["row_sha256"]})
            for field in e["fields"]:
                value = field["value"]
                if (type(value) not in (float, int) or not math.isfinite(value)
                        or type(value) is int and abs(value) > 2**53):
                    continue
                material_id = f"{e['id']}/{field['column']}"
                materials.append({"id": material_id, "target": f"{e['release']}:{e['source_id']}",
                    "quantity": field["column"], "unit": field["unit"], "cell": str(value),
                    "where": f"{e['run_id']} · row {e['member_ordinal']} · {field['column']}",
                    "pin": {"run_id": e["run_id"], "member_ordinal": e["member_ordinal"],
                            "row_sha256": e["row_sha256"], "column": field["column"]}})
    if len({m["id"] for m in materials}) != len(materials):
        raise ValueError("Material IDs collide; use distinct evidence IDs in the research revision")
    return {"seed_id": revision_id, "revision_id": revision_id, "record_id": record["record_id"], "title": item["title"],
            "question": item["question"], "targets": [{"release": t["release"], "source_id": t["source_id"],
            "name": t["name"]} for t in item["targets"]], "materials": materials, "citations": citations,
            "comparisons": [], "related_revision_ids": item["related_revision_ids"]}


def prepare_seed(store, seed_id: str) -> dict:
    if seed_id == PILOT:
        return _read(EXAMPLE)
    return _revision_seed(store, seed_id)


def _task(task_id, title, prompt, difficulty, horizon, steps, materials, verifier):
    return {"task_id": task_id, "title": title, "prompt": prompt, "difficulty": difficulty,
            "horizon": horizon, "steps": steps, "material_ids": materials, "verifier": verifier}


def _numeric(fields, evidence_ids):
    verifier = {"kind": "numeric", "fields": fields, "evidence_ids": evidence_ids, "relative_tolerance": REL_TOL}
    correct = {"fields": fields, "evidence_ids": evidence_ids}
    first = next(iter(fields))
    current = fields[first]
    wrong = dict(current, value=-current["value"] if current["value"] else 1)
    bad_unit = dict(current, unit=current["unit"] + " (wrong)")
    probes = {"reference_accepted": _check_numeric(verifier, correct)["passed"],
              "missing_evidence_rejected": not _check_numeric(verifier, correct | {"evidence_ids": []})["passed"]}
    for name, replacement in (("wrong_value_rejected", wrong), ("wrong_unit_rejected", bad_unit)):
        attempt = correct | {"fields": fields | {first: replacement}}
        probes[name] = not _check_numeric(verifier, attempt)["passed"]
    if not all(probes.values()):
        raise ValueError("Numeric verifier failed its control submissions")
    return verifier | {"controls": probes}


def _field(value, unit):
    if not math.isfinite(value):
        raise ValueError("Reference calculation produced a non-finite value")
    return {"value": value, "unit": unit}


def _comparison(spec, lookup, index):
    spec = SeedComparison.model_validate(spec)
    if spec.first == spec.second or not {spec.first, spec.second} <= lookup.keys():
        raise ValueError("A comparison requires two distinct selected material IDs")
    a, b = lookup[spec.first], lookup[spec.second]
    if any(a[k] != b[k] for k in ("quantity", "unit", "target")) or a["pin"] == b["pin"]:
        raise ValueError("Compare distinct evidence for the same target, quantity and unit")
    first, second = (Decimal(CELL.fullmatch(m["cell"].strip())[1]) for m in (a, b))
    if spec.operation == "ratio":
        if a["unit"] not in RATIO_UNITS or first <= 0 or second < 0:
            raise ValueError("Ratio requires supported linear units and positive reference")
        result, unit, operation = second / first, "1", "后者除以前者的倍数"
    else:
        result, unit, operation = second - first, a["unit"], "后者减前者的差"
    ids = [a["id"], b["id"]]
    return _task(f"compare-{index}", f"比较两个位置报告的{a['quantity']}", f"依次定位 {a['where']} 和 {b['where']}，"
                 f"用报告的中心值计算{operation}，提交 value 和两条材料编号。", "simple", "short",
                 ["核对对象、量、单位和两个位置", "读取两个中心值并计算"], ids,
                 _numeric({"value": _field(float(result), unit)}, ids))


def _pilot_tasks():
    p = _read(PACKET)
    if _digest(p) != DEV_HASH or p["task_id"] != "ullyses-gm-aur-dev":
        raise ValueError("Public development observations do not match the pinned edition")
    visit = next(r for r in p["history"] if r["id"] == "gm-aur-01")
    exposures = visit["spectra"]
    value = mean(mean(e["flux"]) for e in exposures)
    sigma = math.sqrt(sum(sum(x*x for x in e["sigma"]) / len(e["sigma"])**2 for e in exposures)) / len(exposures)
    if (round(value, 8), round(sigma, 8)) != (visit["y"], visit["y_sigma"]):
        raise ValueError("Independent reduction disagrees with the archived visit")
    spectrum = _task("reduce-spectrum", "从光谱像素复算一次近紫外测量",
        "对 gm-aur-01 的 2900–2950 Å 有效像素逐曝光取均值，各曝光等权。按独立像素传播形式误差。提交 flux 和 sigma。",
        "medium", "short", ["识别有效波段和各次曝光", "逐曝光归算", "合并通量与误差"],
        [visit["id"]], _numeric({"flux": _field(value, p["unit"]), "sigma": _field(sigma, p["unit"])}, [visit["id"]]))
    # This release contains only the input pixels for this task. The published summary is a cross-check.
    spectrum["inputs"] = {"id": visit["id"], "unit": p["unit"], "spectra": exposures}
    prediction = _task("predict-nuv", "根据光学测光预测近紫外",
        "给定四颗星的历史与 GM Aur 后季的 V 测光，登记八个历元的中位数和 80% 区间，选 u′ 或 i′ 补测一次后更新。",
        "medium", "short", ["用历史检验预测规则", "登记区间与两种解释，选择补测", "据新观测更新预测"],
        [p["task_id"]], {"kind": "heldout_observations", "packet_sha256": DEV_HASH,
        "key_sha256": DEV_KEY_HASH, "metrics": ["mae", "coverage80", "interval_score80"],
        "baselines": ["historical_median", "optical_linear"]})
    prediction["protocol"] = {"participant": "benchmarks.stellar_variability.server",
        "packet_sha256": DEV_HASH, "task_id": p["task_id"],
        "packet_url": "https://cetizhao.github.io/Astro-Corpus/assets/stellar-development.json",
        "guide": "https://github.com/cetizhao/Astro-Corpus/tree/main/benchmarks/stellar_variability"}
    return [spectrum, prediction]


def compile_family(seed, comparisons=None, investigation=None):
    if not seed["citations"]:
        raise ValueError("Select a revision with direct evidence; inspect related_revision_ids for inputs")
    materials = {m["id"]: m for m in seed["materials"]}
    tasks = []
    for i, m in enumerate(materials.values(), 1):
        epoch = m.get("row_labels", {}).get("Date", "")
        title = f"读取{m['quantity']}的中心值"
        if epoch:
            title += f"（{m['pin']['date_unit']} {epoch}）"
        tasks.append(_task(f"read-{i}", title,
            f"在 {m['where']} 定位 {m['target']} 的 {m['quantity']}。以 {m['unit']} 提交 value 和材料编号。",
            "simple", "short", ["找到对应行、核对表头和单位", "读取中心值"], [m["id"]],
            _numeric({"value": _field(_central(m["cell"]), m["unit"])}, [m["id"]])))
    specs = seed["comparisons"] if comparisons is None else comparisons
    if len(specs) > 50:
        raise ValueError("Select at most 50 comparisons per family")
    tasks.extend(_comparison(spec, materials, n) for n, spec in enumerate(specs, 1))
    if seed["seed_id"] == PILOT:
        tasks.extend(_pilot_tasks())
    plan = investigation or seed.get("investigation")
    if plan:
        plan = InvestigationPlan.model_validate(plan)
        known = {e["id"] for e in seed["citations"]} | set(materials)
        if seed["seed_id"] == PILOT:
            known.add("ullyses-gm-aur-dev")
        if not set(plan.evidence_ids) <= known:
            raise ValueError("An investigation cites material outside the seed")
        steps = [plan.prepare_observations, plan.derive_predictions, plan.test_predictions, plan.design_followup]
        verifier = {"kind": "rubric_only", "criteria": steps, "scientific_verdict": "unadjudicated"}
        if plan.numeric_checkpoint:
            match = next((t for t in tasks if t["task_id"] == plan.numeric_checkpoint), None)
            if not match or match["verifier"]["kind"] != "numeric":
                raise ValueError("Choose an existing numeric task as the checkpoint")
            verifier["checkpoint"] = {"task_id": match["task_id"], "verifier": match["verifier"]}
        task = _task("investigate", "检验两种物理解释并设计判别观测", plan.question,
                     "advanced", "long", steps, plan.evidence_ids, verifier)
        task["hypotheses"] = plan.hypotheses
        task["numeric_checkpoint"] = plan.numeric_checkpoint
        tasks.append(task)
    if not tasks:
        raise ValueError("No supported numerical evidence. Supply an evidence-backed investigation plan or add complete table cells/catalog fields in a new revision.")
    return {"schema_version": "research-benchmark-family-1", "split": "public_development", "split_group": seed["record_id"],
        "level_basis": "design_estimate", "seed": seed, "tasks": tasks}


def save_family(root: Path, family: dict) -> str:
    key = _digest(family)
    path = root / (key + ".json")
    if path.exists():
        load_family(root, key)
        return key
    atomic_json(path, family)  # Concurrent identical compiles publish identical bytes.
    return key


def load_family(root: Path, key: str) -> dict:
    if not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("Expected an exact family SHA-256")
    family = _read(root / (key + ".json"))
    if _digest(family) != key:
        raise ValueError("Family checksum mismatch")
    return family


def task_view(task, organizer=False):
    data = {k: v for k, v in task.items() if k != "verifier"}
    verifier = task["verifier"]
    data["verification"] = verifier["kind"]
    if organizer:
        data["verifier"] = verifier
    elif verifier["kind"] == "numeric":
        data["submission"] = {"fields": {k: v["unit"] for k, v in verifier["fields"].items()},
                              "evidence_ids": "cite all materials used", "relative_tolerance": REL_TOL}
    return data


def find_task(family, task_id):
    for task in family["tasks"]:
        if task["task_id"] == task_id:
            return task
    raise ValueError("Unknown task in this family")


def family_index(family):
    return {"seed_id": family["seed"]["seed_id"], "level_basis": family["level_basis"], "split": family["split"],
            "split_group": family["split_group"],
            "tasks": [{k: t[k] for k in ("task_id", "title", "difficulty", "horizon")}
                      | {"verification": t["verifier"]["kind"]} for t in family["tasks"]]}


def verify_answer(task, answer, stellar_root: Path):
    if not isinstance(answer, dict):
        raise ValueError("Submit an answer object")
    v = task["verifier"]
    if v["kind"] == "rubric_only":
        result = {"status": "requires_scientific_judgment", "passed": None, "criteria": v["criteria"]}
        if "checkpoint" in v and "checkpoint" in answer:
            result["checkpoint"] = verify_answer(v["checkpoint"], answer["checkpoint"], stellar_root)
        return result
    if v["kind"] == "heldout_observations":
        from benchmarks.stellar_variability.files import read
        from benchmarks.stellar_variability.score import grade
        from benchmarks.stellar_variability.trial import Trial
        name = answer.get("trial_name")
        if not isinstance(name, str) or not re.fullmatch("[a-zA-Z0-9_-]{1,100}", name):
            raise ValueError("Pass the basename of a completed public development trial, without .sqlite3")
        trial = Trial(stellar_root / "trials" / (name + ".sqlite3"))
        if _digest(trial.packet()) != v["packet_sha256"]:
            raise ValueError("Trial does not belong to this public development packet")
        key = read(stellar_root / "editions" / "dev" / "grader" / "key.json")
        if _digest(key) != v["key_sha256"]:
            raise ValueError("Development scoring key checksum mismatch")
        scores = grade(trial, key)
        return {"status": "scored_against_observations", "passed": None, "visits": scores["visits"],
                "unit": scores["unit"], "results": {k: r["summary"] for k, r in scores["results"].items()}}
    return _check_numeric(v, answer)


def _check_numeric(v, answer):
    fields, evidence = answer.get("fields"), answer.get("evidence_ids")
    if not isinstance(fields, dict) or set(fields) != set(v["fields"]):
        raise ValueError("Provide exactly the named fields, each as {value, unit}")
    cited = isinstance(evidence, list) and all(isinstance(i, str) for i in evidence) and set(evidence) == set(v["evidence_ids"])
    checks = {}
    for k, expected in v["fields"].items():
        f = fields[k]
        if not isinstance(f, dict) or set(f) != {"value", "unit"}:
            raise ValueError("Each field requires value and unit")
        value = f["value"]
        checks[k] = (type(value) in (float, int) and math.isfinite(value) and f["unit"] == expected["unit"]
                     and math.isclose(value, expected["value"], rel_tol=v["relative_tolerance"], abs_tol=0))
    return {"status": "checked", "passed": cited and all(checks.values()), "fields": checks, "evidence": cited}
