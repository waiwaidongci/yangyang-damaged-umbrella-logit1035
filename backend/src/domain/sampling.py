"""送修伞漏拆抽查：按伞架规格分层抽样、入选概率锁定与逆概率加权区间。"""
import random

from src.domain.numeric import number


def allocate(strata, sample_size):
    """Largest-remainder proportional allocation with at least one draw per frame family."""
    total = sum(strata.values())
    if not strata or sample_size > total:
        raise ValueError("Sample size exceeds the newly arrived population.")
    if sample_size < len(strata):
        raise ValueError("Sample size must cover every frame family.")
    if sample_size == total:
        return dict(strata)
    capacity = {name: size - 1 for name, size in strata.items()}
    room = sum(capacity.values())
    remaining = sample_size - len(strata)
    quotas = {name: remaining * capacity[name] / room for name in strata}
    extra = {name: int(quota) for name, quota in quotas.items()}
    left = remaining - sum(extra.values())
    order = sorted(strata, key=lambda name: (extra[name] - quotas[name], name))
    index = 0
    while left > 0:
        name = order[index % len(order)]
        if extra[name] < capacity[name]:
            extra[name] += 1
            left -= 1
        index += 1
    return {name: 1 + extra[name] for name in strata}


def first_draw(population, sample_size, seed):
    """Lock the first-draw sample: stratified by frame family, without replacement."""
    strata = {}
    for row in population:
        strata.setdefault(row["frame_family"], []).append(row["umbrella_id"])
    plan = allocate({name: len(ids) for name, ids in strata.items()}, sample_size)
    rng = random.Random(seed)
    units = []
    for name in sorted(strata):
        ids = sorted(strata[name])
        probability = plan[name] / len(ids)
        for umbrella_id in rng.sample(ids, plan[name]):
            units.append({
                "umbrella_id": umbrella_id, "frame_family": name, "draw": "first",
                "inclusion_probability": probability, "replaces": None,
            })
    design = {
        "method": "stratified_random_without_replacement",
        "allocation": "largest_remainder_min_one_per_frame_family",
        "strata": [
            {
                "frame_family": name, "population": len(strata[name]), "first_draw": plan[name],
                "inclusion_probability": number(plan[name] / len(strata[name])),
            }
            for name in sorted(strata)
        ],
    }
    return units, design


def supplementary_pick(candidates, seed, replaced_id):
    """Deterministically replace an unretrievable umbrella from the same frame family."""
    return random.Random(f"{seed}:supplementary:{replaced_id}").choice(list(candidates))


def estimate(population_size, first_units, supplementary_units):
    """逆入选概率加权的首抽漏拆率；未回首抽分别按漏拆与没漏拆给出上下界。"""
    answered = [unit for unit in first_units if unit["status"] == "measured"]
    open_units = [unit for unit in first_units if unit["status"] != "measured"]
    weighted_missed = sum(1 / unit["inclusion_probability"] for unit in answered if unit["missed"])
    weighted_answered = sum(1 / unit["inclusion_probability"] for unit in answered)
    weighted_open = sum(1 / unit["inclusion_probability"] for unit in open_units)
    lower_count = weighted_missed
    upper_count = min(weighted_missed + weighted_open, float(population_size))
    point = weighted_missed / weighted_answered if answered else None
    return {
        "population": population_size,
        "first_draw": {
            "total": len(first_units),
            "measured": len(answered),
            "pending": sum(1 for unit in open_units if unit["status"] == "pending"),
            "unretrievable": sum(1 for unit in open_units if unit["status"] == "unretrievable"),
        },
        "missed_rate": {
            "estimate": number(point) if point is not None else None,
            "lower": number(lower_count / population_size),
            "upper": number(upper_count / population_size),
        },
        "missed_count": {"lower": number(lower_count), "upper": number(upper_count)},
        "supplementary": {
            "drawn": len(supplementary_units),
            "measured": sum(1 for unit in supplementary_units if unit["status"] == "measured"),
            "missed": sum(1 for unit in supplementary_units if unit["status"] == "measured" and unit["missed"]),
            "pending": sum(1 for unit in supplementary_units if unit["status"] == "pending"),
            "unretrievable": sum(1 for unit in supplementary_units if unit["status"] == "unretrievable"),
        },
        "method": {
            "weighting": "inverse_inclusion_probability_first_draw",
            "bounds": "unreturned_first_draw_counted_as_missed_and_not_missed",
        },
    }
