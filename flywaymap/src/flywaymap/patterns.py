"""Frequent-pattern mining: species that share places and weeks, and common
sequences of stopover hotspots."""
from __future__ import annotations

from itertools import combinations

import pandas as pd


def species_cooccurrence(table: pd.DataFrame, min_support: int = 3) -> pd.DataFrame:
    """Association rules between species. A *transaction* is one (cell, week) and
    its items are the species present there. Pairs only (itemsets of size 2).

    Columns: a, b, support (transactions with both), confidence (a -> b), lift.
    """
    tx = table.groupby(["i", "j", "week"])["species"].apply(lambda s: sorted(set(s)))
    n = len(tx)
    single: dict[str, int] = {}
    pair: dict[tuple, int] = {}
    for items in tx:
        for s in items:
            single[s] = single.get(s, 0) + 1
        for a, b in combinations(items, 2):
            pair[(a, b)] = pair.get((a, b), 0) + 1
    rows = []
    for (a, b), c in pair.items():
        if c < min_support:
            continue
        for x, y in ((a, b), (b, a)):
            rows.append({"a": x, "b": y, "support": c, "confidence": c / single[x], "lift": (c / single[x]) / (single[y] / n)})
    return pd.DataFrame(rows, columns=["a", "b", "support", "confidence", "lift"]).sort_values(["lift", "support"], ascending=False).reset_index(drop=True)


def prefixspan(sequences: list[list], min_support: int, max_len: int = 5) -> list[tuple[tuple, int]]:
    """PrefixSpan (Pei et al. 2001) for sequences of hashable items.

    Returns ``[(pattern, support_count), ...]`` sorted by support then length."""
    results: list[tuple[tuple, int]] = []

    def mine(prefix: tuple, projected: list[list]):
        if len(prefix) >= max_len:
            return
        counts: dict = {}
        for seq in projected:
            for item in set(seq):
                counts[item] = counts.get(item, 0) + 1
        for item, c in sorted(counts.items(), key=lambda kv: str(kv[0])):
            if c < min_support:
                continue
            new_prefix = prefix + (item,)
            results.append((new_prefix, c))
            nxt = [seq[seq.index(item) + 1 :] for seq in projected if item in seq]
            mine(new_prefix, nxt)

    mine((), [list(s) for s in sequences])
    return sorted(results, key=lambda r: (-r[1], -len(r[0]), str(r[0])))


def hotspot_sequences(stops_with_hotspot: pd.DataFrame, legs: pd.DataFrame) -> list[list[str]]:
    """For every leg, the ordered list of hotspot ids its bird stopped at."""
    seqs = []
    s = stops_with_hotspot.dropna(subset=["hotspot_id"])
    for _, leg in legs.iterrows():
        g = s[(s["bird_id"] == leg["bird_id"]) & (s["start"] >= leg["start_date"]) & (s["start"] <= leg["end_date"] + pd.Timedelta(days=1))]
        seq = list(g.sort_values("start")["hotspot_id"])
        if seq:
            seqs.append(seq)
    return seqs
