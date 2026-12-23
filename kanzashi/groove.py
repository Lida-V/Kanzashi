# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Lida
"""Borders between strands along the grooves of the surface.

The level rings (tree.py) tell strands apart where they hang freely. Where strands are melted together only two
things show where one ends: the groove between them, and the direction the hair runs in. Everything here works on
faces, so borders lie on edges of the mesh and nothing is cut.
  face_graph()       neighbouring faces and how deep the groove between them is
  carry_to_crown()   strands taken up through a melted part, each between its own grooves
  extend_branches()  a strand that begins halfway down a thicker one is taken up along its groove
  split_by_tips()    a strand with several tips and a groove between them becomes several strands
The last two change something only where a groove runs along the new border or the ends hang apart."""

import numpy as np


def face_graph(P, polys):
    """The faces side by side: (pairs of neighbours, length of the edge between them, how deep the groove along
    that edge is in degrees; 0 where the surface is flat or bulges). Normals of a generated mesh are not to be
    trusted, so the outside of a face is the side from which more open space is seen."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    nf = len(polys)
    cen = np.array([P[f].mean(axis=0) for f in polys])
    nor = np.zeros((nf, 3))
    for i, f in enumerate(polys):
        q = P[f]
        nor[i] = np.cross(q[1:-1] - q[0], q[2:] - q[0]).sum(axis=0)
    nor /= np.maximum(np.linalg.norm(nor, axis=1), 1e-18)[:, None]
    bvh = BVHTree.FromPolygons([tuple(p) for p in P], [tuple(int(v) for v in f) for f in polys])

    def room(i, side):
        d = Vector(nor[i] * side)
        hit = bvh.ray_cast(Vector(cen[i]) + d * 2e-5, d)
        return 1e9 if hit[0] is None else hit[3]

    for i in range(nf):
        if room(i, -1.0) > room(i, 1.0):
            nor[i] = -nor[i]
    at = {}
    for i, f in enumerate(polys):
        for a, b in zip(f, np.roll(f, -1)):
            if a != b:
                at.setdefault((min(a, b), max(a, b)), []).append(i)
    ends = [(k, fs) for k, fs in at.items() if len(fs) == 2 and fs[0] != fs[1]]
    if not ends:
        return np.zeros((0, 2), dtype=np.int64), np.zeros(0), np.zeros(0), cen
    ev = np.array([k for k, _f in ends])
    pair = np.array([fs for _k, fs in ends], dtype=np.int64)
    elen = np.linalg.norm(P[ev[:, 0]] - P[ev[:, 1]], axis=1)
    n1, n2 = nor[pair[:, 0]], nor[pair[:, 1]]
    d = cen[pair[:, 1]] - cen[pair[:, 0]]
    fold = np.degrees(np.arccos(np.clip((n1 * n2).sum(axis=1), -1.0, 1.0)))
    hollow = ((n1 * d).sum(axis=1) > 0) & ((n2 * d).sum(axis=1) < 0) & (fold < 150)
    return pair, elen, np.where(hollow, fold, 0.0), cen


def face_ties(pair, elen, groove, cen, wall=8.0):
    """For every face: [(neighbour, distance, how strongly the two belong together, edge length, groove)]."""
    adj = [[] for _ in range(len(cen))]
    gap = np.maximum(np.linalg.norm(cen[pair[:, 0]] - cen[pair[:, 1]], axis=1), 1e-6)
    tie = elen / (1.0 + wall * np.clip(groove / 30.0, 0.0, 2.0) ** 2)
    for (a, b), g, t, e, v in zip(pair, gap, tie, elen, groove):
        adj[a].append((int(b), float(g), float(t), float(e), float(v)))
        adj[b].append((int(a), float(g), float(t), float(e), float(v)))
    return adj


def carry_to_crown(Df, adj, lab, free, rounds=6, keep_min=12):
    """Labels for the faces in `free` (the melted part) from the strands that leave it. Going from the far end
    toward the crown, a face takes over what the faces below it have, hardly across a groove: a strand keeps the
    strip between its two grooves all the way up. After that the borders are straightened: a face changes to the
    strand it shares the most border with, where borders along a groove cost next to nothing. Returns labels."""
    lab = lab.copy()
    nf = len(lab)
    labs = sorted(
        {int(lab[g]) for f in np.nonzero(free)[0] for g, _d, _t, _e, _v in adj[f] if not free[g] and lab[g] >= 0}
    )
    if not labs:
        return lab
    col = {k: i for i, k in enumerate(labs)}
    G = np.zeros((nf, len(labs)))
    done = ~free & (lab >= 0)
    for f in np.nonzero(done)[0]:
        if int(lab[f]) in col:
            G[f, col[int(lab[f])]] = 1.0
    zone = np.nonzero(free)[0]
    lab[zone] = -1

    def take(f, below):
        acc = np.zeros(len(labs))
        for g, d, t, _e, _v in adj[f]:
            if done[g] and (not below or Df[g] > Df[f]):
                acc += G[g] * t * (min((Df[g] - Df[f]) / d, 1.0) ** 2 if below else 1.0)
        if acc.sum() <= 1e-15:
            return False
        acc = (acc / acc.sum()) ** 1.5  # the larger share grows: strips stay strips instead of blending
        G[f] = acc / acc.sum()
        done[f] = True
        return True

    left = [f for f in zone[np.argsort(-Df[zone])] if not take(f, True)]
    while left:  # an edge of the sheet with nothing below it: from any side
        rest = [f for f in left if not (take(f, True) or take(f, False))]
        if len(rest) == len(left):
            break
        left = rest
    ok = zone[done[zone]]
    lab[ok] = np.array(labs)[np.argmax(G[ok], axis=1)]
    for r in range(rounds):
        changed = 0
        if r % 2 == 0:  # crumbs go to what surrounds them
            seen = np.zeros(nf, dtype=bool)
            pieces = {}
            for s0 in zone:
                if seen[s0] or lab[s0] < 0:
                    continue
                piece = [int(s0)]
                seen[s0] = True
                for f in piece:
                    for g, _d, _t, _e, _v in adj[f]:
                        if not seen[g] and lab[g] == lab[f]:
                            seen[g] = True
                            piece.append(g)
                pieces.setdefault(int(lab[s0]), []).append(piece)
            for k, ps in pieces.items():
                ps.sort(key=len, reverse=True)
                for piece in ps:
                    if not free[piece].all():  # it holds on to the strand outside the zone
                        continue
                    if len(piece) >= keep_min and r < rounds - 2:
                        continue
                    vote = {}
                    for f in piece:
                        for g, _d, t, _e, _v in adj[f]:
                            if lab[g] >= 0 and lab[g] != k:
                                vote[int(lab[g])] = vote.get(int(lab[g]), 0.0) + t
                    if vote:
                        lab[piece] = max(vote, key=vote.get)
                        changed += len(piece)
        for f in zone:
            vote = {}
            for g, _d, t, _e, _v in adj[f]:
                if lab[g] >= 0:
                    vote[int(lab[g])] = vote.get(int(lab[g]), 0.0) + t
            if vote:
                k = max(vote, key=vote.get)
                if k != lab[f] and vote[k] > 1.2 * vote.get(int(lab[f]), 0.0):
                    lab[f] = k
                    changed += 1
        if not changed:
            break
    return lab


def seam(adj, lab, a, b, groove=20.0):
    """The border between strands a and b: (length, share of it that lies in a groove)."""
    whole = deep = 0.0
    for f in np.nonzero(lab == a)[0]:
        for g, _d, _t, e, v in adj[f]:
            if lab[g] == b:
                whole += e
                deep += e if v >= groove else 0.0
    return whole, deep / max(whole, 1e-12)


def extend_branches(Df, adj, lab, wires, min_seam=0.04, min_deep=0.4):
    """A branch starts where its tube leaves the thicker one, with a border straight across the hair. If a groove
    goes on above that point, the branch really lies beside the other strand up there: it gets that strip.
    Returns (labels, faces that moved)."""
    lab = lab.copy()
    moved = np.zeros(len(lab), dtype=bool)
    todo = []
    for k, w in enumerate(wires):
        mine = np.nonzero(lab == k)[0]
        if not len(mine):
            continue
        touch = {}
        for f in mine:
            for g, _d, _t, e, _v in adj[f]:
                if lab[g] >= 0 and lab[g] != k and Df[g] < Df[f] and Df[f] < Df[mine].min() + 0.03:
                    touch[int(lab[g])] = touch.get(int(lab[g]), 0.0) + e
        if touch:
            todo.append((float(np.percentile(Df[mine], 5)), k, max(touch, key=touch.get)))
    for level, k, p in sorted(todo, reverse=True):
        free = (lab == p) & (Df < level)
        if free.sum() < 12 or ((lab == p) & ~free).sum() < 12:  # nothing of the other strand goes on below
            continue
        new = carry_to_crown(Df, adj, np.where((lab == p) | (lab == k), lab, -1), free)
        got = free & (new == k)
        if got.sum() < 6 or np.ptp(Df[got]) < min_seam:
            continue
        # only the border inside the strip counts, not the one it had before
        whole = deep = 0.0
        for f in np.nonzero(got)[0]:
            for g, _d, _t, e, v in adj[f]:
                if free[g] and not got[g]:
                    whole += e
                    deep += e if v >= 20.0 else 0.0
        if whole < min_seam or deep < min_deep * whole:
            continue
        lab[got] = k
        moved |= got
    return lab, moved


def tips_of(Df, adj, faces, rise=0.006):
    """Far ends of a set of faces that stick out at least `rise` beyond where they join the rest: for each, the
    faces beyond the joint."""
    inside = {int(f) for f in faces}
    head = {}
    member = {}
    peaks = {}
    out = []

    def find(a):
        while head[a] != a:
            head[a] = head[head[a]]
            a = head[a]
        return a

    for f in sorted(inside, key=lambda i: -Df[i]):
        near = {find(g) for g, *_ in adj[f] if g in head and g in inside}
        if not near:
            head[f] = f
            member[f] = [f]
            peaks[f] = Df[f]
            continue
        near = sorted(near, key=lambda r: -peaks[r])
        big = [r for r in near if peaks[r] - Df[f] >= rise]
        if len(big) >= 2:
            for r in big:
                if not isinstance(member[r], tuple):  # not yet noted as a tip
                    out.append(list(member[r]))
                    member[r] = ()
        top = near[0]
        head[f] = top
        for r in near[1:]:
            head[r] = top
            if isinstance(member[top], list) and isinstance(member[r], list):
                member[top] += member[r]
            else:
                member[top] = ()
        if isinstance(member[top], list):
            member[top].append(f)
    return out


def split_by_tips(Df, adj, lab, area, min_seam=0.04, min_deep=0.5, min_len=0.05, min_gap=0.02, gap_share=0.25):
    """A strand with several tips is taken apart if grooves run between them, or if they hang apart for a good
    part of their length (the teeth of a fringe: a gap at the end, a flat sheet above). Other tips stay together. Returns (labels, {new label: the strand it came from})."""
    lab = lab.copy()
    came = {}
    nxt = int(lab.max()) + 1
    for k in np.unique(lab[lab >= 0]):
        faces = np.nonzero(lab == k)[0]
        tips = [t for t in tips_of(Df, adj, faces) if len(t) >= 2]
        if len(tips) < 2:
            continue
        sub = np.full(len(lab), -1, dtype=np.int64)
        for i, t in enumerate(tips):
            sub[t] = i
        free = np.zeros(len(lab), dtype=bool)
        free[faces] = True
        free &= sub < 0
        sub = carry_to_crown(Df, adj, sub, free)
        n = len(tips)
        while True:  # join the pair with the least groove between them until every border left is a real one
            whole = np.zeros((n, n))
            deep = np.zeros((n, n))
            joint = np.full((n, n), -np.inf)  # how far down the two strips still touch
            for f in faces:
                for g, _d, _t, e, v in adj[f]:
                    if sub[f] >= 0 and sub[g] >= 0 and sub[g] != sub[f]:
                        whole[sub[f], sub[g]] += e
                        deep[sub[f], sub[g]] += e if v >= 20.0 else 0.0
                        joint[sub[f], sub[g]] = max(joint[sub[f], sub[g]], min(Df[f], Df[g]))
            here = [i for i in range(n) if (sub == i).any()]
            if len(here) < 2:
                break
            joint = np.maximum(joint, joint.T)
            end = {i: float(Df[sub == i].max()) for i in here}
            span = {i: float(np.ptp(Df[sub == i])) for i in here}
            worst = None
            for i in here:
                m = sub == i
                thin = np.ptp(Df[m]) < min_len or m.sum() < 8 or area[m].sum() < 0.03 * area[faces].sum()
                for j in here:
                    if whole[i, j] <= 0:
                        continue
                    share = deep[i, j] / whole[i, j]
                    gap = min(end[i], end[j]) - joint[i, j]
                    apart = gap >= max(min_gap, gap_share * min(span[i], span[j]))
                    if thin or not (apart or (whole[i, j] >= min_seam and share >= min_deep)):
                        rank = (0 if thin else 1, share + gap / max(min(span[i], span[j]), 1e-6), -whole[i, j])
                        if worst is None or rank < worst[0]:
                            worst = (rank, i, j)
            if worst is None:
                break
            sub[sub == worst[1]] = worst[2]
        size = sorted(((float(area[sub == i].sum()), i) for i in np.unique(sub[faces]) if i >= 0), reverse=True)
        for _a, i in size[1:]:  # the largest part keeps the number
            lab[sub == i] = nxt
            came[nxt] = int(k)
            nxt += 1
    return lab, came
