"""Synthetic benchmark: per-rule precision / recall / F1 on generated packs with ground-truth labels.

ALL NUMBERS ARE ON SYNTHETIC DATA. They measure whether the engine finds the anomalies the generator injected;
they are not real-world performance.

Protocol: thresholds may only be tuned on the TRAIN seed (1). Results are reported on HELD-OUT seeds (101-110),
for the clean, moderate and heavy profiles. A finding is a true positive iff (rule_id, location) matches one of a
label's accepted (rule_id, location) pairs; a label is detected iff any finding matches it.

Ablations: rate benchmarking 'and' (default) vs 'or'; rule-only extraction vs +LLM extraction (a recorded/mock LLM
client is used offline so the ablation is reproducible; a hallucinating mock measures the grounding gate).
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

from app.engine.pipeline import run_audit  # noqa: E402
from synth.generate import generate  # noqa: E402

TRAIN = [1]
HELD_OUT = list(range(101, 111))
PROFILES = ["clean", "moderate", "heavy"]


class EchoLLM:
    """Offline stand-in for an LLM that quotes the page faithfully (re-emits the rule-extractor's matches)."""
    model = "mock-faithful"

    def complete(self, system: str, user: str) -> str:
        from app.engine.extract.rule_extractor import candidates_from_page
        text = user.split("<<<\n", 1)[1].rsplit("\n>>>", 1)[0]
        return json.dumps([{"attribute": c["attribute"], "raw_number": c["raw_number"], "unit": c["unit"], "quote": c["quote"]}
                           for c in candidates_from_page("x", 1, text, "SYNTHETIC")])


class HallucinatingLLM:
    """Invents facts and quotes that are not on the page; every one must be quarantined."""
    model = "mock-hallucinating"

    def complete(self, system: str, user: str) -> str:
        return json.dumps([{"attribute": "length", "raw_number": "999.9", "unit": "km", "quote": "total length of 999.9 km"},
                           {"attribute": "design_speed", "raw_number": "40", "unit": "km/h", "quote": "Design speed: 40 km/h"},
                           {"attribute": "total_project_cost", "raw_number": "1", "unit": "Crore", "quote": "Total Project Cost: Rs 1 Crore"}])


def score(findings: list[dict], labels: list[dict]) -> dict:
    keys = {}
    for a in labels:
        for m in a["matches"]:
            keys[(m["rule_id"], m["location"])] = a
    per_rule: dict[str, dict] = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
    detected = set()
    fps = []
    for f in findings:
        k = (f["rule_id"], f["location"])
        if k in keys:
            per_rule[f["rule_id"]]["tp"] += 1
            detected.add(keys[k]["id"])
        else:
            per_rule[f["rule_id"]]["fp"] += 1
            fps.append(f"{f['rule_id']}@{f['location']}: {f['title'][:70]}")
    misses = []
    for a in labels:
        if a["id"] not in detected:
            per_rule[a["matches"][0]["rule_id"]]["fn"] += 1
            misses.append(f"{a['type']}@{a['matches'][0]['location']}: {a['note']}")
    return {"per_rule": dict(per_rule), "detected": len(detected), "labels": len(labels), "fp_list": fps, "misses": misses}


def prf(tp: int, fp: int, fn: int) -> tuple[float | None, float | None, float | None]:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = 2 * p * r / (p + r) if p and r else (0.0 if p == 0 or r == 0 else None)
    return p, r, f


def run(seeds: list[int], work: Path, overrides=None, llm=None) -> dict:
    agg: dict[str, dict] = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
    tot = {"tp": 0, "fp": 0, "fn": 0}
    ari = defaultdict(list)
    clean_fp = []
    runtime = []
    grounding = []
    details = []
    for seed in seeds:
        for prof in PROFILES:
            d = work / f"s{seed}_{prof}"
            if not (d / "labels.json").exists():
                generate(d, seed, prof)
            labels = json.loads((d / "labels.json").read_text(encoding="utf-8"))["anomalies"]
            t = time.perf_counter()
            res = run_audit(d, overrides=overrides, use_llm=llm is not None, llm_client=llm, cache_dir=work / "llm_cache")
            runtime.append(time.perf_counter() - t)
            sc = score(res["findings"], labels)
            for rid, v in sc["per_rule"].items():
                for k in ("tp", "fp", "fn"):
                    agg[rid][k] += v[k]
                    tot[k] += v[k]
            ari[prof].append(res["ari"])
            if prof == "clean":
                clean_fp.append(len(res["findings"]))
            if res["grounding"]["acceptance_rate"] is not None:
                grounding.append(res["grounding"]["acceptance_rate"])
            details.append({"seed": seed, "profile": prof, "ari": res["ari"], "fp": sc["fp_list"], "misses": sc["misses"],
                            "grounding": res["grounding"]})
    rules = {}
    for rid, v in sorted(agg.items()):
        p, r, f = prf(v["tp"], v["fp"], v["fn"])
        rules[rid] = {**v, "precision": p, "recall": r, "f1": f}
    p, r, f = prf(tot["tp"], tot["fp"], tot["fn"])
    return {"seeds": seeds, "per_rule": rules, "overall": {**tot, "precision": p, "recall": r, "f1": f},
            "clean_fp_per_pack": clean_fp, "clean_fp_max": max(clean_fp) if clean_fp else None,
            "ari": {k: {"mean": round(statistics.mean(v), 2), "min": round(min(v), 2), "max": round(max(v), 2)} for k, v in ari.items()},
            "ari_ordering_holds": all(c < m < h for c, m, h in zip(ari["clean"], ari["moderate"], ari["heavy"])),
            "runtime_s": {"mean": round(statistics.mean(runtime), 3), "max": round(max(runtime), 3)},
            "grounding_acceptance_mean": round(statistics.mean(grounding), 4) if grounding else None, "details": details}


def fmt(x):
    return "—" if x is None else f"{x:.3f}"


def table(res: dict) -> str:
    lines = ["| Rule | TP | FP | FN | Precision | Recall | F1 |", "|---|---:|---:|---:|---:|---:|---:|"]
    for rid, v in res["per_rule"].items():
        lines.append(f"| {rid} | {v['tp']} | {v['fp']} | {v['fn']} | {fmt(v['precision'])} | {fmt(v['recall'])} | {fmt(v['f1'])} |")
    o = res["overall"]
    lines.append(f"| **Overall** | **{o['tp']}** | **{o['fp']}** | **{o['fn']}** | **{fmt(o['precision'])}** | **{fmt(o['recall'])}** | **{fmt(o['f1'])}** |")
    return "\n".join(lines)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="3 held-out seeds instead of 10")
    ap.add_argument("--out", type=Path, default=ROOT / "evaluation")
    args = ap.parse_args()
    held = HELD_OUT[:3] if args.quick else HELD_OUT
    with tempfile.TemporaryDirectory(prefix="rakshak-eval-") as tmp:
        work = Path(tmp)
        t0 = time.perf_counter()
        train = run(TRAIN, work)
        main_res = run(held, work)
        abl_or = run(held, work, overrides={"rate_combine": "or"})
        abl_llm = run(held, work, llm=EchoLLM())
        hall = run(held[:2], work / "hall", llm=HallucinatingLLM())
        elapsed = time.perf_counter() - t0
    hall_rejected = sum(d["grounding"]["rejected"] for d in hall["details"])
    hall_llm_accepted = sum(d["grounding"]["by_method"].get("llm", 0) for d in hall["details"])
    summary = {
        "notice": "SYNTHETIC BENCHMARK – generated packs with injected anomalies; not real-world performance.",
        "train_seeds": TRAIN, "held_out_seeds": held, "held_out": {k: v for k, v in main_res.items() if k != "details"},
        "train": {k: v for k, v in train.items() if k != "details"},
        "ablation_rate_or": {"overall": abl_or["overall"], "RATE-DEV": abl_or["per_rule"].get("RATE-DEV"), "clean_fp_max": abl_or["clean_fp_max"]},
        "ablation_llm_extraction": {"overall": abl_llm["overall"], "grounding_acceptance_mean": abl_llm["grounding_acceptance_mean"]},
        "hallucination_test": {"llm_facts_accepted": hall_llm_accepted, "rejected_candidates": hall_rejected},
        "failures": [d for d in main_res["details"] if d["fp"] or d["misses"]],
        "elapsed_s": round(elapsed, 1),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "RESULTS.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    o, tr = main_res["overall"], train["overall"]
    md = [
        "# Synthetic benchmark results", "",
        "> **SYNTHETIC DATA ONLY.** These numbers measure detection of anomalies injected by `synth/generate.py` into generated "
        "DPR packs. They are **not** real-world performance. Regenerate with `make eval` (or `python tasks.py eval`).", "",
        "> **Read with care:** the generator and the checks were written by the same team, so high scores mainly show that "
        "each check finds the pattern it was designed for, at the stated thresholds, without firing on clean packs. "
        "Real DPRs are messier; see LIMITATIONS.md and the hand-verified real-data log.", "",
        f"* Train seed (threshold tuning only): {TRAIN} — overall P {fmt(tr['precision'])} / R {fmt(tr['recall'])} / F1 {fmt(tr['f1'])}",
        f"* Held-out seeds (reported): {held[0]}–{held[-1]} × profiles {PROFILES} = {len(held) * 3} packs", "",
        "## Held-out results per rule", "", table(main_res), "",
        f"**Targets:** recall ≥ 0.90 → {'MET' if (o['recall'] or 0) >= 0.9 else 'NOT MET'} ({fmt(o['recall'])}); "
        f"precision ≥ 0.80 → {'MET' if (o['precision'] or 0) >= 0.8 else 'NOT MET'} ({fmt(o['precision'])}); "
        f"≤ 2 false positives on each clean pack → {'MET' if (main_res['clean_fp_max'] or 0) <= 2 else 'NOT MET'} (max {main_res['clean_fp_max']}).", "",
        "## Audit Risk Index by profile (held-out)", "", "| Profile | mean | min | max |", "|---|---:|---:|---:|",
        *[f"| {k} | {v['mean']} | {v['min']} | {v['max']} |" for k, v in main_res["ari"].items()], "",
        f"Ordering clean < moderate < heavy holds on every seed: **{main_res['ari_ordering_holds']}**", "",
        "## Runtime and grounding", "",
        f"* Mean audit runtime per pack: {main_res['runtime_s']['mean']} s (max {main_res['runtime_s']['max']} s)",
        f"* Grounding acceptance rate (rule extraction): {main_res['grounding_acceptance_mean']}",
        f"* Hallucinating mock LLM: {hall_llm_accepted} invented facts accepted, {hall_rejected} candidates quarantined", "",
        "## Ablations (held-out)", "", "| Variant | Precision | Recall | F1 | Max FP on clean |", "|---|---:|---:|---:|---:|",
        f"| Default (rate tests combined with AND, rule extraction) | {fmt(o['precision'])} | {fmt(o['recall'])} | {fmt(o['f1'])} | {main_res['clean_fp_max']} |",
        f"| Rate tests combined with OR | {fmt(abl_or['overall']['precision'])} | {fmt(abl_or['overall']['recall'])} | {fmt(abl_or['overall']['f1'])} | {abl_or['clean_fp_max']} |",
        f"| + LLM extraction (offline faithful mock) | {fmt(abl_llm['overall']['precision'])} | {fmt(abl_llm['overall']['recall'])} | {fmt(abl_llm['overall']['f1'])} | {abl_llm['clean_fp_max']} |", "",
        "The LLM ablation uses an offline mock that quotes the page faithfully, so it shows the pipeline is stable when LLM facts "
        "are added (grounded duplicates are merged); it does not measure a real model's extraction quality.", "",
        "## Remaining errors (held-out)", "",
    ]
    for d in summary["failures"]:
        for x in d["fp"]:
            md.append(f"* seed {d['seed']} {d['profile']}: FP {x}")
        for x in d["misses"]:
            md.append(f"* seed {d['seed']} {d['profile']}: MISS {x}")
    md += ["", f"_Generated in {summary['elapsed_s']} s._"]
    (args.out / "RESULTS.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md[:40]))


if __name__ == "__main__":
    main()
