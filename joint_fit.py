"""Bounded search for ordered integer fee policies in market percentile space."""
from bisect import bisect_left, bisect_right
from functools import lru_cache
from itertools import accumulate

from native import MAX_POLICY


def _book(sat, offers):
    prices, weights = zip(*offers)
    cumulative = tuple(accumulate(weights, initial=0.0))
    return sat, prices, cumulative


def _ranks(books, base, rate):
    """Same weighted mid-rank as economics.fitted_fee_ranks, with indexed prices."""
    ranks = []
    for sat, prices, weights in books:
        fee = (base + sat * rate // 1000) * 1_000_000 / (sat * 1000)
        left = bisect_left(prices, fee)
        right = bisect_right(prices, fee, left)
        ranks.append(50 * (weights[left] + weights[right]) / weights[-1])
    return tuple(ranks)


def _candidates(books, seeds, percentiles, bounds):
    """Sample competing price breaks and the integer on each side of a tie.

    Bound work by the number of sizes and anchors rather than enumerating the
    operator's entire range. Always include the ordered reference policies.
    """
    bottom, top, floor, ceiling = bounds
    rates = set(range(floor, min(floor+12, ceiling+1)))
    bases = {bottom}
    for base, rate in seeds:
        bases.add(base)
        rates.update((rate-1, rate, rate+1))
    breaks = []
    for sat, prices, weights in books:
        fees = set()
        for p in percentiles:
            i = bisect_left(weights, weights[-1] * p / 100, 1)
            price = prices[min(i, len(prices))-1]
            fees.add(round(price * sat / 1000))
        breaks.append((sat, fees))
    # Large payments reveal the competing marginal rates most directly.
    for sat, fees in breaks[-2:]:
        for fee in fees:
            r = fee * 1000 // sat
            rates.update((r, r+1))
    policies = set(seeds)
    for r in sorted(rates):
        if not floor <= r <= ceiling:
            continue
        fixed = set(bases)
        for sat, fees in breaks:
            variable = sat*r//1000
            for fee in fees:
                b = fee-variable
                fixed.update((b-1, b, b+1))
        policies.update((b, r) for b in fixed if bottom <= b <= top)
    return sorted(policies)


def _grid(count, center, deviation, power, divisions):
    """Equal outbound intervals. Index by segment from low to high outbound."""
    grid = [[] for _ in range(max(1, count-1))]
    for i in range(divisions):
        z = (divisions-1-2*i) / divisions
        weight = (1 if z > 0 else -1) * abs(z)**power
        offset = weight * (count-1) / 2
        j = min(int((count-1)/2 + offset), count-2) if count > 1 else 0
        t = min(1, max(0, offset + ((count-1)/2 - j)))
        target = min(100, max(0, center+deviation*weight))
        grid[max(0, count-2-j)].append((t, target))
    return grid


def _solve(levels, grid, ranks, seeds):
    """Shortest path through the candidate sets, including rounded quotes between anchors."""
    def distance(pair, seed):
        return sum(abs(a-b)/(1+b) for a,b in zip(pair, seed))

    @lru_cache(maxsize=None)
    def terms(b, r):
        values = sorted(ranks(b,r))
        return values, list(accumulate(values, initial=0.0))

    def cost(left, right, samples, cutoff):
        b, r = right
        db, dr = left[0]-b, left[1]-r
        error = 0.0
        for t, p in samples:
            values, prefix = terms(round(b+t*db), round(r+t*dr))
            # Sum |rank - p| from the two sides of the target in one lookup.
            i = bisect_left(values, p)
            error += prefix[-1] - 2*prefix[i] + (2*i-len(values))*p
            if error > cutoff:
                return inf
        return error

    inf = float("inf")
    if len(levels) == 1:
        return (min(levels[0], key=lambda q:(cost(q, q, grid[0], inf), distance(q, seeds[0]))),)
    paths = {q:(0, distance(q, seeds[0]), (q,)) for q in levels[0]}
    for level, samples, seed in zip(levels[1:], grid, seeds[1:]):
        following = {}
        prior = sorted(paths.items(), key=lambda item:item[1])
        for q in level:
            best = None
            for before, (loss, tie, path) in prior:
                if best and loss > best[0]:
                    break
                if before[0] < q[0] or before[1] < q[1]:
                    continue
                value = (loss + cost(before, q, samples, best[0]-loss if best else inf), tie, path)
                if best is None or value < best:
                    best = value
            if best is not None:
                following[q] = (best[0], best[1]+distance(q, seed), best[2]+(q,))
        paths = following
    return min(paths.values())[2]


@lru_cache(maxsize=128)
def _fit(markets, seeds, targets, center, deviation, power, bounds):
    books = [_book(s, values) for s, values in markets]
    n = len(targets)

    @lru_cache(maxsize=None)
    def ranks(b, r):
        return _ranks(books, b, r)

    # Keep both ends of a plateau available: identical ranks at an anchor
    # can lead to different rounded prices on the neighbouring segments.
    probes = {min(100, max(0, center + deviation*i/7)) for i in range(-7, 8)}
    pool = _candidates(books, seeds, probes, bounds)
    groups = {}
    for q in pool:
        groups.setdefault(ranks(*q), []).append(q)

    def nearest(p, count):
        return sorted(groups, key=lambda v:sum(abs(a-p) for a in v))[:count]

    levels = []
    for p, seed in zip(targets, seeds):
        if p == 0:
            levels.append([(bounds[0], bounds[2])])
            continue
        best = nearest(p, 12)
        # With few points, policies chosen near an interior percentile can
        # better approximate the long stretches between reference points.
        if 2 <= n <= 3 and p != center:
            best = best[:6] + nearest((p+center)/2, 4) + nearest(center, 2)
        choices = [seed]
        for j, v in enumerate(best):
            policies = groups[v]
            choices.append(policies[len(policies)//2])
            if j < 5:
                choices.extend([policies[0], policies[-1]])
        levels.append(list(dict.fromkeys(choices)))
    path = _solve(levels, _grid(n, center, deviation, power, 96), ranks, seeds)
    # Refine the chosen policy and its immediate neighbours. The ordered
    # reference curve remains an available path in both passes.
    bottom, top, floor, ceiling = bounds
    refined = []
    for i, (b, r) in enumerate(path):
        near = [(b+db, r+dr) for db,dr in ((-1,0),(1,0),(0,1),(0,-1),(-10,0),(10,0))
                if bottom <= b+db <= top and floor <= r+dr <= ceiling]
        choices = [seeds[i],(b,r)] + levels[i][1:4] + near
        refined.append(list(dict.fromkeys(choices)) if targets[i] else [(bottom,floor)])
    return _solve(refined, _grid(n, center, deviation, power, 240), ranks, seeds)


def optimize(samples, anchors, cfg, limits):
    """Set ordered policies at the original percentile offsets."""
    markets = tuple((sat, tuple(offers)) for sat, offers, _ in samples)
    targets = tuple(a["percentile"] for a in anchors)
    seeds = tuple((a["base"], a["ppm"]) for a in anchors)
    bounds = limits if cfg["compensate"] else (0, MAX_POLICY, 0, MAX_POLICY)
    # A cached result contains only immutable policies. Bypass the cache for
    # large offer books so repeated reviews cannot retain unbounded market data.
    search = _fit if sum(len(offers) for _, offers in markets) <= 2048 else _fit.__wrapped__
    fit = search(markets, seeds, targets, cfg["target"], cfg["deviation"], cfg["steepness"], bounds)
    bottom, top, floor, ceiling = limits
    for a, (b, r) in zip(anchors, fit):
        a.update(base=min(top, max(bottom, b)), ppm=min(ceiling, max(floor, r)))
