"""Exploratory article groups, separate from passage ranking and overlap rules."""

import hashlib

import numpy as np


def cluster_map(articles, chunks, vectors, threshold, check=lambda: None, excluded_pairs=()):
    """Group by complete-link cosine of mean passage vectors.

    Every pair within a returned group meets the chosen article-level floor.
    This is topical proximity, not an intent, pillar, or duplicate judgement.
    """
    ordered = sorted(articles, key=lambda article: article.id)
    by_position = {article.id: index for index, article in enumerate(ordered)}
    positions = {}
    for index, chunk in enumerate(chunks):
        positions.setdefault(chunk['article_id'], []).append(index)
    means = []
    for article in ordered:
        check()
        average = np.asarray(vectors[positions[article.id]].mean(axis=0), dtype=float)
        norm = np.linalg.norm(average)
        means.append(average / norm if norm else average)
    means = np.asarray(means)
    scores = np.clip(means @ means.T, -1, 1)
    blocked = {tuple(sorted(pair)) for pair in excluded_pairs}
    # Complete-link agglomeration with reviewer "cannot link" constraints.
    # Never join groups if even one cross-pair falls below the floor or was rejected.
    groups = [[index] for index in range(len(ordered))]
    while True:
        check()
        best = None
        for left in range(len(groups)):
            for right in range(left + 1, len(groups)):
                cross = [(a, b) for a in groups[left] for b in groups[right]]
                if any(tuple(sorted((ordered[a].id, ordered[b].id))) in blocked for a, b in cross):
                    continue
                floor = min(scores[a, b] for a, b in cross)
                candidate = (float(floor), -left, -right)
                if floor >= threshold and (best is None or candidate > best[0]):
                    best = (candidate, left, right)
        if best is None:
            break
        _, left, right = best
        groups[left] = sorted(groups[left] + groups[right])
        del groups[right]
    results = []
    for indices in groups:
        check()
        members = [ordered[index] for index in indices]
        member_ids = [article.id for article in members]
        signature = hashlib.sha256('\0'.join(member_ids).encode()).hexdigest()[:16]
        if len(members) > 1:
            # A representative minimises average distance; it is not a pillar.
            representative = max(members, key=lambda article: (
                sum(scores[by_position[article.id], by_position[other.id]] for other in members if other.id != article.id)
                / (len(members) - 1), -by_position[article.id]))
        else:
            representative = members[0]
        anchor = by_position[representative.id]
        edges = []
        for member in members:
            if member.id == representative.id:
                continue
            positions_a, positions_b = positions[representative.id], positions[member.id]
            pair_scores = vectors[positions_a] @ vectors[positions_b].T
            source_idx, target_idx = np.unravel_index(np.argmax(pair_scores), pair_scores.shape)
            source, target = chunks[positions_a[source_idx]], chunks[positions_b[target_idx]]
            edges.append({'target_id': member.id, 'score': round(float(scores[anchor, by_position[member.id]]), 5),
                          'source_passage': source['text'], 'source_start': source['start'], 'source_end': source['end'],
                          'target_passage': target['text'], 'target_start': target['start'], 'target_end': target['end']})
        edges.sort(key=lambda edge: (-edge['score'], edge['target_id']))
        results.append({'id': signature, 'members': [{'id': article.id, 'title': article.title, 'url': article.url}
                                                      for article in members],
                        'representative_id': representative.id, 'edges': edges, 'pillar_id': None})
    results.sort(key=lambda group: (-len(group['members']), group['members'][0]['id']))
    return results
