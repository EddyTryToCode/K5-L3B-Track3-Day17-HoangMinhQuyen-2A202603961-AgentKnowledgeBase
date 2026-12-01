"""Bonus — Global summaries: community reports + map-reduce "global search".

Local GraphRAG (kb/graph_rag.py) walks out from the entities a question names. A question that needs an
overview ("which of the measures ... and which one ...", "name five ...") has no single seed. Global search
(Edge et al., "From Local to Global", arXiv:2404.16130) instead summarises *communities* of the graph once
and answers by map-reduce over those summaries:

  1. communities  Louvain on the content part of the graph (pages, symbols, LLM entities; the structural
                  edges IN_SECTION / NEXT / MEMBER_OF are dropped), fixed seed so the partition is reproducible
  2. reports      one community report per community (strong model), grounded in the page notes of Part 4
                  and the evidence-checked triples of Part 5; every finding cites [slug]
  3. map          the fast model reads the reports in batches and returns scored key points for the question
  4. reduce       the shared flat_rag.generate() answers from the best points (same ANSWER_SYSTEM and model
                  as every other system, so the comparison stays fair)

    python -m kb.global_summaries --build             # Louvain + community reports (~20 strong calls, cached)
    python -m kb.global_summaries --ask "Name at least five languages that the WebGL renderer does not support."
    python -m kb.global_summaries --eval              # the aggregation questions, judged like kb.benchmark

Outputs: out/community_reports.json, out/global_results.jsonl, out/global_eval.md; the indexing cost goes
into out/index_costs.json under "global".
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from functools import lru_cache

import networkx as nx

from . import config, llm
from .crawl import load_pages
from .flat_rag import generate
from .graph_build import load

REPORTS_FILE = config.OUT / "community_reports.json"
RESULTS_FILE = config.OUT / "global_results.jsonl"
EVAL_MD = config.OUT / "global_eval.md"

STRUCTURAL = {"IN_SECTION", "NEXT", "MEMBER_OF", "SIMILAR_TO"}   # connect everything, say nothing
LAYER_WEIGHT = {"llm": 2.0}                                      # semantic edges count double
RESOLUTION = 1.0
SEED = 42
MIN_PAGES, MIN_TRIPLES = 2, 5        # smaller communities get no report
MAX_FACTS_PER_PAGE = 10
MAX_TRIPLES = 40
BATCH = 5                            # reports per map call
MAX_POINTS = 20                      # points kept for the reduce step

REPORT_SYSTEM = """You write a community report for one cluster of a knowledge graph built from the Graph Nexus
JavaScript SDK documentation. Use ONLY the facts and relations provided. Structure:
# <short title naming the main features / APIs of the cluster>
<2-3 sentence summary of what the cluster covers>
## Findings
- <one self-contained claim per bullet; keep exact API names, option names, defaults, version numbers and
  COMPLETE lists (never shorten a list); end every bullet with its source slug(s) in square brackets>
## Conflicts
- "CONFLICT: <claim A> [slug-a] vs <claim B> [slug-b]" when sources disagree, else "None found."
Cover every page listed at least once."""

MAP_SYSTEM = """You help answer a question from community reports about the Graph Nexus JavaScript SDK.
Read the reports and extract the points that help answer the question.
Reply with one JSON object and nothing else:
{"points": [{"text": "<one claim, keeping the source slug(s) in square brackets as in the report>",
             "score": <0-100, how much the point helps answer the question>}]}
