import pytest

from src.domain.sampling import allocate, estimate, first_draw, supplementary_pick


def population():
    return [
        {"umbrella_id": f"u-{index:03d}", "frame_family": ("r55-a", "r60-b", "r70-c")[index % 3]}
        for index in range(30)
    ]


def test_allocate_proportional_with_min_one_per_stratum():
    plan = allocate({"r55-a": 10, "r60-b": 11, "r70-c": 11}, 12)
    assert sum(plan.values()) == 12
    assert all(1 <= n <= 11 for n in plan.values())
    assert plan == {"r55-a": 4, "r60-b": 4, "r70-c": 4}


def test_allocate_uneven_strata_favour_larger_family():
    plan = allocate({"small": 5, "large": 20, "mid": 5}, 15)
    assert sum(plan.values()) == 15
    assert plan["large"] > plan["small"] >= 1
    assert plan["large"] <= 20


def test_allocate_census_returns_every_umbrella():
    sizes = {"a": 3, "b": 4}
    assert allocate(sizes, 7) == sizes


def test_allocate_rejects_uncoverable_or_oversized_samples():
    with pytest.raises(ValueError):
        allocate({"a": 3, "b": 4}, 1)  # 每种伞架规格至少一把
    with pytest.raises(ValueError):
        allocate({"a": 3, "b": 4}, 8)  # 超过新送修伞总数


def test_first_draw_is_deterministic_and_locked():
    first_units, first_design = first_draw(population(), 12, "seed-1")
    second_units, second_design = first_draw(population(), 12, "seed-1")
    assert first_units == second_units
    assert first_design == second_design
    assert len(first_units) == 12
    assert len({unit["umbrella_id"] for unit in first_units}) == 12
    population_ids = {row["umbrella_id"] for row in population()}
    assert {unit["umbrella_id"] for unit in first_units} <= population_ids
    for stratum in first_design["strata"]:
        assert stratum["inclusion_probability"] == pytest.approx(
            stratum["first_draw"] / stratum["population"]
        )
    for unit in first_units:
        stratum = next(s for s in first_design["strata"] if s["frame_family"] == unit["frame_family"])
        assert unit["inclusion_probability"] == pytest.approx(
            stratum["first_draw"] / stratum["population"]
        )


def test_first_draw_changes_with_seed():
    assert first_draw(population(), 12, "seed-1")[0] != first_draw(population(), 12, "seed-2")[0]


def test_supplementary_pick_is_deterministic_within_candidates():
    candidates = ["u-001", "u-002", "u-003"]
    pick = supplementary_pick(candidates, "seed-1", "u-000")
    assert pick in candidates
    assert supplementary_pick(candidates, "seed-1", "u-000") == pick


def test_estimate_with_known_weights():
    units = [
        {"status": "measured", "missed": True, "inclusion_probability": 0.5},
        {"status": "measured", "missed": False, "inclusion_probability": 0.5},
        {"status": "pending", "missed": None, "inclusion_probability": 0.25},
    ]
    result = estimate(8, units, [])
    # 权重 2、2、4：漏拆加权 2，已回加权 4，未回加权 4。
    assert result["missed_rate"]["estimate"] == pytest.approx(0.5)
    assert result["missed_rate"]["lower"] == pytest.approx(0.25)
    assert result["missed_rate"]["upper"] == pytest.approx(0.75)
    assert result["missed_count"] == {"lower": pytest.approx(2.0), "upper": pytest.approx(6.0)}
    assert result["first_draw"] == {"total": 3, "measured": 2, "pending": 1, "unretrievable": 0}


def test_estimate_all_pending_gives_widest_bounds():
    units, _design = first_draw(population(), 12, "seed-9")
    pending = [dict(unit, status="pending", missed=None) for unit in units]
    result = estimate(30, pending, [])
    assert result["missed_rate"]["estimate"] is None
    assert result["missed_rate"]["lower"] == 0
    assert result["missed_rate"]["upper"] == 1
    assert result["missed_count"]["lower"] == 0
    assert result["missed_count"]["upper"] == 30


def test_estimate_bounds_collapse_when_every_first_draw_answered():
    units, _design = first_draw(population(), 12, "seed-9")
    answered = [
        dict(unit, status="measured", missed=index % 2 == 0)
        for index, unit in enumerate(units)
    ]
    result = estimate(30, answered, [])
    point = result["missed_rate"]["estimate"]
    assert result["missed_rate"]["lower"] == pytest.approx(point)
    assert result["missed_rate"]["upper"] == pytest.approx(point)
    assert result["missed_count"]["lower"] == pytest.approx(result["missed_count"]["upper"])


def test_late_measurements_narrow_the_interval():
    units, _design = first_draw(population(), 12, "seed-9")
    states = [dict(unit, status="pending", missed=None) for unit in units]
    previous = estimate(30, states, [])["missed_rate"]
    for index, unit in enumerate(units):
        states[index] = dict(unit, status="measured", missed=index % 3 == 0)
        current = estimate(30, states, [])["missed_rate"]
        assert current["lower"] >= previous["lower"] - 1e-9
        assert current["upper"] <= previous["upper"] + 1e-9
        previous = current


def test_supplementary_units_stay_out_of_first_draw_estimate():
    first = [{"status": "measured", "missed": True, "inclusion_probability": 0.5}]
    supplementary = [
        {"status": "measured", "missed": False, "inclusion_probability": 1 / 6},
        {"status": "pending", "missed": None, "inclusion_probability": 1 / 6},
    ]
    result = estimate(4, first, supplementary)
    assert result["missed_rate"]["estimate"] == pytest.approx(1.0)
    assert result["supplementary"] == {
        "drawn": 2, "measured": 1, "missed": 0, "pending": 1, "unretrievable": 0,
    }
