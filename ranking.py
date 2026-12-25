"""Decides which movie is fairest to the whole group.

A plain average can pick a movie that two people love and one person hates.
So the score leans on the LEAST happy person (called "least misery" in
recommender-systems research), then uses the average to separate the rest.
"""
NO, FINE, LOVE = 0, 1, 2

# With 0.6 on the lowest vote, a movie nobody said "no" to always beats one
# that somebody did: at worst it scores 1.0, and a vetoed one stays below 0.8.
LOWEST_WEIGHT = 0.6


def rank(ballots):
    """Order movies from fairest to least fair.

    ballots has one list per person, with one vote per movie:
        [[LOVE, NO], [FINE, FINE]]  ->  person 1 loves movie 0, rejects movie 1
    """
    results = []
    for index, votes in enumerate(zip(*ballots)):
        average = sum(votes) / len(votes)
        score = LOWEST_WEIGHT * min(votes) + (1 - LOWEST_WEIGHT) * average
        results.append({
            "movie": index,
            "score": round(score / LOVE * 100),
            "loves": votes.count(LOVE),
            "fine": votes.count(FINE),
            "noes": votes.count(NO),
            "_exact": score,
        })
    # Ties keep the AI's original order, because Python's sort is stable.
    results.sort(key=lambda r: -r["_exact"])
    for result in results:
        del result["_exact"]
    return results