Use ONLY the reports. Keep complete lists and exact names. At most 8 points.
Cite pages, not reports: copy the page slugs that end the report bullets, e.g. [graph-nexus-features-pdf-export].
Return {"points": []} if nothing in the reports is relevant."""


# --------------------------------------------------------------------------- 1. communities
def content_graph(g: nx.MultiDiGraph) -> nx.Graph:
    """Undirected weighted projection without structural edges (and without self loops)."""
    h = nx.Graph()
    for u, v, d in g.edges(data=True):
        if d.get("relation") in STRUCTURAL or u == v:
            continue
        w = LAYER_WEIGHT.get(d.get("layer"), 1.0)
        if h.has_edge(u, v):
            h[u][v]["weight"] += w
        else:
            h.add_edge(u, v, weight=w)
    return h


def communities(g: nx.MultiDiGraph) -> list[set[str]]:
    h = content_graph(g)
    found = nx.community.louvain_communities(h, weight="weight", resolution=RESOLUTION, seed=SEED)
    return sorted(found, key=lambda c: (-len(c), min(c)))


# --------------------------------------------------------------------------- 2. reports
def _payload(g, members: set[str], notes: dict, titles: dict, llm_edges: list) -> tuple[list[str], list[tuple], str]:
    pages = sorted(n[5:] for n in members if n.startswith("page:"))
    inside = [(u, v, d) for u, v, d in llm_edges if u in members and v in members]
    touching = [(u, v, d) for u, v, d in llm_edges if (u in members) != (v in members)]
    triples = (inside + touching)[:MAX_TRIPLES]
    degree = Counter()
    for u, v, _ in inside:
        degree[u] += 1
        degree[v] += 1
    key_entities = [g.nodes[n].get("label", n) for n, _ in degree.most_common(15)]
    lines = [f"Pages ({len(pages)}) and their notes:"]
    for slug in pages:
        n = notes.get(slug, {})
        lines.append(f"[{slug}] {titles.get(slug, slug)} — {n.get('summary', '')}")
        lines += [f"  - {f}" for f in n.get("facts", [])[:MAX_FACTS_PER_PAGE]]
    lines += ["", f"Key entities: {', '.join(key_entities) or '(none)'}", "", "Relations extracted from the pages:"]
    lines += [f"{g.nodes[u].get('label', u)} -[{d['relation']}]-> {g.nodes[v].get('label', v)} "
              f"[{d.get('source')}] \"{d.get('evidence', '')}\"" for u, v, d in triples] or ["(none)"]
    return pages, triples, "\n".join(lines)


def _report(job: dict) -> str:
    n_findings = max(8, min(30, len(job["pages"]) + 6))
    prompt = (f"Community {job['id']}: {len(job['pages'])} pages, {job['size']} graph nodes.\n"
              f"Write about {n_findings} findings.\n\n{job['payload']}")
    return llm.chat(prompt, system=REPORT_SYSTEM, tier="strong", max_tokens=2500).strip()


def build() -> dict:
    g = load()
    comms = communities(g)
    notes_path = config.OUT / "page_notes.json"
    notes = json.loads(notes_path.read_text()) if notes_path.exists() else {}
    titles = {p["slug"]: p["title"] for p in load_pages()}
    llm_edges = [(u, v, d) for u, v, d in g.edges(data=True) if d.get("layer") == "llm"]
    jobs, skipped = [], []
    for i, members in enumerate(comms):
        pages, triples, payload = _payload(g, members, notes, titles, llm_edges)
        if len(pages) < MIN_PAGES and len(triples) < MIN_TRIPLES:
            skipped.append(len(members))
            continue
        jobs.append({"id": f"c{i:02d}", "size": len(members), "pages": pages, "triples": len(triples), "payload": payload})
    print(f"  {len(comms)} Louvain communities (resolution={RESOLUTION}, seed={SEED}); "
          f"{len(jobs)} get a report, {len(skipped)} too small {skipped}")
    llm.reset_usage()
    reports = []
    for job, text in zip(jobs, llm.imap(_report, jobs)):          # saved after every report
        reports.append({k: job[k] for k in ("id", "size", "pages", "triples")} | {"report": text})
        REPORTS_FILE.write_text(json.dumps({"resolution": RESOLUTION, "seed": SEED, "reports": reports},
                                           indent=1, ensure_ascii=False))
        print(f"  [{len(reports)}/{len(jobs)}] {job['id']}: {len(job['pages'])} pages, {job['size']} nodes")
    u = llm.reset_usage()
    covered = {s for r in reports for s in r["pages"]}
    stats = {"communities": len(comms), "reports": len(reports), "pages_covered": len(covered),
             "calls": u.calls, "input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
             "llm_seconds": round(u.seconds, 1), "cost_usd": round(u.cost_usd(), 4)}
    from .compile_wiki import _save_index_cost
    _save_index_cost("global", stats)
    reports_cached.cache_clear()
    return stats


# --------------------------------------------------------------------------- 3-4. map-reduce
@lru_cache(maxsize=1)
def reports_cached() -> tuple:
    if not REPORTS_FILE.exists():
        raise SystemExit("out/community_reports.json missing: run 'python -m kb.global_summaries --build' first")
    return tuple(json.loads(REPORTS_FILE.read_text())["reports"])


@lru_cache(maxsize=1)
def _known_slugs() -> frozenset:
    return frozenset(p["slug"] for p in load_pages())


def _map(question: str, batch: list[dict]) -> list[dict]:
    text = "\n\n---\n\n".join(r["report"] for r in batch)        # no report ids: points must cite page slugs
    reply = llm.chat(f"Question: {question}\n\nCommunity reports:\n\n{text}\n\nReply with the JSON object only.",
                     system=MAP_SYSTEM, tier="fast", max_tokens=800)
    raw = llm.parse_json(reply, default={})
    points = raw.get("points") if isinstance(raw, dict) else None
    out = []
    for p in points or []:
        if not isinstance(p, dict) or not str(p.get("text") or "").strip():
            continue
        try:
            score = float(p.get("score", 0))
        except (TypeError, ValueError):
            score = 0.0
        if score > 0:
            out.append({"text": str(p["text"]).strip(), "score": score})
    return out


def _cited(text: str) -> list[str]:
    slugs = []
    for inside in re.findall(r"\[([^\]]+)\]", text):
        slugs += [s for s in re.split(r"[,;\s]+", inside) if s in _known_slugs()]
    return list(dict.fromkeys(slugs))


def answer(question: str) -> dict:
    reports = list(reports_cached())
    batches = [reports[i:i + BATCH] for i in range(0, len(reports), BATCH)]
    points = [p for pts in llm.pmap(lambda b: _map(question, b), batches) for p in pts]
    points.sort(key=lambda p: -p["score"])
    kept = points[:MAX_POINTS]
    context = "\n".join(f"- {p['text']} (helpfulness {p['score']:.0f}/100)" for p in kept)
    return {"answer": generate(question, context), "pages": _cited(context), "steps": len(batches),
            "points": len(points), "context_tokens": llm.approx_tokens(context)}


# --------------------------------------------------------------------------- evaluation
def evaluate(types: tuple[str, ...] = ("aggregation",), ids: list[str] | None = None) -> str:
    from .benchmark import RESULTS, load_questions, run_one
    qs = [q for q in load_questions() if (q["id"] in ids if ids else q["type"] in types)]
    rows = []
    with RESULTS_FILE.open("a") as f:                                  # saved row by row
        for q in qs:
            row = run_one("global", answer, q)
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            rows.append(row)
            print(f"  global {q['id']} score={row['score']} recall={row['recall']} calls={row['calls']}"
                  + (f"  ERROR {row['error']}" if row["error"] else ""))
    bench = {}
    if RESULTS.exists():
        for line in RESULTS.read_text().splitlines():
            r = json.loads(line)
            bench[(r["system"], r["id"])] = r
    systems = ["flat", "agentic", "wiki", "graph", "hybrid"]
    lines = ["# Global summaries vs the benchmark systems", "",
             f"Questions: {', '.join(q['id'] for q in qs)} · score / gold-page recall / LLM calls / cost per question", "",
             "| question | " + " | ".join(systems + ["global"]) + " |", "|---|" + "---|" * (len(systems) + 1)]
    for q, row in zip(qs, rows):
        cells = []
        for s in systems:
            b = bench.get((s, q["id"]))
            cells.append(f"{b['score']} / {b['recall']} / {b['calls']} / {b['cost_usd']}" if b else "–")
        cells.append(f"{row['score']} / {row['recall']} / {row['calls']} / {row['cost_usd']}")
        lines.append(f"| {q['id']} | " + " | ".join(cells) + " |")
    lines += ["", "## Global answers", ""]
    for q, row in zip(qs, rows):
        lines += [f"### {q['id']} — {q['question']}", "", f"judge: {row['score']} — {row['reason']}", "", row["answer"], ""]
    text = "\n".join(lines) + "\n"
    EVAL_MD.write_text(text, encoding="utf-8")
    return text


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="store_true", help="Louvain + community reports")
    ap.add_argument("--ask", help="answer one question with global search")
    ap.add_argument("--eval", action="store_true", help="judge global search on the aggregation questions")
    ap.add_argument("--ids", help="comma-separated question ids for --eval instead of the aggregation type")
    args = ap.parse_args()
    if args.build:
        print(json.dumps(build(), indent=2))
    if args.ask:
        out = answer(args.ask)
        print(out["answer"], "\n\npages:", ", ".join(out["pages"]), f"\n({out['points']} points from {out['steps']} map calls)")
    if args.eval:
        print(evaluate(ids=args.ids.split(",") if args.ids else None))
